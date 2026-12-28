import { createReadStream, createWriteStream, existsSync, mkdirSync, promises as fsp, realpathSync, statSync, statfsSync, writeFileSync } from "node:fs";
import { basename, dirname, join, relative, sep } from "node:path";
import { pipeline } from "node:stream/promises";
import { Transform } from "node:stream";
import { config } from "./config.js";
import { db, event, json, now, settings } from "./db.js";
import { getModel, listModels, type Model } from "./models.js";
import { noteWait, statusUrl, usage } from "./activity.js";

/**
 * Cold storage (owner, 2026-12-23: "Mux have now an external harddrive, use it for cold storage of models and we
 * hotswap them in when a tenant is requesting them"). Docs: docs/cold-storage.md.
 *
 * A model's weights are one or more folders directly under ~/.mux/models. A folder nobody has asked for in a while goes
 * to the external drive (settings.coldStorageDir) and is taken off the internal disk; a request for one of its models
 * brings it back to the same path, so nothing that reads it (a llama-server, a launchd model server's plist) changes.
 * The drive keeps its copy after a folder comes back, so sending it out again is only a delete once the copy is checked
 * to be the same (every file's size and modification time).
 *
 * Which folders a model needs: a model mux runs itself (llama.cpp, MLX) says so by its `path`; a model a launchd server
 * runs is told by the admin API (`PUT /api/admin/storage/folders`, deploy/cold-storage.sh), since only its plist knows.
 * A folder shared by several models goes out only when none of them is wanted, and comes in for any of them.
 */

db.exec(`
CREATE TABLE IF NOT EXISTS cold_folders (
  path TEXT PRIMARY KEY,                 -- the folder on the internal disk, directly under the models folder
  models TEXT NOT NULL DEFAULT '[]',     -- the model ids that need it
  explicit INTEGER NOT NULL DEFAULT 0,   -- set by the admin API (else taken from a model's path)
  state TEXT NOT NULL DEFAULT 'internal',-- internal | external
  cold_copy INTEGER NOT NULL DEFAULT 0,  -- the drive holds a checked copy
  bytes INTEGER NOT NULL DEFAULT 0, files INTEGER NOT NULL DEFAULT 0,
  last_used INTEGER, moved_at INTEGER, error TEXT
);
`);

const GB = 1024 ** 3;

export interface Folder {
  path: string; models: string[]; explicit: boolean; state: "internal" | "external"; cold_copy: boolean;
  bytes: number; files: number; last_used: number | null; moved_at: number | null; error: string | null;
}
type Row = Omit<Folder, "models" | "explicit" | "cold_copy"> & { models: string; explicit: number; cold_copy: number };
const fromRow = (r: Row): Folder => ({ ...r, models: json(r.models, []), explicit: !!r.explicit, cold_copy: !!r.cold_copy });
export const folders = (): Folder[] => (db.prepare("SELECT * FROM cold_folders ORDER BY path").all() as Row[]).map(fromRow);
const folder = (path: string): Folder | undefined => { const r = db.prepare("SELECT * FROM cold_folders WHERE path = ?").get(path) as Row | undefined; return r && fromRow(r); };
function save(f: Folder) {
  db.prepare(`INSERT INTO cold_folders(path, models, explicit, state, cold_copy, bytes, files, last_used, moved_at, error)
    VALUES(@path, @models, @explicit, @state, @cold_copy, @bytes, @files, @last_used, @moved_at, @error)
    ON CONFLICT(path) DO UPDATE SET models = @models, explicit = @explicit, state = @state, cold_copy = @cold_copy, bytes = @bytes,
      files = @files, last_used = @last_used, moved_at = @moved_at, error = @error`)
    .run({ ...f, models: JSON.stringify(f.models), explicit: f.explicit ? 1 : 0, cold_copy: f.cold_copy ? 1 : 0 });
}

/** Folders never moved, whatever names them: shared caches. */
const SHARED = new Set(["hf", "torch", "imported", "tmp"]);

// A path not there (yet: weights downloaded to the drive, PUT /storage/folders before they come in) resolves through its
// nearest existing parent, so a models folder reached through a link still compares with it
const real = (p: string): string => { try { return realpathSync(p); } catch { const d = dirname(p); return d === p ? p : join(real(d), basename(p)); } };

/** Where `p` is under the models folder, as path segments (both sides with symlinks resolved), or null outside it. */
function under(p: string): string[] | null {
  const rel = relative(real(config.modelsDir), real(p));
  if (!rel || rel.startsWith("..") || rel.startsWith(sep)) return null;
  return rel.split(sep);
}

/** The folder directly under the models folder that holds `p`, or null (outside it, a shared cache, the folder itself). */
export function topFolder(p: string | null | undefined): string | null {
  const parts = p ? under(p) : null;
  if (!parts || SHARED.has(parts[0])) return null;
  return join(config.modelsDir, parts[0]);
}

/** The folders a model needs: the admin's word for it, else what its own path says (a model mux runs). */
export function foldersOf(m: Model): Folder[] {
  const named = folders().filter((f) => f.models.includes(m.id));
  if (named.some((f) => f.explicit)) return named;
  const out = new Map(named.map((f) => [f.path, f]));
  if (m.backend === "llamacpp" || m.backend === "mlx") {
    for (const p of [m.path, m.mmproj]) {
      const top = topFolder(p);
      if (!top || out.has(top)) continue;
      const f = folder(top) ?? newFolder(top);
      if (!f.models.includes(m.id)) { f.models.push(m.id); save(f); }
      out.set(top, f);
    }
  }
  return [...out.values()];
}

function newFolder(path: string, models: string[] = [], explicit = false): Folder {
  // Not on the internal disk and not on the drive either: missing, which is the runtime's to say (model_missing)
  const f: Folder = { path, models, explicit, state: !existsSync(path) && existsSync(coldPath(path)) ? "external" : "internal", cold_copy: false, bytes: 0, files: 0, last_used: null, moved_at: null, error: null };
  save(f);
  return f;
}

/** The admin's list of a launchd server's folders for a model (replaces what it said before for that model). */
export function setFolders(model: string, paths: string[]) {
  // Every path checked before anything changes: a refused list leaves the model's folders as they were
  for (const p of paths) if (!topFolder(p) || under(p)?.length !== 1) throw new Error(`${p} is not a folder directly under ${config.modelsDir} (or it is a shared cache)`);
  const tops = paths.map((p) => topFolder(p)!);
  for (const f of folders()) if (f.models.includes(model) && !tops.includes(f.path)) { f.models = f.models.filter((x) => x !== model); save(f); }
  for (const top of tops) {
    const f = folder(top) ?? newFolder(top);
    if (!f.models.includes(model)) f.models.push(model);
    f.explicit = true;
    save(f);
  }
}

// ── the drive ─────────────────────────────────────────────────────────────────────────────────────────────────────

export const coldRoot = () => settings().coldStorageDir;

/** The drive is connected: its volume is there and is not the internal disk (an unmounted /Volumes/X is a plain
 *  folder on the internal disk, and must never be written to). */
export function driveOnline(): boolean {
  const root = coldRoot();
  if (!root) return false;
  const volume = root.startsWith("/Volumes/") ? join("/Volumes", root.split("/")[2] ?? "") : dirname(root);
  try {
    if (statSync(volume).dev === statSync(config.modelsDir).dev && !process.env.MUX_COLD_SAME_DISK_OK) return false;
    mkdirSync(root, { recursive: true });
    const marker = join(volume, ".metadata_never_index");
    if (volume.startsWith("/Volumes/") && !existsSync(marker)) { try { writeFileSync(marker, ""); } catch { /* Spotlight may index it */ } }
    return true;
  } catch { return false; }
}

const coldPath = (f: Folder | string) => join(coldRoot(), basename(typeof f === "string" ? f : f.path));
export const freeGb = (dir = config.modelsDir) => { try { const s = statfsSync(dir); return (s.bavail * s.bsize) / GB; } catch { return 0; } };

// ── copying ───────────────────────────────────────────────────────────────────────────────────────────────────────

type Manifest = Map<string, { size: number; mtime: number; link?: string }>;

/** Every file under `dir`: its size and modification time (to the second), and where a symlink points. */
export async function manifest(dir: string): Promise<Manifest> {
  const out: Manifest = new Map();
  async function walk(d: string) {
    for (const e of await fsp.readdir(d, { withFileTypes: true })) {
      const p = join(d, e.name), rel = relative(dir, p);
      if (e.isSymbolicLink()) out.set(rel, { size: 0, mtime: 0, link: await fsp.readlink(p) });
      else if (e.isDirectory()) await walk(p);
      else if (e.isFile()) { const s = await fsp.stat(p); out.set(rel, { size: s.size, mtime: Math.floor(s.mtimeMs / 1000) }); }
    }
  }
  await walk(dir);
  return out;
}

/** The first difference between two manifests, in words, or null when they match. Times may differ by up to 2 s: a
 *  drive formatted exFAT or FAT keeps coarser times than APFS and rounds some (12.996 s is kept as 13.00 s), so an exact
 *  second turned a good copy of fasth3-omni-8step into "does not match" on every try (2026-12-25). Sizes stay exact. */
export function manifestDiff(a: Manifest, b: Manifest): string | null {
  for (const [k, v] of a) {
    const w = b.get(k);
    if (!w) return `${k} is missing`;
    if (w.link !== v.link) return `${k}: the link differs`;
    if (w.size !== v.size) return `${k}: ${w.size} bytes, not ${v.size}`;
    if (Math.abs(w.mtime - v.mtime) > 2) return `${k}: its time differs by ${Math.abs(w.mtime - v.mtime)} s`;
  }
  for (const k of b.keys()) if (!a.has(k)) return `${k} is extra`;
  return null;
}
export const sameManifest = (a: Manifest, b: Manifest): boolean => manifestDiff(a, b) === null;
const totals = (m: Manifest) => ({ bytes: [...m.values()].reduce((a, v) => a + v.size, 0), files: m.size });

export class Aborted extends Error {}

/** Copy `src` to `dst` (which must not exist), keeping modes, times and symlinks; `onBytes` hears every chunk. */
export async function copyTree(src: string, dst: string, onBytes: (n: number) => void, aborted: () => boolean) {
  await fsp.mkdir(dst, { recursive: true });
  for (const e of await fsp.readdir(src, { withFileTypes: true })) {
    if (aborted()) throw new Aborted("aborted");
    const s = join(src, e.name), d = join(dst, e.name);
    if (e.isSymbolicLink()) { await fsp.symlink(await fsp.readlink(s), d); continue; }
    if (e.isDirectory()) { await copyTree(s, d, onBytes, aborted); continue; }
    if (!e.isFile()) continue;
    const st = await fsp.stat(s);
    const count = new Transform({ transform(chunk: Buffer, _enc, cb) { if (aborted()) return cb(new Aborted("aborted")); onBytes(chunk.length); cb(null, chunk); } });
    await pipeline(createReadStream(s, { highWaterMark: 8 * 1024 * 1024 }), count, createWriteStream(d, { mode: st.mode }));
    await fsp.utimes(d, st.atime, st.mtime);
  }
  const st = await fsp.stat(src);
  await fsp.utimes(dst, st.atime, st.mtime);
}

// ── moves: one at a time, in before out ─────────────────────────────────────────────────────────────────────────────

export interface Move {
  path: string; dir: "in" | "out"; total: number; done: number; startedAt: number | null; queuedAt: number;
  /** Only a copy to the drive can be stopped (the folder is still in place); a delete or a copy in cannot. */
  abort: boolean; phase: "queued" | "copying" | "checking" | "removing";
  /** When it last moved forward (started, a phase, a chunk): the stall watch's clock. */
  lastProgress: number;
  /** Why it was given up for stuck, in words: set by the stall watch, and every request for it hears this at once. */
  stalled?: string;
  promise: Promise<void>; resolve: () => void; reject: (e: Error) => void;
}
const moves = new Map<string, Move>();
const queue: Move[] = [];
let running: Move | null = null;
/** Bytes a second, measured on the last moves (the drive's USB link: ~445 MB/s written on 2026-12-23). */
const speed = { in: 400 * 1024 ** 2, out: 400 * 1024 ** 2 };

/** Is a model of this folder busy or loaded (it would read the folder): set by the runtime manager. */
let busyCheck: (m: Model) => Promise<boolean> = async () => false;
export const setBusyCheck = (fn: (m: Model) => Promise<boolean>) => { busyCheck = fn; };
async function anyBusy(f: Folder) {
  for (const id of f.models) {
    const m = getModel(id);
    if (!m) continue;
    const u = usage(id);
    if (u.yours + u.others > 0 || (await busyCheck(m))) return true;
  }
  return false;
}

export const moveOf = (path: string) => moves.get(path);
export const moving = () => [...moves.values()].map(({ path, dir, total, done, startedAt, queuedAt, phase }) => ({ path, dir, total, done, startedAt, queuedAt, phase, eta_s: etaOf(moves.get(path)!) }));

function etaOf(mv: Move): number {
  const ahead = queue.filter((q) => q !== mv && queue.indexOf(q) < queue.indexOf(mv));
  const rest = (x: Move) => Math.max(0, x.total - x.done) / speed[x.dir];
  const before = (running && running !== mv ? rest(running) : 0) + ahead.reduce((a, q) => a + rest(q), 0);
  return Math.ceil(before + rest(mv));
}

/** A folder going out that is wanted again: taken off the queue, or its copy to the drive stopped (it stays). */
function stopOut(path: string) {
  const mv = moves.get(path);
  if (mv?.dir !== "out") return;
  if (mv.phase === "queued") { queue.splice(queue.indexOf(mv), 1); moves.delete(path); mv.reject(new Aborted("wanted again")); }
  else if (mv.phase !== "removing") mv.abort = true;
}

function enqueue(path: string, dir: "in" | "out", total: number): Move {
  const have = moves.get(path);
  if (have && have.dir === dir) return have;
  // Wanted again while going out: a delete already under way is finished first, then the folder comes back in
  if (have && have.dir === "out" && dir === "in" && have.phase !== "removing") { stopOut(path); if (moves.get(path)) return have; }
  let resolve!: () => void, reject!: (e: Error) => void;
  const promise = new Promise<void>((a, b) => { resolve = a; reject = b; });
  promise.catch(() => undefined);
  const mv: Move = { path, dir, total, done: 0, startedAt: null, queuedAt: now(), abort: false, phase: "queued", lastProgress: now(), promise, resolve, reject };
  moves.set(path, mv);
  if (dir === "in") {
    // In goes before every out; a copy out under way stops so the drive is free for it
    const firstOut = queue.findIndex((q) => q.dir === "out");
    queue.splice(firstOut < 0 ? queue.length : firstOut, 0, mv);
    if (running?.dir === "out" && (running.phase === "copying" || running.phase === "queued")) running.abort = true;
  } else queue.push(mv);
  void pump();
  return mv;
}

async function pump() {
  if (running) return;
  const mv = queue.shift();
  if (!mv) return;
  running = mv;
  mv.startedAt = mv.lastProgress = now();
  try {
    if (mv.dir === "in") await doIn(mv); else await doOut(mv);
    mv.resolve();
  } catch (e) {
    const err = e as Error;
    if (mv.stalled) { /* the stall watch said why, and has told the waiters */ }
    else if (!(err instanceof Aborted)) {
      const f = folder(mv.path);
      if (f) { f.error = `${mv.dir === "in" ? "coming in" : "going out"}: ${err.message}`.slice(0, 500); save(f); }
      event("warn", "storage", `${basename(mv.path)} ${mv.dir === "in" ? "could not come in from" : "could not go out to"} the drive: ${err.message}`);
    }
    mv.reject(err);
  } finally {
    if (moves.get(mv.path) === mv) moves.delete(mv.path);
    running = null;
    void pump();
  }
}

function measured(mv: Move) {
  const s = (now() - (mv.startedAt ?? now())) / 1000;
  if (s > 5 && mv.done > 1024 ** 3) speed[mv.dir] = Math.round(speed[mv.dir] * 0.5 + (mv.done / s) * 0.5);
}

async function doOut(mv: Move) {
  const f = folder(mv.path);
  if (!f || f.state !== "internal") return;
  if (!driveOnline()) throw new Error("the drive is not connected");
  if (await anyBusy(f)) throw new Aborted("in use");
  const src = f.path, cold = coldPath(f);
  mv.phase = "checking";
  const here = await manifest(src);
  const t = totals(here);
  mv.total = t.bytes;
  let copied = existsSync(cold) && sameManifest(here, await manifest(cold));
  if (!copied) {
    const room = freeGb(coldRoot()), keep = settings().coldDriveReserveGb;
    if (room < t.bytes / GB + keep) throw new Error(`the drive has ${room.toFixed(0)} GB free; ${(t.bytes / GB).toFixed(0)} GB with ${keep} GB kept free does not fit`);
    mv.phase = "copying";
    mv.lastProgress = now();
    const part = `${cold}.partial`;
    await fsp.rm(part, { recursive: true, force: true });
    await copyTree(src, part, (n) => { mv.done += n; mv.lastProgress = now(); }, () => mv.abort);
    const diff = manifestDiff(here, await manifest(part));
    if (diff) { await fsp.rm(part, { recursive: true, force: true }); throw new Error(`the copy on the drive does not match (${diff})`); }
    await fsp.rm(cold, { recursive: true, force: true });
    await fsp.rename(part, cold);
    measured(mv);
    copied = true;
  }
  // Last look before the internal copy goes: wanted again, or in use, and it stays
  if (mv.abort || (await anyBusy(f))) throw new Aborted("wanted again");
  mv.phase = "removing";
  Object.assign(f, { state: "external", cold_copy: true, bytes: t.bytes, files: t.files, moved_at: now(), error: null });
  save(f);
  await fsp.rm(src, { recursive: true, force: true });
  event("info", "storage", `${basename(src)} (${(t.bytes / GB).toFixed(1)} GB) went to the external drive`);
}

async function doIn(mv: Move) {
  const f = folder(mv.path);
  if (!f || f.state === "internal") return;
  if (!driveOnline()) throw new Error("the drive is not connected");
  const cold = coldPath(f);
  if (!existsSync(cold)) throw new Error(`${cold} is not on the drive`);
  mv.phase = "checking";
  const there = await manifest(cold);
  const t = totals(there);
  mv.total = t.bytes;
  await makeRoom(t.bytes, f.path);
  mv.phase = "copying";
  mv.lastProgress = now();
  const part = `${f.path}.partial-in`;
  await fsp.rm(part, { recursive: true, force: true });
  // A move in can be stopped only by the stall watch (stallCheck): nothing else wants a half copy in
  await copyTree(cold, part, (n) => { mv.done += n; mv.lastProgress = now(); }, () => mv.abort);
  const diff = manifestDiff(there, await manifest(part));
  if (diff) { await fsp.rm(part, { recursive: true, force: true }); throw new Error(`the copy on the internal disk does not match the drive's (${diff})`); }
  if (existsSync(f.path)) await fsp.rm(f.path, { recursive: true, force: true }); // a leftover of an interrupted delete
  await fsp.rename(part, f.path);
  measured(mv);
  Object.assign(f, { state: "internal", cold_copy: true, bytes: t.bytes, files: t.files, moved_at: now(), last_used: now(), error: null });
  save(f);
  event("info", "storage", `${basename(f.path)} (${(t.bytes / GB).toFixed(1)} GB) came in from the external drive in ${Math.round((now() - (mv.startedAt ?? now())) / 1000)} s`);
}

/**
 * Room on the internal disk for `bytes` more, above the disk reserve: folders that have a checked copy on the drive
 * go first (only a delete), least recently used first, none in use, none kept internal.
 */
async function makeRoom(bytes: number, forPath: string) {
  const need = bytes / GB + settings().diskReserveGb;
  if (freeGb() >= need) return;
  const last = lastUse();
  for (const f of folders().filter((x) => x.state === "internal" && x.cold_copy && x.path !== forPath).sort((a, b) => usedAt(a, last) - usedAt(b, last))) {
    if (freeGb() >= need) return;
    if (keptInternal(f) || now() - usedAt(f, last) < 3600_000 || (await anyBusy(f))) continue;
    const cold = coldPath(f);
    if (!existsSync(cold) || !sameManifest(await manifest(f.path), await manifest(cold))) continue;
    Object.assign(f, { state: "external", moved_at: now() });
    save(f);
    await fsp.rm(f.path, { recursive: true, force: true });
    event("info", "storage", `${basename(f.path)} left the internal disk (its copy is on the drive) to make room for ${basename(forPath)}`);
  }
  if (freeGb() < need) throw new Error(`the internal disk has ${freeGb().toFixed(0)} GB free; ${need.toFixed(0)} GB is needed (with the ${settings().diskReserveGb} GB reserve)`);
}

/**
 * The stall watch (2026-12-27): a move that has not moved forward for STALL_MS (a drive that stopped answering, a copy
 * that hangs) is given up in words, so a request never waits "moving in, 0 %" for ever. Its waiters are told why at once,
 * the folder keeps the reason as its error (the status shows it), a copy in stops at its next chunk, and the moves queued
 * behind it are told what they wait behind. A file call that never returns cannot be cancelled from Node; the next move
 * starts when it does, and until then every request for these folders hears the reason rather than waiting.
 */
export const STALL_MS = Number(process.env.MUX_COLD_STALL_MS) || 180_000;
export function stallCheck(at = now()) {
  const mv = running;
  if (!mv || mv.stalled || at - mv.lastProgress < STALL_MS) return;
  const mins = Math.round((at - mv.lastProgress) / 60_000);
  const what = mv.dir === "in" ? "coming in from" : "going out to";
  mv.stalled = `${basename(mv.path)} stopped ${what} the external drive: no progress for ${mins || 1} min while ${mv.phase} `
    + `(${(mv.done / GB).toFixed(1)} of ${(mv.total / GB).toFixed(1)} GB); the drive may have stopped answering (check it is connected and mounted)`;
  mv.abort = true;
  const f = folder(mv.path);
  if (f) { f.error = mv.stalled.slice(0, 500); save(f); }
  event("warn", "storage", mv.stalled);
  mv.reject(new Error(mv.stalled));
  for (const q of queue) if (q.dir === "in") { q.stalled = `${basename(q.path)} waits behind ${basename(mv.path)}, which is stuck: ${mv.stalled}`; q.reject(new Error(q.stalled)); }
}

// ── what a request does ───────────────────────────────────────────────────────────────────────────────────────────

export class StorageWait extends Error {
  constructor(message: string, public type: "model_moving_in" | "storage_offline" | "storage_error", public retryAfterS?: number) { super(message); }
}

/**
 * A model about to be used: its folders on the internal disk, or on their way. A short move (settings.coldWaitInlineS)
 * is waited for; a longer one answers at once with when to ask again (StorageWait), and keeps going.
 */
export async function ensureInternal(m: Model): Promise<void> {
  if (config.role === "gateway") return;
  const fs = foldersOf(m);
  if (!fs.length) return;
  const t = now();
  for (const f of fs) if (f.state === "internal" && (!f.last_used || t - f.last_used > 60_000)) { f.last_used = t; save(f); }
  const out = fs.filter((f) => f.state === "external" || moves.get(f.path)?.dir === "in" || moves.get(f.path)?.phase === "removing");
  // Going out but still in place: stop that, it stays
  for (const f of fs) stopOut(f.path);
  if (!out.length) return;
  if (!driveOnline()) {
    noteWait({ reason: "storage_offline", model: m.id, status_url: statusUrl(m.id) });
    throw new StorageWait(`${m.id} is on the external drive (${coldRoot()}), which is not connected to the Mac`, "storage_offline");
  }
  const mvs = out.map((f) => enqueue(f.path, "in", f.bytes));
  const stuck = mvs.find((x) => x.stalled);
  if (stuck) {
    // Given up: a later request starts afresh once the stuck move has let go of the queue
    if (moves.get(stuck.path) === stuck && queue.includes(stuck)) { queue.splice(queue.indexOf(stuck), 1); moves.delete(stuck.path); }
    throw new StorageWait(`${m.id} could not come in from the external drive: ${stuck.stalled}`, "storage_error");
  }
  const eta = Math.max(...mvs.map(etaOf));
  if (eta <= settings().coldWaitInlineS) {
    try { await Promise.all(mvs.map((x) => x.promise)); return; }
    catch (e) { throw new StorageWait(`${m.id} could not come in from the external drive: ${(e as Error).message}`, "storage_error"); }
  }
  const p = progressOf(fs);
  noteWait({ reason: "moving_in", model: m.id, status_url: statusUrl(m.id), retry_after_s: Math.min(eta, 600), progress: p.progress });
  throw new StorageWait(`${m.id} is coming in from the external drive (${(p.total / GB).toFixed(1)} GB, ~${eta} s left); ask again then, or follow ${statusUrl(m.id)}`, "model_moving_in", Math.min(eta, 600));
}

function progressOf(fs: Folder[]) {
  let total = 0, done = 0;
  for (const f of fs) {
    const mv = moves.get(f.path);
    if (mv?.dir === "in") { total += mv.total || f.bytes; done += mv.done; }
    else if (f.state === "external") total += f.bytes;
  }
  return { total, done, progress: total ? Math.min(1, done / total) : null };
}

/** Where a model's weights are now, for its status. */
export function storageState(m: Model) {
  const fs = config.role === "gateway" ? [] : foldersOf(m);
  if (!fs.length) return { state: "internal" as const, bytes: 0, folders: 0 };
  const bytes = fs.reduce((a, f) => a + f.bytes, 0);
  const ins = fs.filter((f) => moves.get(f.path)?.dir === "in");
  const outs = fs.filter((f) => moves.get(f.path)?.dir === "out");
  const ext = fs.filter((f) => f.state === "external");
  const error = fs.map((f) => f.error).find(Boolean) ?? null;
  const stuck = ins.map((f) => moves.get(f.path)!.stalled).find(Boolean);
  if (stuck) return { state: "stuck" as const, bytes, folders: fs.length, error: stuck };
  if (ins.length) {
    const p = progressOf(fs);
    const eta = Math.max(...ins.map((f) => etaOf(moves.get(f.path)!)));
    return { state: "moving_in" as const, bytes, folders: fs.length, progress: p.progress, done_bytes: p.done, eta_s: eta };
  }
  if (ext.length) {
    const online = driveOnline();
    const rest = ext.reduce((a, f) => a + f.bytes, 0);
    return { state: online ? "external" as const : "unavailable" as const, bytes, folders: fs.length, eta_s: online ? Math.ceil(rest / speed.in) : null, ...(error ? { error } : {}) };
  }
  if (outs.length) return { state: "moving_out" as const, bytes, folders: fs.length, note: "still usable: a request stops the move" };
  return { state: "internal" as const, bytes, folders: fs.length };
}

// ── what goes out, and when ─────────────────────────────────────────────────────────────────────────────────────────

/** Last request per model (the request log, 60 days back), newest wins against the folder's own last use. */
function lastUse(): Map<string, number> {
  const rows = db.prepare("SELECT model_id AS id, MAX(ts) AS ts FROM requests WHERE ts > ? AND model_id IS NOT NULL GROUP BY model_id").all(now() - 60 * 86400_000) as { id: string; ts: number }[];
  return new Map(rows.map((r) => [r.id, r.ts]));
}
function usedAt(f: Folder, last: Map<string, number>) {
  // A model just added counts as just used: no request yet is not "idle for ever"
  return Math.max(f.last_used ?? 0, f.moved_at && f.state === "internal" ? f.moved_at : 0, ...f.models.map((id) => Math.max(last.get(id) ?? 0, getModel(id)?.created_at ?? 0)));
}
function keptInternal(f: Folder) {
  const keep = new Set(settings().coldKeepInternal);
  return f.models.some((id) => keep.has(id) || getModel(id)?.pinned);
}

/** What the policy would send out now, and why (also the admin's view). */
export function plan() {
  const s = settings();
  const last = lastUse();
  const free = freeGb();
  const pressure = free < s.coldMinFreeGb;
  const idleMs = s.coldAfterH * 3600_000;
  const out: { path: string; why: string; idleDays: number; gb: number }[] = [];
  for (const f of folders().filter((x) => x.state === "internal" && !moves.has(x.path)).sort((a, b) => usedAt(a, last) - usedAt(b, last))) {
    if (!existsSync(f.path) || keptInternal(f)) continue;
    const idle = now() - usedAt(f, last);
    const gb = f.bytes / GB;
    if (idle >= idleMs) out.push({ path: f.path, why: `not used for ${idle >= 86400_000 ? `${(idle / 86400_000).toFixed(1)} days` : `${(idle / 3600_000).toFixed(1)} h`}`, idleDays: idle / 86400_000, gb });
    else if (pressure && idle >= s.coldPressureIdleH * 3600_000) out.push({ path: f.path, why: `the internal disk has ${free.toFixed(0)} GB free, under ${s.coldMinFreeGb} GB; not used for ${(idle / 3600_000).toFixed(0)} h`, idleDays: idle / 86400_000, gb });
  }
  return { free_gb: Math.round(free), pressure, drive: driveOnline(), out };
}

/** One look: known folders brought up to date (size, still there), and the next folder that should go out queued. */
export async function tick() {
  if (config.role === "gateway" || !settings().coldStorageAuto) return;
  for (const m of listModels()) foldersOf(m);
  for (const f of folders()) {
    if (f.state === "internal" && !existsSync(f.path) && !moves.has(f.path)) {
      // Gone from the internal disk without mux: on the drive, it is external; else it is simply missing
      if (existsSync(coldPath(f))) { f.state = "external"; f.cold_copy = true; save(f); }
    } else if (f.state === "external" && existsSync(f.path) && !moves.has(f.path)) { f.state = "internal"; save(f); }
    if (f.state === "internal" && !f.bytes && existsSync(f.path)) { const t = totals(await manifest(f.path)); f.bytes = t.bytes; f.files = t.files; save(f); }
  }
  if (!driveOnline() || running || queue.length) return;
  for (const c of plan().out) {
    const f = folder(c.path)!;
    if (await anyBusy(f)) continue;
    enqueue(f.path, "out", f.bytes);
    event("info", "storage", `${basename(f.path)} (${c.gb.toFixed(1)} GB) going to the external drive: ${c.why}`);
    return;
  }
}

/**
 * Room on the internal disk now (a coding session before a big install, through the operations MCP): idle folders go
 * out, least recently used first, until `targetGb` would be free above the disk reserve. The same rules as the policy's:
 * none kept internal, none in use, none used in the last `minIdleH` hours (at least 1). Counts what is already going out.
 * With `dryRun` it only says what it would send.
 */
export async function makeRoomFor(targetGb: number, opts: { minIdleH?: number; dryRun?: boolean } = {}) {
  if (config.role === "gateway") throw new Error("cold storage is the Mac's");
  if (!driveOnline()) throw new Error("the external drive is not connected");
  for (const m of listModels()) foldersOf(m);
  // Sizes come from the 5-minute look: one not measured yet is measured now
  for (const f of folders()) if (f.state === "internal" && !f.bytes && existsSync(f.path)) { const t = totals(await manifest(f.path)); f.bytes = t.bytes; f.files = t.files; save(f); }
  const reserve = settings().diskReserveGb;
  const need = targetGb + reserve;
  const free = freeGb();
  let coming = [...moves.values()].filter((m) => m.dir === "out").reduce((a, m) => a + (folder(m.path)?.bytes ?? m.total), 0) / GB;
  const minIdle = Math.max(1, opts.minIdleH ?? 1) * 3600_000;
  const last = lastUse();
  const queued: { folder: string; models: string[]; gb: number; idle_h: number }[] = [];
  for (const f of folders().filter((x) => x.state === "internal" && !moves.has(x.path) && x.bytes > 0).sort((a, b) => usedAt(a, last) - usedAt(b, last))) {
    if (free + coming >= need) break;
    const idle = now() - usedAt(f, last);
    if (!existsSync(f.path) || keptInternal(f) || idle < minIdle || (await anyBusy(f))) continue;
    if (!opts.dryRun) { enqueue(f.path, "out", f.bytes); event("info", "storage", `${basename(f.path)} (${(f.bytes / GB).toFixed(1)} GB) going to the external drive to make ${targetGb} GB free`); }
    coming += f.bytes / GB;
    queued.push({ folder: basename(f.path), models: f.models, gb: Math.round(f.bytes / GB * 10) / 10, idle_h: Math.round(idle / 3600_000) });
  }
  const after = free + coming;
  return { free_gb: Math.round(free), target_gb: targetGb, reserve_gb: reserve, free_after_gb: Math.round(after), enough: after >= need, dry_run: !!opts.dryRun, queued,
    ...(after < need ? { short_gb: Math.ceil(need - after), note: "not enough idle folders: the rest is kept internal, in use, or used within the idle limit" } : {}) };
}

/** The admin's hand: send a model's folders out now, or bring them in now. */
export function moveModel(id: string, dir: "in" | "out"): Move[] {
  const m = getModel(id);
  // Weights that are not a served model (a LoRA trainer's Base, docs/lora-training.md) are known by their folders alone
  const named = folders().filter((f) => f.models.includes(id));
  if (!m && !named.length) throw new Error(`no model ${id}`);
  const fs = m ? foldersOf(m) : named;
  if (!fs.length) throw new Error(`mux does not know ${id}'s folders: PUT /api/admin/storage/folders {model, paths}`);
  return fs.filter((f) => (dir === "out" ? f.state === "internal" : f.state === "external")).map((f) => enqueue(f.path, dir, f.bytes));
}

export function startStorage() {
  if (config.role === "gateway") return;
  setTimeout(() => void tick().catch((e) => event("warn", "storage", (e as Error).message)), 60_000).unref();
  setInterval(() => void tick().catch((e) => event("warn", "storage", (e as Error).message)), 5 * 60_000).unref();
  setInterval(() => stallCheck(), 15_000).unref();
}

export const resetStorageForTests = () => { queue.length = 0; moves.clear(); running = null; db.exec("DELETE FROM cold_folders"); };
