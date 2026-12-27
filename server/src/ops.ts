import { execFile, spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { closeSync, existsSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, readSync, rmSync, statfsSync, statSync } from "node:fs";
import { freemem, totalmem } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import type { FastifyInstance } from "fastify";
import { config } from "./config.js";
import { db, event, settings } from "./db.js";
import { listProviders } from "./providers.js";
import { trainingHold } from "./gpu-hold.js";
import { coldRoot, driveOnline, folders, freeGb, makeRoomFor, moveModel, moving, plan } from "./storage.js";

/**
 * Operations for a coding session (owner, 2026-12-25: "Make the mcp so a coding session can do this"): a session that
 * pushed a deploy script to main runs it on this Mac itself, instead of asking the owner to paste commands. It can only
 * run `deploy/*.sh` as tracked on main (main moves by fast-forward only), one job per lane (download, gpu, light;
 * see Lanes below), with its own arguments and environment variables; it follows the job's log and can stop it. The log is kept here and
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
// Lanes (2026-12-27): older rows have none and were run in ROOT, one at a time: read as gpu, main.
{
  const cols = (db.prepare("PRAGMA table_info(ops_jobs)").all() as { name: string }[]).map((c) => c.name);
  if (!cols.includes("lane")) db.exec("ALTER TABLE ops_jobs ADD COLUMN lane TEXT");
  if (!cols.includes("tree")) db.exec("ALTER TABLE ops_jobs ADD COLUMN tree TEXT");
}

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
/** The deploy scripts as tracked in git (deploy/*.sh, regular files), each with its header comment and its lane. */
export async function scripts(): Promise<{ script: string; about: string; lane: string; lane_modes?: Record<string, string>; min_free_gb?: number }[]> {
  const { stdout } = await run("git", ["-C", ROOT, "ls-files", "deploy"], { timeout: 20_000 });
  return stdout.split("\n").filter((f) => /^deploy\/[^/]+$/.test(f) && NAME.test(f.slice(7))).filter((f) => { try { return lstatSync(join(ROOT, f)).isFile(); } catch { return false; } })
    .map((f) => {
      const text = readFileSync(join(ROOT, f), "utf8"), lines = text.split("\n").slice(1);
      const head: string[] = [];
      for (const l of lines) { if (!l.startsWith("#")) break; head.push(l.replace(/^# ?/, "")); }
      const d = laneDecl(text);
      return { script: f.slice(7), about: head.join("\n").slice(0, 2000), lane: d.lane, ...(Object.keys(d.modes).length ? { lane_modes: d.modes } : {}), ...(d.min_free_gb != null ? { min_free_gb: d.min_free_gb } : {}) };
    });
}

// ── Lanes ───────────────────────────────────────────────────────────────────────────────────────────────────────────
/**
 * Lanes (2026-12-27: ~10 sessions share this Mac and a 40-minute download held every quick job behind it): each lane runs
 * one job, lanes run side by side. A script says its lane in its header (`# mux-lane: download`), per flag if a mode is
 * lighter than the rest (`# mux-lane: gpu; --download-only=download`); a script that says nothing is `gpu`, as every job
 * was before lanes.
 *  - download: network- and disk-bound fetches to the drive (h3_fetch and SHA checks); nothing built, loaded or restarted.
 *  - gpu: renders, model installs and tests, builds and restarts of mux or a model server. One at a time, as before; it
 *    starts only with the free-memory floor met.
 *  - light: quick jobs that change nothing on this Mac's tree or its servers (a Railway deploy, a status, a log).
 *  - exclusive: runs alone (a restart of the Mac): it starts only with no job running, and nothing starts beside it.
 * Where a job runs: gpu and exclusive in the Mac's own tree (ROOT), pulled to origin/main first, because launchd agents
 * and mux itself run from that tree (an install, a build or a restart has to land there); only gpu and exclusive jobs
 * touch it, one at a time, so a pull never moves files under a running job. download and light jobs run in a detached
 * worktree of origin/main of their own (`~/.mux/ops/wt/<job>`), removed when the job ends; they leave ROOT alone.
 */
export const LANES = ["download", "gpu", "light", "exclusive"] as const;
export type Lane = (typeof LANES)[number];
const WEIGHT: Record<Lane, number> = { download: 0, light: 1, gpu: 2, exclusive: 3 };
const isLane = (s: string): s is Lane => (LANES as readonly string[]).includes(s);
export const inRoot = (l: Lane) => l === "gpu" || l === "exclusive";
/** The free-memory floor (GB, macOS's own figure) a gpu job needs to start; a script may ask for more (`# mux-min-free-gb: N`). */
export const gpuFloorGb = () => { const n = Number(process.env.MUX_OPS_GPU_MIN_FREE_GB); return Number.isFinite(n) && n >= 0 ? n : 16; };

export interface LaneDecl { lane: Lane; modes: Record<string, Lane>; min_free_gb: number | null }
/** A script's lane from its header lines: `# mux-lane: <lane>[; --flag=<lane>…] [(a note)]` and `# mux-min-free-gb: <n>`. */
export function laneDecl(text: string): LaneDecl {
  const out: LaneDecl = { lane: "gpu", modes: {}, min_free_gb: null };
  for (const l of text.split("\n").slice(0, 80)) {
    const m = /^#\s*mux-lane:\s*(.+)$/.exec(l);
    if (m) {
      for (const tok of m[1].replace(/\(.*$/, "").split(/[;,\s]+/).filter(Boolean)) {
        const kv = /^(--?[A-Za-z0-9][\w-]*)=([a-z]+)$/.exec(tok);
        if (kv) { if (isLane(kv[2])) out.modes[kv[1]] = kv[2]; } else if (isLane(tok)) out.lane = tok;
      }
      continue;
    }
    const f = /^#\s*mux-min-free-gb:\s*(\d+)/.exec(l);
    if (f) out.min_free_gb = Number(f[1]);
  }
  return out;
}
/**
 * The lane a run takes: a flag with a lane of its own sets it, but only if every flag given has one (the heaviest
 * wins); any other flag, or none, keeps the script's own lane among them. So `--download-only --railway` stays gpu.
 */
export function laneFor(d: LaneDecl, args: string[]): Lane {
  const flags = args.filter((a) => a.startsWith("-"));
  const mapped = flags.map((a) => d.modes[a] ?? d.modes[a.split("=")[0]]);
  const lanes = mapped.filter((l): l is Lane => !!l);
  if (!lanes.length || lanes.length < flags.length) lanes.push(d.lane);
  return lanes.reduce((a, b) => (WEIGHT[b] > WEIGHT[a] ? b : a));
}

// ── Jobs ────────────────────────────────────────────────────────────────────────────────────────────────────────────
export interface Job { id: string; script: string; args: string[]; env_names: string[]; by: string; head: string | null; pid: number | null; state: "running" | "succeeded" | "failed" | "cancelled" | "lost"; exit_code: number | null; started_at: number; ended_at: number | null; error: string | null; lane: Lane; tree: "main" | "worktree" }
type Row = Omit<Job, "args" | "env_names" | "lane" | "tree"> & { args: string; env_names: string; lane: string | null; tree: string | null };
const toJob = (r: Row): Job => ({ ...r, args: JSON.parse(r.args), env_names: JSON.parse(r.env_names), lane: r.lane && isLane(r.lane) ? r.lane : "gpu", tree: r.tree === "worktree" ? "worktree" : "main" });
const logOf = (id: string) => join(DIR, `${id}.log`);
const exitOf = (id: string) => join(DIR, `${id}.exit`);
const WT = join(DIR, "wt");
const wtOf = (id: string) => join(WT, id);
const ID = /^\d{8}-[0-9a-f]{6}$/;
const alive = (pid: number) => { try { process.kill(pid, 0); return true; } catch (e) { return (e as NodeJS.ErrnoException).code === "EPERM"; } };

/** Remove a job's worktree (the job's own wrapper does it when the script ends; this catches a cancel or a kill). */
function dropWorktree(id: string) {
  if (!ID.test(id) || !existsSync(wtOf(id))) return;
  execFile("git", ["-C", ROOT, "worktree", "remove", "--force", wtOf(id)], { timeout: 60_000 }, (e) => {
    if (e) { try { rmSync(wtOf(id), { recursive: true, force: true }); } catch { /* left for the next sweep */ } }
    execFile("git", ["-C", ROOT, "worktree", "prune"], { timeout: 60_000 }, () => undefined);
  });
}
/** Worktrees whose job is no longer running (a restart, a cancel, a kill), removed. */
export function sweepWorktrees() {
  let dirs: string[] = [];
  try { dirs = readdirSync(WT); } catch { return; }
  const running = new Set(runningJobs().map((j) => j.id));
  for (const d of dirs) if (!running.has(d)) dropWorktree(d);
}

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
    if (r.tree === "worktree") dropWorktree(r.id);
    return toJob(db.prepare("SELECT * FROM ops_jobs WHERE id = ?").get(r.id) as Row);
  }
  return toJob(r);
}
export const jobs = (limit = 20): Job[] => (db.prepare("SELECT * FROM ops_jobs ORDER BY started_at DESC LIMIT ?").all(Math.min(Math.max(limit, 1), 200)) as Row[]).map(refresh);
export const runningJobs = (): Job[] => (db.prepare("SELECT * FROM ops_jobs WHERE state = 'running' ORDER BY started_at DESC").all() as Row[]).map(refresh).filter((j) => j.state === "running");
export function job(id?: string): Job | undefined {
  const r = (id ? db.prepare("SELECT * FROM ops_jobs WHERE id = ?").get(id) : db.prepare("SELECT * FROM ops_jobs ORDER BY started_at DESC LIMIT 1").get()) as Row | undefined;
  return r ? refresh(r) : undefined;
}
/** Each lane and the job running in it, if any. */
export function laneView() {
  const running = runningJobs();
  return Object.fromEntries(LANES.map((l) => [l, running.find((j) => j.lane === l) ?? null])) as Record<Lane, Job | null>;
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

// One start at a time: two starts at once must not both find a lane free, nor run git in ROOT together.
let gate: Promise<unknown> = Promise.resolve();
const serial = <T>(f: () => Promise<T>): Promise<T> => { const p = gate.then(f, f); gate = p.catch(() => undefined); return p; };
const gitErr = (e: unknown) => redact(((e as { stderr?: string }).stderr || (e as Error).message).trim()).slice(0, 1500);

/** The lane a script would take with these args, as its header on origin/main says (after a fetch). */
async function declOnMain(script: string): Promise<LaneDecl> {
  const { stdout } = await run("git", ["-C", ROOT, "ls-tree", "origin/main", `deploy/${script}`], { timeout: 20_000 });
  if (!/^100(644|755) blob /.test(stdout)) throw new OpsError(`deploy/${script} is not a script on main`, 404);
  return laneDecl((await run("git", ["-C", ROOT, "show", `origin/main:deploy/${script}`], { timeout: 20_000, maxBuffer: 4 << 20 })).stdout);
}

export async function freeMemoryGb(): Promise<number> {
  const { systemStats } = await import("./runtime/system.js");
  return (await systemStats()).memFreeGb;
}

/**
 * Fetch origin/main, take the script's lane from its header there, check the lane is free (and for gpu the memory
 * floor), then run deploy/<script> in a process group of its own: in ROOT after a fast-forward (gpu, exclusive), or in
 * a detached worktree of origin/main of its own (download, light).
 */
export function startJob(input: { script?: unknown; args?: unknown; env?: unknown; min_free_gb?: unknown }, by: string): Promise<Job> {
  return serial(() => start(input, by));
}
async function start(input: { script?: unknown; args?: unknown; env?: unknown; min_free_gb?: unknown }, by: string): Promise<Job> {
  const script = String(input.script ?? "").replace(/^(\.\/)?deploy\//, "");
  if (!NAME.test(script)) throw new OpsError("script: the file name of a script in deploy/, e.g. video-h3.sh");
  const { args, env } = checkInput(input.args, input.env);
  let floorAsked: number | null = null;
  if (input.min_free_gb != null) {
    floorAsked = Number(input.min_free_gb);
    if (!Number.isFinite(floorAsked) || floorAsked < 0 || floorAsked > 100000) throw new OpsError("min_free_gb: GB of free memory a gpu job needs to start (0 to skip the check)");
  }
  sweepWorktrees();
  const fetch = () => run("git", ["-C", ROOT, "fetch", "-q", "origin", "main"], { timeout: 180_000 });
  try { await fetch().catch(async () => { await new Promise((r) => setTimeout(r, 2000)); return fetch(); }); }
  catch (e) { throw new OpsError(`git fetch origin main failed on the Mac, nothing was run: ${gitErr(e)}`, 409); }
  const decl = await declOnMain(script);
  const lane = laneFor(decl, args);

  const running = runningJobs();
  const busy = (j: Job, why: string) => new OpsError(`${why}: job ${j.id} (deploy/${j.script}, lane ${j.lane}) is running. One job per lane (${LANES.join(", ")}); follow it with job_status, or cancel_job it`, 409);
  const alone = running.find((j) => j.lane === "exclusive");
  if (alone) throw busy(alone, "an exclusive job runs alone");
  if (lane === "exclusive" && running.length) throw busy(running[0], `deploy/${script} is exclusive and starts only with no job running`);
  const inLane = running.find((j) => j.lane === lane);
  if (inLane) throw busy(inLane, `the ${lane} lane is busy (one job at a time in a lane)`);
  if (lane === "gpu" || lane === "exclusive") {
    const t = trainingHold();
    if (t) throw new OpsError(`the gpu lane is held by LoRA training ${t.id} (${t.status}): one training at a time holds it (docs/lora-training.md); wait for it, or cancel it with POST /v1/loras/trainings/${t.id}/cancel`, 409);
  }
  const same = running.find((j) => j.script === script);
  if (same) throw busy(same, `deploy/${script} is already running in another lane`);

  if (lane === "gpu") {
    const floor = floorAsked ?? Math.max(gpuFloorGb(), decl.min_free_gb ?? 0);
    if (floor > 0) {
      const free = await freeMemoryGb();
      if (free < floor) throw new OpsError(`the gpu lane needs ${floor} GB of free memory to start and the Mac has ${free.toFixed(1)} GB free now (macOS's own figure): nothing was run. mac_status lists the loaded models; wait, free memory, or pass min_free_gb (0 skips the check) if the script frees memory itself`, 409);
    }
  }

  mkdirSync(DIR, { recursive: true });
  const id = `${new Date().toISOString().slice(0, 10).replace(/-/g, "")}-${randomBytes(3).toString("hex")}`;
  let cwd = ROOT, head: string, wt = "";
  if (inRoot(lane)) {
    try { await run("git", ["-C", ROOT, "merge", "--ff-only", "-q", "origin/main"], { timeout: 180_000 }); }
    catch (e) { throw new OpsError(`git pull --ff-only origin main failed on the Mac (main does not fast-forward), nothing was run: ${gitErr(e)}`, 409); }
    if (!(await scripts()).some((s) => s.script === script)) throw new OpsError(`deploy/${script} is not a script on main`, 404);
    head = (await run("git", ["-C", ROOT, "rev-parse", "--short", "HEAD"], { timeout: 10_000 })).stdout.trim();
  } else {
    wt = wtOf(id); mkdirSync(WT, { recursive: true });
    try { await run("git", ["-C", ROOT, "worktree", "add", "-q", "--detach", wt, "origin/main"], { timeout: 180_000 }); }
    catch (e) { throw new OpsError(`could not make a worktree of origin/main for the job, nothing was run: ${gitErr(e)}`, 500); }
    cwd = wt;
    head = (await run("git", ["-C", wt, "rev-parse", "--short", "HEAD"], { timeout: 10_000 })).stdout.trim();
  }

  const out = openSync(logOf(id), "a");
  let pid: number | undefined;
  try {
    // The wrapper writes the script's exit code where refresh() finds it, even after mux has restarted, then removes
    // the job's worktree (if it has one). A cancel or a kill leaves the worktree to sweepWorktrees().
    const child = spawn("/bin/bash", ["-c", [
      'echo "→ deploy/$0 $* (main at $MUX_OPS_HEAD, lane $MUX_OPS_LANE${MUX_OPS_WT:+, in a worktree of its own})"',
      'bash "deploy/$0" "$@"; c=$?; echo "→ exit $c"; echo $c > "$MUX_OPS_EXIT"',
      'if [ -n "$MUX_OPS_WT" ]; then cd / && { git -C "$MUX_OPS_ROOT" worktree remove --force "$MUX_OPS_WT" >/dev/null 2>&1 || rm -rf "$MUX_OPS_WT"; git -C "$MUX_OPS_ROOT" worktree prune >/dev/null 2>&1; }; fi',
    ].join("\n"), script, ...args],
    { cwd, env: { ...process.env, ...env, MUX_OPS_EXIT: exitOf(id), MUX_OPS_HEAD: head, MUX_OPS_LANE: lane, MUX_OPS_WT: wt, MUX_OPS_ROOT: ROOT }, detached: true, stdio: ["ignore", out, out] });
    pid = child.pid;
    child.unref();
  } finally { closeSync(out); }
  if (!pid) { if (wt) dropWorktree(id); throw new OpsError("the job did not start", 500); }
  db.prepare("INSERT INTO ops_jobs(id, script, args, env_names, by, head, pid, state, started_at, lane, tree) VALUES(?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?)")
    .run(id, script, JSON.stringify(args), JSON.stringify(Object.keys(env)), by, head, pid, now(), lane, wt ? "worktree" : "main");
  event("warn", "ops", `${by} started deploy/${script}${args.length ? ` ${args.join(" ")}` : ""}${Object.keys(env).length ? ` (env ${Object.keys(env).join(", ")})` : ""} at ${head} in lane ${lane}: job ${id}`);
  return job(id)!;
}

export function cancelJob(id: string, by: string): Job {
  const j = job(id);
  if (!j) throw new OpsError("no such job", 404);
  if (j.state !== "running" || !j.pid) return j;
  try { process.kill(-j.pid, "SIGTERM"); } catch { /* gone */ }
  setTimeout(() => { try { process.kill(-j.pid!, "SIGKILL"); } catch { /* gone */ } if (j.tree === "worktree") dropWorktree(j.id); }, 10_000).unref();
  db.prepare("UPDATE ops_jobs SET state = 'cancelled', ended_at = ? WHERE id = ?").run(now(), id);
  event("warn", "ops", `${by} cancelled job ${id} (deploy/${j.script}, lane ${j.lane})`);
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
    memory_gb: { total: Math.round(totalmem() / 1e9), free: Math.round(freemem() / 1e9), available: Math.round(await freeMemoryGb().catch(() => freemem() / 1e9)) },
    loaded: (await status()).map((i) => ({ model: i.id, state: i.state, gb: Math.round(i.estimateGb) })),
    job: runningJobs()[0] ?? null,
    lanes: laneView(),
    gpu_min_free_gb: gpuFloorGb(),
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
  api.post("/ops/jobs", async (req, reply) => { try { const b = (req.body ?? {}) as { script?: unknown; args?: unknown; env?: unknown; min_free_gb?: unknown; by?: string }; return await startJob(b, String(b.by ?? "admin").slice(0, 80)); } catch (e) { return fail(reply, e); } });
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
