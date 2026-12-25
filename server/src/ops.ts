import { execFile, spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { closeSync, existsSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, readSync, statfsSync, statSync } from "node:fs";
import { freemem, totalmem } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import type { FastifyInstance } from "fastify";
import { config } from "./config.js";
import { db, event, settings } from "./db.js";
import { listProviders } from "./providers.js";
import { coldRoot, driveOnline, folders, freeGb, makeRoomFor, moveModel, moving, plan } from "./storage.js";

/**
 * Operations for a coding session (owner, 2026-12-25: "Make the mcp so a coding session can do this"): a session that
 * pushed a deploy script to main runs it on this Mac itself, instead of asking the owner to paste commands. It can only
 * run `deploy/*.sh` as tracked on main, after `git pull --ff-only` (main moves by fast-forward only), one job at a time,
 * with its own arguments and environment variables; it follows the job's log and can stop it. The log is kept here and
 * every secret mux knows is masked before it leaves. A job runs in a process group of its own, so it outlives a restart
 * of mux (a deploy script may restart it). Keys: `mux-ops-…`, made by the owner (POST /api/admin/ops/keys), never a
 * tenant's. Who holds one can run what is pushed to main on this Mac: give it only to a session you would let do that.
 * The MCP server over it: api/mcp.ts. Docs: docs/ops-mcp.md.
 */

const run = promisify(execFile);
export const ROOT = process.env.MUX_REPO_DIR ?? fileURLToPath(new URL("../../", import.meta.url));
const DIR = join(config.home, "ops");
const now = () => Date.now();

db.exec(`
CREATE TABLE IF NOT EXISTS ops_keys (id TEXT PRIMARY KEY, name TEXT NOT NULL, prefix TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
  expires_at INTEGER, revoked_at INTEGER, last_used_at INTEGER);
CREATE TABLE IF NOT EXISTS ops_jobs (id TEXT PRIMARY KEY, script TEXT NOT NULL, args TEXT NOT NULL, env_names TEXT NOT NULL, by TEXT NOT NULL,
  head TEXT, pid INTEGER, state TEXT NOT NULL, exit_code INTEGER, started_at INTEGER NOT NULL, ended_at INTEGER, error TEXT);
`);

// ── Keys ────────────────────────────────────────────────────────────────────────────────────────────────────────────
export interface OpsKey { id: string; name: string; prefix: string; created_at: number; expires_at: number | null; revoked_at: number | null; last_used_at: number | null }
const hash = (k: string) => createHash("sha256").update(k).digest("hex");
const KEY_COLS = "id, name, prefix, created_at, expires_at, revoked_at, last_used_at";

export function createOpsKey(name: string, expiresInDays = 30): { key: string; record: OpsKey } {
  const key = `mux-ops-${randomBytes(24).toString("base64url")}`;
  const record: OpsKey = { id: randomBytes(8).toString("hex"), name, prefix: `${key.slice(0, 8)}…${key.slice(-4)}`, created_at: now(),
    expires_at: expiresInDays > 0 ? now() + expiresInDays * 86400_000 : null, revoked_at: null, last_used_at: null };
  db.prepare("INSERT INTO ops_keys(id, name, prefix, hash, created_at, expires_at) VALUES(?, ?, ?, ?, ?, ?)").run(record.id, name, record.prefix, hash(key), record.created_at, record.expires_at);
  event("warn", "ops", `new operations key ${record.prefix} (${name})`);
  return { key, record };
}
export const listOpsKeys = (): OpsKey[] => db.prepare(`SELECT ${KEY_COLS} FROM ops_keys ORDER BY created_at DESC`).all() as OpsKey[];
export const revokeOpsKey = (id: string) => db.prepare("UPDATE ops_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL").run(now(), id);
/** The operations key a bearer is, or null (revoked, expired, unknown). */
export function opsKey(bearer: string): OpsKey | null {
  if (!bearer.startsWith("mux-ops-")) return null;
  const k = db.prepare(`SELECT ${KEY_COLS} FROM ops_keys WHERE hash = ? AND revoked_at IS NULL`).get(hash(bearer)) as OpsKey | undefined;
  if (!k || (k.expires_at && k.expires_at < now())) return null;
  if ((k.last_used_at ?? 0) < now() - 60_000) db.prepare("UPDATE ops_keys SET last_used_at = ? WHERE id = ?").run(now(), k.id);
  return k;
}

// ── Secrets out of the log ──────────────────────────────────────────────────────────────────────────────────────────
/** Every secret value mux knows (~/.mux/*.env, its admin token, providers' keys), longest first, and token shapes. */
function secrets(): string[] {
  const out = new Set<string>([config.adminToken]);
  try {
    for (const f of readdirSync(config.home).filter((f) => f.endsWith(".env") || f.endsWith(".key"))) {
      const text = readFileSync(join(config.home, f), "utf8");
      if (f.endsWith(".key")) out.add(text.trim());
      for (const line of text.split("\n")) {
        const m = /^\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*(.*)$/.exec(line);
        if (m) out.add(m[1].trim().replace(/^(['"])(.*)\1$/, "$2"));
      }
    }
  } catch { /* no home yet */ }
  for (const p of listProviders()) { if (p.api_key) out.add(p.api_key); if (p.admin_token) out.add(p.admin_token); }
  return [...out].filter((s) => s && s.length >= 8 && !/^(true|false|\d+|https?:\/\/[^@]*)$/i.test(s)).sort((a, b) => b.length - a.length);
}
const SHAPES = /\b(mux-(?:sk|ops)-[A-Za-z0-9_-]{8,}|hf_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9-]{10,})/g;
export function redact(text: string, known = secrets()): string {
  for (const s of known) text = text.split(s).join("[secret]");
  return text.replace(SHAPES, "[secret]");
}

// ── Scripts ─────────────────────────────────────────────────────────────────────────────────────────────────────────
const NAME = /^[a-z0-9][a-z0-9._-]*\.sh$/i;
/** The deploy scripts as tracked in git (deploy/*.sh, regular files), each with its header comment. */
export async function scripts(): Promise<{ script: string; about: string }[]> {
  const { stdout } = await run("git", ["-C", ROOT, "ls-files", "deploy"], { timeout: 20_000 });
  return stdout.split("\n").filter((f) => /^deploy\/[^/]+$/.test(f) && NAME.test(f.slice(7))).filter((f) => { try { return lstatSync(join(ROOT, f)).isFile(); } catch { return false; } })
    .map((f) => {
      const lines = readFileSync(join(ROOT, f), "utf8").split("\n").slice(1);
      const head: string[] = [];
      for (const l of lines) { if (!l.startsWith("#")) break; head.push(l.replace(/^# ?/, "")); }
      return { script: f.slice(7), about: head.join("\n").slice(0, 2000) };
    });
}

// ── Jobs ────────────────────────────────────────────────────────────────────────────────────────────────────────────
export interface Job { id: string; script: string; args: string[]; env_names: string[]; by: string; head: string | null; pid: number | null; state: "running" | "succeeded" | "failed" | "cancelled" | "lost"; exit_code: number | null; started_at: number; ended_at: number | null; error: string | null }
type Row = Omit<Job, "args" | "env_names"> & { args: string; env_names: string };
const toJob = (r: Row): Job => ({ ...r, args: JSON.parse(r.args), env_names: JSON.parse(r.env_names) });
const logOf = (id: string) => join(DIR, `${id}.log`);
const exitOf = (id: string) => join(DIR, `${id}.exit`);
const alive = (pid: number) => { try { process.kill(pid, 0); return true; } catch (e) { return (e as NodeJS.ErrnoException).code === "EPERM"; } };

/** A job as it is now: one still marked running is finished when its exit file is there, lost when its process is gone. */
function refresh(r: Row): Job {
  if (r.state === "running") {
    const f = exitOf(r.id);
    const code = existsSync(f) ? Number(readFileSync(f, "utf8").trim()) : null;
    if (code != null && Number.isFinite(code)) {
      db.prepare("UPDATE ops_jobs SET state = ?, exit_code = ?, ended_at = ? WHERE id = ?").run(code === 0 ? "succeeded" : "failed", code, statSync(f).mtimeMs, r.id);
      event(code === 0 ? "info" : "warn", "ops", `deploy/${r.script} ${code === 0 ? "succeeded" : `failed (exit ${code})`} (job ${r.id}, ${r.by})`);
    } else if (!r.pid || !alive(r.pid)) {
      db.prepare("UPDATE ops_jobs SET state = 'lost', ended_at = ?, error = ? WHERE id = ?").run(now(), "the process ended without an exit code (killed?)", r.id);
    } else return toJob(r);
    return toJob(db.prepare("SELECT * FROM ops_jobs WHERE id = ?").get(r.id) as Row);
  }
  return toJob(r);
}
export const jobs = (limit = 20): Job[] => (db.prepare("SELECT * FROM ops_jobs ORDER BY started_at DESC LIMIT ?").all(Math.min(Math.max(limit, 1), 200)) as Row[]).map(refresh);
export function job(id?: string): Job | undefined {
  const r = (id ? db.prepare("SELECT * FROM ops_jobs WHERE id = ?").get(id) : db.prepare("SELECT * FROM ops_jobs ORDER BY started_at DESC LIMIT 1").get()) as Row | undefined;
  return r ? refresh(r) : undefined;
}

class OpsError extends Error { constructor(message: string, readonly status = 400) { super(message); } }

// Variables a job may not set: they change how the shell, git, node or the loader behave, or are mux's own.
const DENY = new Set(["PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "IFS", "ENV", "BASH_ENV", "CDPATH", "PS4", "SHELLOPTS", "BASHOPTS", "NODE_OPTIONS", "PYTHONPATH", "PYTHONSTARTUP", "PERL5LIB", "PERL5OPT", "RUBYOPT"]);
const DENY_PREFIX = ["DYLD_", "LD_", "GIT_", "MUX_", "BASH_FUNC"];
function checkInput(args: unknown, env: unknown): { args: string[]; env: Record<string, string> } {
  const a = args ?? [];
  if (!Array.isArray(a) || a.length > 30 || a.some((x) => typeof x !== "string" || x.length > 1000 || x.includes("\0"))) throw new OpsError("args: up to 30 strings of up to 1000 characters");
  const e = (env ?? {}) as Record<string, unknown>;
  if (typeof e !== "object" || Array.isArray(e) || Object.keys(e).length > 20) throw new OpsError("env: an object of up to 20 variables");
  for (const [k, v] of Object.entries(e)) {
    if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(k)) throw new OpsError(`env: ${k} is not a variable name (capitals, digits, _)`);
    if (DENY.has(k) || DENY_PREFIX.some((p) => k.startsWith(p))) throw new OpsError(`env: ${k} may not be set by a job`);
    if (typeof v !== "string" || v.length > 2000 || v.includes("\0")) throw new OpsError(`env: ${k} must be a string of up to 2000 characters`);
  }
  return { args: a as string[], env: e as Record<string, string> };
}

/** Pull main (fast-forward only), then run deploy/<script> with the args and env, in a process group of its own. */
export async function startJob(input: { script?: unknown; args?: unknown; env?: unknown }, by: string): Promise<Job> {
  const running = jobs(5).find((j) => j.state === "running");
  if (running) throw new OpsError(`job ${running.id} (deploy/${running.script}) is still running: one job at a time; follow it with job_status, or cancel_job it`, 409);
  const script = String(input.script ?? "").replace(/^(\.\/)?deploy\//, "");
  if (!NAME.test(script)) throw new OpsError("script: the file name of a script in deploy/, e.g. video-h3.sh");
  const { args, env } = checkInput(input.args, input.env);
  try { await run("git", ["-C", ROOT, "pull", "--ff-only", "-q", "origin", "main"], { timeout: 180_000 }); }
  catch (e) { throw new OpsError(`git pull --ff-only origin main failed on the Mac, nothing was run: ${redact(((e as { stderr?: string }).stderr || (e as Error).message).trim()).slice(0, 1500)}`, 409); }
  if (!(await scripts()).some((s) => s.script === script)) throw new OpsError(`deploy/${script} is not a script on main`, 404);
  const head = (await run("git", ["-C", ROOT, "rev-parse", "--short", "HEAD"], { timeout: 10_000 })).stdout.trim();
  mkdirSync(DIR, { recursive: true });
  const id = `${new Date().toISOString().slice(0, 10).replace(/-/g, "")}-${randomBytes(3).toString("hex")}`;
  const out = openSync(logOf(id), "a");
  let pid: number | undefined;
  try {
    // The wrapper writes the script's exit code where refresh() finds it, even after mux has restarted.
    const child = spawn("/bin/bash", ["-c", 'echo "→ deploy/$0 $* (main at $MUX_OPS_HEAD)"; bash "deploy/$0" "$@"; c=$?; echo "→ exit $c"; echo $c > "$MUX_OPS_EXIT"', script, ...args],
      { cwd: ROOT, env: { ...process.env, ...env, MUX_OPS_EXIT: exitOf(id), MUX_OPS_HEAD: head }, detached: true, stdio: ["ignore", out, out] });
    pid = child.pid;
    child.unref();
  } finally { closeSync(out); }
  if (!pid) throw new OpsError("the job did not start", 500);
  db.prepare("INSERT INTO ops_jobs(id, script, args, env_names, by, head, pid, state, started_at) VALUES(?, ?, ?, ?, ?, ?, ?, 'running', ?)")
    .run(id, script, JSON.stringify(args), JSON.stringify(Object.keys(env)), by, head, pid, now());
  event("warn", "ops", `${by} started deploy/${script}${args.length ? ` ${args.join(" ")}` : ""}${Object.keys(env).length ? ` (env ${Object.keys(env).join(", ")})` : ""} at ${head}: job ${id}`);
  return job(id)!;
}

export function cancelJob(id: string, by: string): Job {
  const j = job(id);
  if (!j) throw new OpsError("no such job", 404);
  if (j.state !== "running" || !j.pid) return j;
  try { process.kill(-j.pid, "SIGTERM"); } catch { /* gone */ }
  setTimeout(() => { try { process.kill(-j.pid!, "SIGKILL"); } catch { /* gone */ } }, 10_000).unref();
  db.prepare("UPDATE ops_jobs SET state = 'cancelled', ended_at = ? WHERE id = ?").run(now(), id);
  event("warn", "ops", `${by} cancelled job ${id} (deploy/${j.script})`);
  return job(id)!;
}

/** Part of a job's log from a byte offset (at most 64 kB), or its last lines; secrets masked. */
export function readLog(id: string, opts: { offset?: number; lines?: number }): { text: string; offset: number; size: number } {
  const f = logOf(id);
  if (!existsSync(f)) throw new OpsError("no log for that job", 404);
  const size = statSync(f).size;
  const fd = openSync(f, "r");
  try {
    if (opts.offset != null) {
      const from = Math.min(Math.max(0, opts.offset), size), len = Math.min(size - from, 64 * 1024);
      const buf = Buffer.alloc(len); readSync(fd, buf, 0, len, from);
      return { text: redact(buf.toString("utf8")), offset: from + len, size };
    }
    const len = Math.min(size, 256 * 1024), buf = Buffer.alloc(len); readSync(fd, buf, 0, len, size - len);
    // Progress bars rewrite one line with \r: keep what the line says last.
    const lines = buf.toString("utf8").split("\n").map((l) => l.split("\r").filter(Boolean).pop() ?? "");
    return { text: redact(lines.slice(-Math.min(Math.max(opts.lines ?? 60, 1), 400)).join("\n")), offset: size, size };
  } finally { closeSync(fd); }
}

/** The Mac as a session needs it before a deploy: main, disks, memory, the loaded models, the job running. */
export async function macState() {
  const git = async (...a: string[]) => (await run("git", ["-C", ROOT, ...a], { timeout: 30_000 })).stdout.trim();
  await git("fetch", "-q", "origin", "main").catch(() => undefined);
  const free = (p: string) => { try { const s = statfsSync(p); return Math.round((s.bavail * s.bsize) / 1e9); } catch { return null; } };
  const { status } = await import("./runtime/manager.js");
  const cold = settings().coldStorageDir;
  return {
    main: { head: await git("rev-parse", "--short", "HEAD"), origin: await git("rev-parse", "--short", "origin/main").catch(() => null),
      behind: Number(await git("rev-list", "--count", "HEAD..origin/main").catch(() => "0")), ahead: Number(await git("rev-list", "--count", "origin/main..HEAD").catch(() => "0")) },
    disk_free_gb: { internal: free(config.modelsDir), cold_drive: existsSync(cold) ? free(cold) : null },
    memory_gb: { total: Math.round(totalmem() / 1e9), free: Math.round(freemem() / 1e9) },
    loaded: (await status()).map((i) => ({ model: i.id, state: i.state, gb: Math.round(i.estimateGb) })),
    job: jobs(5).find((j) => j.state === "running") ?? null,
  };
}

// ── Cold storage, for a session making room ─────────────────────────────────────────────────────────────────────────
/** The internal disk, the drive, every known folder (compact), the moves under way and what the policy would send. */
export function storageView() {
  const GB = 1024 ** 3;
  return {
    internal_free_gb: Math.round(freeGb()), drive: { online: driveOnline(), free_gb: driveOnline() ? Math.round(freeGb(coldRoot())) : null },
    moving: moving().map((m) => ({ folder: m.path.split("/").pop(), dir: m.dir === "out" ? "to the drive" : "to the internal disk", phase: m.phase, gb: Math.round(m.total / GB * 10) / 10, done: m.total ? Math.round((m.done / m.total) * 100) / 100 : 0, eta_s: m.eta_s })),
    folders: folders().map((f) => ({ folder: f.path.split("/").pop(), models: f.models, where: f.state, gb: Math.round(f.bytes / GB * 10) / 10, last_used: f.last_used ? new Date(f.last_used).toISOString() : null, ...(f.error ? { error: f.error } : {}) })),
    policy_would_send: plan().out.map((p) => ({ folder: p.path.split("/").pop(), gb: Math.round(p.gb * 10) / 10, why: p.why })),
  };
}

// ── Admin API (the MCP server calls these; on Railway they go to the Mac) ───────────────────────────────────────────
const fail = (reply: { code: (n: number) => { send: (b: unknown) => unknown } }, e: unknown) => reply.code(e instanceof OpsError ? e.status : 500).send({ error: (e as Error).message });

/** Keys live where sessions connect (both roles); everything else runs on the node. */
export function registerOpsKeys(api: FastifyInstance) {
  api.get("/ops/keys", async () => listOpsKeys());
  api.post("/ops/keys", async (req) => { const b = (req.body ?? {}) as { name?: string; expiresInDays?: number }; return createOpsKey(b.name || "coding session", b.expiresInDays ?? 30); });
  api.delete("/ops/keys/:id", async (req) => { revokeOpsKey((req.params as { id: string }).id); return { ok: true }; });
}

export function registerOps(api: FastifyInstance) {
  registerOpsKeys(api);
  api.get("/ops/mac", async (req, reply) => { try { return await macState(); } catch (e) { return fail(reply, e); } });
  api.get("/ops/scripts", async (req, reply) => { try { return await scripts(); } catch (e) { return fail(reply, e); } });
  api.get("/ops/jobs", async (req) => jobs(Number((req.query as { limit?: string }).limit ?? 20)));
  api.post("/ops/jobs", async (req, reply) => { try { const b = (req.body ?? {}) as { script?: unknown; args?: unknown; env?: unknown; by?: string }; return await startJob(b, String(b.by ?? "admin").slice(0, 80)); } catch (e) { return fail(reply, e); } });
  api.get("/ops/jobs/latest", async (req, reply) => job() ?? reply.code(404).send({ error: "no job yet" }));
  api.get("/ops/jobs/:id", async (req, reply) => job((req.params as { id: string }).id) ?? reply.code(404).send({ error: "no such job" }));
  api.get("/ops/jobs/:id/log", async (req, reply) => {
    const q = req.query as { offset?: string; lines?: string };
    try { return readLog((req.params as { id: string }).id, { offset: q.offset != null ? Number(q.offset) : undefined, lines: q.lines != null ? Number(q.lines) : undefined }); } catch (e) { return fail(reply, e); }
  });
  api.get("/ops/storage", async () => storageView());
  api.post("/ops/storage/make-room", async (req, reply) => {
    const b = (req.body ?? {}) as { free_gb?: number; min_idle_h?: number; dry_run?: boolean; by?: string };
    const gb = Number(b.free_gb);
    if (!Number.isFinite(gb) || gb <= 0 || gb > 2000) return reply.code(400).send({ error: "free_gb: how many GB should be free on the internal disk (above the reserve)" });
    try {
      const r = await makeRoomFor(gb, { minIdleH: b.min_idle_h != null ? Number(b.min_idle_h) : undefined, dryRun: !!b.dry_run });
      if (!r.dry_run && r.queued.length) event("warn", "ops", `${String(b.by ?? "admin").slice(0, 80)} made room for ${gb} GB: ${r.queued.map((q) => q.folder).join(", ")} going to the drive`);
      return r;
    } catch (e) { return reply.code(409).send({ error: (e as Error).message }); }
  });
  api.post("/ops/storage/models/:id/:dir", async (req, reply) => {
    const { id, dir } = req.params as { id: string; dir: string };
    if (dir !== "in" && dir !== "out") return reply.code(400).send({ error: "dir: in or out" });
    try {
      const moved = moveModel(id, dir);
      event("warn", "ops", `${String(((req.body ?? {}) as { by?: string }).by ?? "admin").slice(0, 80)} moved ${id} ${dir === "out" ? "to the drive" : "to the internal disk"}`);
      return { model: id, queued: moved.map((m) => ({ folder: m.path.split("/").pop(), phase: m.phase, gb: Math.round(m.total / 1024 ** 3 * 10) / 10 })), note: moved.length ? "follow it with storage_status" : `nothing to move: ${id} is already ${dir === "out" ? "on the drive" : "internal"}` };
    } catch (e) { return reply.code(400).send({ error: (e as Error).message }); }
  });
  api.post("/ops/jobs/:id/cancel", async (req, reply) => { try { return cancelJob((req.params as { id: string }).id, String(((req.body ?? {}) as { by?: string }).by ?? "admin").slice(0, 80)); } catch (e) { return fail(reply, e); } });
}

/** On a gateway: the jobs are the Mac's, so every /ops call but the keys goes to the first online mux node. */
export function registerOpsGateway(api: FastifyInstance) {
  registerOpsKeys(api);
  const forward = async (req: { method: string; url: string; body?: unknown }, reply: { code: (n: number) => { send: (b: unknown) => unknown; header: (k: string, v: string) => { send: (b: unknown) => unknown } } }) => {
    const nodes = listProviders().filter((p) => p.kind === "mux" && p.enabled && p.admin_token);
    const node = nodes.find((p) => p.status === "online") ?? nodes[0];
    if (!node) return reply.code(503).send({ error: "no mux node is joined to this gateway" });
    try {
      const r = await fetch(`${node.base_url}/api/admin${req.url.slice(req.url.indexOf("/ops/"))}`, {
        method: req.method, signal: AbortSignal.timeout(240_000),
        headers: { authorization: `Bearer ${node.admin_token}`, ...(req.body !== undefined ? { "content-type": "application/json" } : {}) },
        body: req.body !== undefined && req.method !== "GET" ? JSON.stringify(req.body) : undefined,
      });
      return reply.code(r.status).header("content-type", r.headers.get("content-type") ?? "application/json").send(Buffer.from(await r.arrayBuffer()));
    } catch (e) { return reply.code(502).send({ error: `${node.name}: ${(e as Error).message}` }); }
  };
  for (const p of ["/ops/mac", "/ops/scripts", "/ops/jobs", "/ops/jobs/*", "/ops/storage", "/ops/storage/*"]) api.all(p, forward as never);
}
