import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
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
put("deploy/dl.sh", "#!/bin/sh\n# Downloads.\n# mux-lane: download\necho \"in $(pwd) lane $MUX_OPS_LANE\"\nsleep 30\n");
put("deploy/lite.sh", "#!/bin/sh\n# Quick.\n# mux-lane: light\necho \"in $(pwd) at $(git rev-parse --short HEAD)\"\n");
put("deploy/multi.sh", "#!/bin/sh\n# Installs; --fetch only downloads.\n# mux-lane: gpu; --fetch=download\nsleep 30\n");
put("deploy/boot.sh", "#!/bin/sh\n# Restarts the Mac.\n# mux-lane: exclusive\nsleep 30\n");
put("deploy/big.sh", "#!/bin/sh\n# Needs memory.\n# mux-min-free-gb: 100000\necho big\n");
git(work, "add", "."); git(work, "commit", "-qm", "scripts"); git(work, "push", "-q", "origin", "main");
execFileSync("git", ["clone", "-q", origin, repo], { stdio: "pipe" });
process.env.MUX_REPO_DIR = repo;
// The gpu lane's memory floor off for these tests (a test machine's free memory is whatever it is); tested on its own.
process.env.MUX_OPS_GPU_MIN_FREE_GB = "0";

const { config } = await import("../src/config.js");
writeFileSync(join(config.home, "mux.env"), "SOME_TOKEN=s3cret-value-123456\n");
const { registerAdmin } = await import("../src/admin/routes.js");
const { registerMcp } = await import("../src/api/mcp.js");
const { createOpsKey, revokeOpsKey, laneDecl, laneFor } = await import("../src/ops.js");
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
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const worktrees = () => git(repo, "worktree", "list", "--porcelain").split("\n").filter((l) => l.startsWith("worktree ")).length - 1;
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

test("a script's lane: its header, per flag, gpu by default", () => {
  assert.deepEqual(laneDecl("#!/bin/sh\n# Fetches.\n"), { lane: "gpu", modes: {}, min_free_gb: null });
  assert.equal(laneDecl("#!/bin/sh\n# mux-lane: download\n").lane, "download");
  assert.equal(laneDecl("#!/bin/sh\n# mux-lane: nonsense\n").lane, "gpu");
  assert.equal(laneDecl("#!/bin/sh\n# mux-lane: gpu (never beside a light download)\n").lane, "gpu", "a note in brackets is not read");
  const d = laneDecl("#!/bin/sh\n# x\n# mux-lane: gpu; --download-only=download, --status=light\n# mux-min-free-gb: 40\n");
  assert.deepEqual(d, { lane: "gpu", modes: { "--download-only": "download", "--status": "light" }, min_free_gb: 40 });
  assert.equal(laneFor(d, []), "gpu");
  assert.equal(laneFor(d, ["--download-only"]), "download");
  assert.equal(laneFor(d, ["--status", "name"]), "light", "positional args keep the flag's lane");
  assert.equal(laneFor(d, ["--download-only", "--status"]), "light", "the heaviest of the flags' lanes");
  assert.equal(laneFor(d, ["--download-only", "--railway"]), "gpu", "a flag without a lane keeps the script's own");
  assert.equal(laneFor(laneDecl("# mux-lane: light; --deploy=gpu"), ["--deploy=x"]), "gpu", "--flag=value reads as --flag");
});

test("lanes run side by side, one job each; download and light run in a worktree of their own and leave the Mac's tree alone", async () => {
  await sleep(300);
  const gpu = await tool("run_deploy", { script: "slow.sh" });
  assert.equal(gpu.isError, false, JSON.stringify(gpu.data));
  assert.equal(gpu.data.lane, "gpu"); assert.equal(gpu.data.tree, "main");
  const dl = await tool("run_deploy", { script: "dl.sh" });
  assert.equal(dl.isError, false, JSON.stringify(dl.data));
  assert.equal(dl.data.lane, "download"); assert.equal(dl.data.tree, "worktree");
  // a commit pushed now: the light job runs it, the Mac's tree (where the gpu job runs) stays where it was
  const before = git(repo, "rev-parse", "HEAD");
  put("deploy/lite.sh", "#!/bin/sh\n# Quick, changed.\n# mux-lane: light\necho \"in $(pwd) at $(git rev-parse --short HEAD) v2\"\n");
  git(work, "commit", "-qam", "lite v2"); git(work, "push", "-q", "origin", "main");
  const lite = await tool("run_deploy", { script: "lite.sh" });
  assert.equal(lite.isError, false, JSON.stringify(lite.data));
  assert.equal(lite.data.lane, "light");
  const done = await until(lite.data.id);
  assert.equal(done.state, "succeeded");
  assert.match(done.log, /v2/);
  assert.match(done.log, new RegExp(`in .*ops/wt/${lite.data.id} at ${git(work, "rev-parse", "--short", "HEAD")}`));
  assert.equal(git(repo, "rev-parse", "HEAD"), before, "the Mac's tree was not pulled under the gpu job");
  for (let i = 0; i < 50 && existsSync(join(config.home, "ops", "wt", lite.data.id)); i++) await sleep(100);
  assert.equal(existsSync(join(config.home, "ops", "wt", lite.data.id)), false, "the light job's worktree is gone when it ends");

  const status = await tool("mac_status");
  assert.equal(status.data.lanes.gpu.id, gpu.data.id);
  assert.equal(status.data.lanes.download.id, dl.data.id);
  assert.equal(status.data.lanes.light, null);
  const dlLog = await tool("job_status", { id: dl.data.id });
  assert.match(dlLog.data.log, /lane download, in a worktree of its own/);

  const again = await tool("run_deploy", { script: "dl.sh" });
  assert.equal(again.isError, true); assert.match(again.data.error, /download lane is busy/);
  const fetch = await tool("run_deploy", { script: "multi.sh", args: ["--fetch"] });
  assert.equal(fetch.isError, true); assert.match(fetch.data.error, /download lane is busy/);
  const install = await tool("run_deploy", { script: "multi.sh" });
  assert.equal(install.isError, true); assert.match(install.data.error, /gpu lane is busy/);
  const boot = await tool("run_deploy", { script: "boot.sh" });
  assert.equal(boot.isError, true); assert.match(boot.data.error, /exclusive and starts only with no job running/);
  assert.ok((await tool("list_jobs")).data.every((j: { lane: string }) => ["download", "gpu", "light", "exclusive"].includes(j.lane)));

  assert.equal((await tool("cancel_job", { id: dl.data.id })).data.state, "cancelled");
  await sleep(300);
  const multi = await tool("run_deploy", { script: "multi.sh", args: ["--fetch"] });
  assert.equal(multi.isError, false, JSON.stringify(multi.data));
  assert.equal(multi.data.lane, "download");
  assert.equal(existsSync(join(config.home, "ops", "wt", dl.data.id)), false, "the cancelled job's worktree is swept at the next start");
  await tool("cancel_job", { id: gpu.data.id });
  await sleep(300);
  const twice = await tool("run_deploy", { script: "multi.sh" });
  assert.equal(twice.isError, true); assert.match(twice.data.error, /already running in another lane/);
  await tool("cancel_job", { id: multi.data.id });
  await sleep(300);
});

test("an exclusive job runs alone", async () => {
  const boot = await tool("run_deploy", { script: "boot.sh" });
  assert.equal(boot.isError, false, JSON.stringify(boot.data));
  assert.equal(boot.data.lane, "exclusive");
  const lite = await tool("run_deploy", { script: "lite.sh" });
  assert.equal(lite.isError, true); assert.match(lite.data.error, /exclusive job runs alone/);
  await tool("cancel_job", { id: boot.data.id });
  await sleep(300);
});

test("a gpu job refuses to start under the free-memory floor and says so", async () => {
  const r = await tool("run_deploy", { script: "hello.sh", min_free_gb: 100000 });
  assert.equal(r.isError, true);
  assert.match(r.data.error, /needs 100000 GB of free memory.*nothing was run/);
  const big = await tool("run_deploy", { script: "big.sh" });
  assert.equal(big.isError, true, "the script's own floor counts"); assert.match(big.data.error, /needs 100000 GB/);
  const skipped = await tool("run_deploy", { script: "big.sh", min_free_gb: 0 });
  assert.equal(skipped.isError, false, JSON.stringify(skipped.data));
  assert.equal((await until(skipped.data.id)).state, "succeeded");
  assert.equal((await tool("run_deploy", { script: "dl.sh", min_free_gb: 100000 })).isError, false, "the floor is the gpu lane's only");
  await tool("cancel_job", { id: (await tool("list_jobs", { limit: 1 })).data[0].id });
  await sleep(300);
  const scripts = (await tool("list_deploy_scripts")).data as { script: string; lane: string; lane_modes?: object; min_free_gb?: number }[];
  assert.equal(scripts.find((s) => s.script === "multi.sh")?.lane, "gpu");
  assert.deepEqual(scripts.find((s) => s.script === "multi.sh")?.lane_modes, { "--fetch": "download" });
  assert.equal(scripts.find((s) => s.script === "big.sh")?.min_free_gb, 100000);
  assert.equal(worktrees() >= 0, true);
});

test("a main that does not fast-forward runs nothing", async () => {
  await new Promise((r) => setTimeout(r, 500));
  git(repo, "config", "user.email", "t@t"); git(repo, "config", "user.name", "t");
  writeFileSync(join(repo, "local.txt"), "x"); git(repo, "add", "."); git(repo, "commit", "-qm", "local");
  put("deploy/hello.sh", "#!/bin/sh\necho changed\n"); git(work, "commit", "-qam", "upstream"); git(work, "push", "-q", "origin", "main");
  const r = await tool("run_deploy", { script: "hello.sh" });
  assert.equal(r.isError, true);
  assert.match(r.data.error, /fast-forward|nothing was run/i);
  const lite = await tool("run_deploy", { script: "lite.sh" });
  assert.equal(lite.isError, false, "a light job runs from origin/main, whatever the Mac's tree holds");
  assert.equal((await until(lite.data.id)).state, "succeeded");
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
