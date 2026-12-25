import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Fastify from "fastify";

// A repository of its own, with an origin to pull main from, before mux is loaded (ops.ts reads MUX_REPO_DIR then).
const base = mkdtempSync(join(tmpdir(), "mux-ops-"));
const origin = join(base, "origin.git"), work = join(base, "work"), repo = join(base, "repo");
const git = (cwd: string, ...a: string[]) => execFileSync("git", a, { cwd, stdio: "pipe" }).toString().trim();
execFileSync("git", ["init", "-q", "--bare", "-b", "main", origin]);
execFileSync("git", ["clone", "-q", origin, work], { stdio: "pipe" });
git(work, "config", "user.email", "t@t"); git(work, "config", "user.name", "t");
mkdirSync(join(work, "deploy"));
const put = (f: string, body: string) => { writeFileSync(join(work, f), body); chmodSync(join(work, f), 0o755); };
put("deploy/hello.sh", '#!/bin/sh\n# Says hello.\n#   ./deploy/hello.sh <name>\necho "hello $1 from $GREETING"\necho "the token is $(cat "$MUX_HOME/mux.env" | cut -d= -f2)"\n');
put("deploy/slow.sh", "#!/bin/sh\n# Sleeps.\nsleep 30\n");
git(work, "add", "."); git(work, "commit", "-qm", "scripts"); git(work, "push", "-q", "origin", "main");
execFileSync("git", ["clone", "-q", origin, repo], { stdio: "pipe" });
process.env.MUX_REPO_DIR = repo;

const { config } = await import("../src/config.js");
writeFileSync(join(config.home, "mux.env"), "SOME_TOKEN=s3cret-value-123456\n");
const { registerAdmin } = await import("../src/admin/routes.js");
const { registerMcp } = await import("../src/api/mcp.js");
const { createOpsKey, revokeOpsKey } = await import("../src/ops.js");
const { upsertTenant, createKey } = await import("../src/tenants.js");

const app = Fastify();
registerAdmin(app); registerMcp(app);
await app.ready();
const { key, record } = createOpsKey("test session");
let n = 0;
const rpc = async (method: string, params?: object, k = key) => {
  const r = await app.inject({ method: "POST", url: "/mcp", headers: { authorization: `Bearer ${k}` }, payload: { jsonrpc: "2.0", id: ++n, method, params } });
  return { status: r.statusCode, body: r.body ? r.json() : null };
};
const tool = async (name: string, args: object = {}) => {
  const r = await rpc("tools/call", { name, arguments: args });
  return { isError: r.body.result.isError as boolean, data: JSON.parse(r.body.result.content[0].text) };
};
const until = async (id: string) => { for (let i = 0; i < 100; i++) { const s = await tool("job_status", { id }); if (s.data.state !== "running") return s.data; await new Promise((r) => setTimeout(r, 100)); } throw new Error("job did not end"); };

test("only an operations key opens it, never a tenant's", async () => {
  assert.equal((await rpc("tools/list", undefined, "nope")).status, 401);
  upsertTenant({ id: "thread", name: "Thread" });
  assert.equal((await rpc("tools/list", undefined, createKey("thread", "app").key)).status, 401);
  const r = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "1" } });
  assert.equal(r.body.result.protocolVersion, "2025-06-18");
  assert.equal(r.body.result.serverInfo.name, "mux-ops");
  const note = await app.inject({ method: "POST", url: "/mcp", headers: { authorization: `Bearer ${key}` }, payload: { jsonrpc: "2.0", method: "notifications/initialized" } });
  assert.equal(note.statusCode, 202);
  const names = (await rpc("tools/list")).body.result.tools.map((t: { name: string }) => t.name);
  assert.deepEqual(names.sort(), ["cancel_job", "job_log", "job_status", "list_deploy_scripts", "list_jobs", "mac_status", "make_room", "move_model", "run_deploy", "storage_status"]);
});

test("a script pushed to main runs after a pull, with its args and env, and secrets never leave", async () => {
  put("deploy/later.sh", "#!/bin/sh\n# Pushed after the clone.\necho later\n");
  git(work, "add", "."); git(work, "commit", "-qm", "later"); git(work, "push", "-q", "origin", "main");
  const scripts = (await tool("list_deploy_scripts")).data.map((s: { script: string }) => s.script);
  assert.ok(scripts.includes("hello.sh") && !scripts.includes("later.sh"), "listed as the Mac has it");
  const started = await tool("run_deploy", { script: "hello.sh", args: ["world"], env: { GREETING: "mux" } });
  assert.equal(started.isError, false, JSON.stringify(started.data));
  const done = await until(started.data.id);
  assert.equal(done.state, "succeeded");
  assert.equal(done.exit_code, 0);
  assert.match(done.log, /hello world from mux/);
  assert.match(done.log, /the token is \[secret\]/);
  assert.doesNotMatch(done.log, /s3cret/);
  assert.equal(git(repo, "rev-parse", "HEAD"), git(work, "rev-parse", "HEAD"), "main was pulled first");
  const later = await tool("run_deploy", { script: "deploy/later.sh" });
  assert.equal((await until(later.data.id)).state, "succeeded");
  const log = await tool("job_log", { id: later.data.id, offset: 0 });
  assert.match(log.data.text, /later/);
});

test("refused: an unknown script, a path, a variable it may not set, a second job at once", async () => {
  assert.match((await tool("run_deploy", { script: "nope.sh" })).data.error, /not a script on main/);
  assert.match((await tool("run_deploy", { script: "../server/x.sh" })).data.error, /file name of a script/);
  for (const k of ["PATH", "MUX_ADMIN_TOKEN", "DYLD_INSERT_LIBRARIES", "GIT_SSH_COMMAND", "lower"]) {
    const r = await tool("run_deploy", { script: "hello.sh", env: { [k]: "x" } });
    assert.equal(r.isError, true, k);
  }
  const slow = await tool("run_deploy", { script: "slow.sh" });
  assert.equal(slow.data.state, "running");
  const second = await tool("run_deploy", { script: "hello.sh" });
  assert.equal(second.isError, true);
  assert.match(second.data.error, /one job at a time/);
  assert.equal((await tool("mac_status")).data.job.id, slow.data.id);
  assert.equal((await tool("cancel_job", { id: slow.data.id })).data.state, "cancelled");
  await new Promise((r) => setTimeout(r, 300));
  assert.equal((await tool("run_deploy", { script: "hello.sh" })).isError, false, "free again after the cancel");
});

test("a main that does not fast-forward runs nothing", async () => {
  await new Promise((r) => setTimeout(r, 500));
  git(repo, "config", "user.email", "t@t"); git(repo, "config", "user.name", "t");
  writeFileSync(join(repo, "local.txt"), "x"); git(repo, "add", "."); git(repo, "commit", "-qm", "local");
  put("deploy/hello.sh", "#!/bin/sh\necho changed\n"); git(work, "commit", "-qam", "upstream"); git(work, "push", "-q", "origin", "main");
  const r = await tool("run_deploy", { script: "hello.sh" });
  assert.equal(r.isError, true);
  assert.match(r.data.error, /fast-forward|nothing was run/i);
});

test("the storage tools answer through the MCP: the view, a dry run, a refused input", async () => {
  const view = await tool("storage_status");
  assert.equal(view.isError, false, JSON.stringify(view.data));
  assert.equal(typeof view.data.internal_free_gb, "number");
  assert.ok(Array.isArray(view.data.folders));
  assert.equal((await tool("make_room", { free_gb: -1 })).isError, true);
  assert.match((await tool("move_model", { model: "x", to: "elsewhere" })).data.error, /drive or internal/);
  assert.match((await tool("move_model", { model: "no-such-model", to: "drive" })).data.error, /no model/);
});

test("a revoked key is refused", async () => {
  revokeOpsKey(record.id);
  assert.equal((await rpc("tools/list")).status, 401);
});
