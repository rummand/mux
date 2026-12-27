import { execFile, spawn, type ChildProcess } from "node:child_process";
import { createWriteStream, existsSync, mkdirSync, readFileSync, statSync, truncateSync, unlinkSync, writeFileSync } from "node:fs";
import { EventEmitter } from "node:events";
import { createServer } from "node:net";
import { basename, join, resolve } from "node:path";
import { config } from "../config.js";
import { event, settings } from "../db.js";
import { getModel, listModels, type Model } from "../models.js";
import { getProvider } from "../providers.js";
import { rssGb, systemStats, type SystemStats } from "./system.js";
import { evictable, evictionOrder, Governor, type Backend, type Policy } from "./governor.js";
import { admit, presence, Resting, setLoadReader } from "../presence.js";
import type { Priority } from "../priority.js";
import { QueueTimeout, SlotGate } from "./slots.js";
import { currentTenant, enterModel, leaveModel, noteWait, statusUrl, usage } from "../activity.js";
import { ensureInternal, setBusyCheck, StorageWait } from "../storage.js";
import { VideoYield, yieldedFor, type YieldJob } from "./videoYield.js";

const GB = 1024 ** 3;
const RUN_DIR = join(config.home, "run");
mkdirSync(RUN_DIR, { recursive: true });
const LAYA_WORKER = new URL("../../laya/worker.mjs", import.meta.url).pathname;

export type State = "loading" | "ready" | "unloading" | "failed";
interface Instance {
  id: string; backend: Model["backend"]; port: number; pid: number; proc: ChildProcess;
  state: State; startedAt: number; readyAt: number | null; lastUsed: number; inflight: number;
  estimateGb: number; ready: Promise<void>; error: string | null; requests: number;
}

/** Where to send a request for a model, once it is ready. */
export interface Upstream { baseUrl: string; model: string; headers: Record<string, string>; coldStartMs: number }

export class ModelUnavailable extends Error {
  /** retryAfterS: when to ask again (a Retry-After header), when mux knows (the memory governor's refusals). */
  constructor(message: string, public status = 503, public type = "model_unavailable", public retryAfterS?: number) { super(message); }
}

const instances = new Map<string, Instance>();
const lastFailure = new Map<string, { at: number; error: string }>();
/** What the healer listens to: "crash" (a ready model's server died) and "loadFailed". */
export const runtimeBus = new EventEmitter();

/** What a model will take in memory: its weights, plus a KV cache estimate for its context. */
export function estimateGb(m: Model): number {
  if (m.backend === "external" || m.backend === "jev") return 0;
  // A measured figure beats the formula (caps.memGb: set after watching the model run)
  if (typeof m.caps?.memGb === "number" && m.caps.memGb > 0) return m.caps.memGb;
  if (m.backend === "laya") return 2;
  const weights = m.size_bytes / GB;
  // llama-server's prompt cache lives in RAM beside the weights: 4 GiB unless the model's flags say otherwise.
  const at = m.extra_args.findIndex((a) => a === "--cache-ram" || a === "-cram");
  const cacheGb = m.kind !== "chat" ? 0 : at >= 0 ? Math.max(0, Number(m.extra_args[at + 1]) || 0) / 1024 : m.backend === "llamacpp" ? 4 : 0;
  // The cache is a ceiling it fills over time, not a reservation: half of it is counted.
  if (m.kind === "chat") return Math.round((weights * 1.04 + (m.ctx / 1024) * 0.06 + cacheGb * 0.5 + 0.5) * 10) / 10;
  const kv = m.kind === "embedding" || m.kind === "rerank" ? 0.2 : m.kind === "systemone" ? 0.5 : (m.ctx / 1024) * 0.06;
  return Math.round((weights * 1.04 + kv + 0.5) * 10) / 10;
}

const isLocal = (m: Model) => m.backend === "llamacpp" || m.backend === "mlx" || m.backend === "laya";

/**
 * A heavy service on this machine that mux does not start itself but that the presence rules cover like a model it
 * runs: an image server (server/images/image_server.py, launchd com.mux.images), the video server
 * (server/video/video_server.py, com.mux.video), the camera video server (server/video/camera_server.py,
 * com.mux.video-camera), the measure server (server/measure/measure_server.py, com.mux.measure: depth and reconstruct),
 * the backdrop server (server/backdrop/backdrop_server.py, com.mux.backdrop) or the scene render server
 * (server/scene/scene_server.py, com.mux.scene-render: Blender, one process per render) on a loopback address. It loads its
 * model on the first request and lets it go when idle, and says which in GET /v1/models (`loaded`).
 */
const SERVICE_KINDS = new Set(["image", "video", "video-camera", "video-subject", "depth", "reconstruct", "backdrop", "scene-render", "realtime", "face", "lab", "faces", "faceswap"]);
export const isLocalService = (m: Model) => m.backend === "external" && SERVICE_KINDS.has(m.kind) && config.role !== "gateway"
  && /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:|\/|$)/i.test(m.base_url ?? "");
const serviceInflight = new Map<string, number>();

/**
 * Whether a local service has its model in memory now (a service that cannot say counts as loaded: it is resident),
 * and, when it says so, how much more memory it needs free to take a job now (`need_gb`: the camera server's take
 * grows well past what it holds idle). A service with several models (the measure server: depth and reconstruct) is
 * asked about this model's own entry.
 */
async function serviceState(m: Model): Promise<{ loaded: boolean; needGb?: number; busy?: boolean; queued?: number }> {
  try {
    const r = await fetch(`${(m.base_url ?? "").replace(/\/$/, "")}/models`, { signal: AbortSignal.timeout(1500) });
    const d = (await r.json()) as { data?: { id?: string; loaded?: boolean; need_gb?: number; busy?: boolean; queued?: number }[] };
    const own = (d.data ?? []).filter((x) => x.id === (m.upstream_model || m.id));
    const entries = own.length ? own : d.data ?? [];
    const flags = entries.map((x) => x.loaded).filter((x) => typeof x === "boolean");
    const needs = entries.map((x) => x.need_gb).filter((x): x is number => typeof x === "number" && Number.isFinite(x));
    // busy and queued are the whole server's (one GPU job at a time), not this model's alone
    const all = d.data ?? [];
    const busy = all.some((x) => x.busy === true);
    const queued = Math.max(0, ...all.map((x) => (typeof x.queued === "number" ? x.queued : 0)));
    return { loaded: flags.length ? flags.some(Boolean) : true, ...(needs.length ? { needGb: Math.max(...needs) } : {}), busy, queued };
  } catch { return { loaded: false }; }
}

async function serviceLoaded(m: Model): Promise<boolean> {
  return (await serviceState(m)).loaded;
}

async function freePort(): Promise<number> {
  const used = new Set([...instances.values()].map((i) => i.port));
  for (let p = config.portRange[0]; p <= config.portRange[1]; p++) {
    if (used.has(p)) continue;
    const ok = await new Promise<boolean>((res) => {
      const s = createServer().once("error", () => res(false)).once("listening", () => s.close(() => res(true)));
      s.listen(p, "127.0.0.1");
    });
    if (ok) return p;
  }
  throw new ModelUnavailable("no free port in mux's model port range");
}

/** The model's own llama-server (server_bin), only a file named llama-server under ~/.mux/llama.cpp/. */
export function llamaServerFor(m: Model): string {
  const own = m.server_bin;
  if (!own) return config.llamaServer;
  const p = resolve(own);
  if (basename(p) !== "llama-server" || !p.startsWith(join(config.home, "llama.cpp") + "/")) throw new ModelUnavailable(`${m.id}'s llama-server must be under ${join(config.home, "llama.cpp")}/ (${own})`, 500, "backend_missing");
  if (!existsSync(p)) throw new ModelUnavailable(`${m.id}'s llama-server is not on disk (${p})`, 500, "backend_missing");
  return p;
}

function command(m: Model, port: number): { cmd: string; args: string[]; env?: Record<string, string> } {
  if (m.backend === "llamacpp") {
    if (!m.path || !existsSync(m.path)) throw new ModelUnavailable(`the weights for ${m.id} are not on disk (${m.path ?? "no path"})`, 500, "model_missing");
    const args = ["-m", m.path, "--alias", m.id, "--host", "127.0.0.1", "--port", String(port), "-ngl", "99", "--metrics", "--no-webui", "-c", String(m.ctx)];
    if (m.kind === "embedding") args.push("--embedding", "-ub", String(m.ctx), "-b", String(m.ctx), "--parallel", String(m.parallel));
    else if (m.kind === "rerank") args.push("--rerank", "-ub", String(m.ctx), "-b", String(m.ctx), "--parallel", String(m.parallel));
    else if (m.kind === "systemone") {
      // A decision model answers /v1/systemone in one forward pass, so the whole prompt must fit one micro-batch.
      args.push("-ub", String(m.ctx), "-b", String(m.ctx), "--parallel", String(m.parallel), "--cache-ram", "0");
      if (m.mmproj && existsSync(m.mmproj)) args.push("--mmproj", m.mmproj);
    } else {
      args.push("--jinja", "--parallel", String(m.parallel), "--reasoning", m.reasoning);
      if (!m.extra_args.some((a) => a === "--cache-ram" || a === "-cram")) args.push("--cache-ram", "4096");
      if (m.mmproj && existsSync(m.mmproj)) args.push("--mmproj", m.mmproj);
    }
    return { cmd: llamaServerFor(m), args: [...args, ...m.extra_args] };
  }
  if (m.backend === "mlx") {
    if (!existsSync(config.mlxPython)) throw new ModelUnavailable("MLX is not installed (no python with mlx-lm at " + config.mlxPython + ")", 500, "backend_missing");
    return { cmd: config.mlxPython, args: ["-m", "mlx_lm", "server", "--model", m.path ?? m.id, "--host", "127.0.0.1", "--port", String(port), ...m.extra_args] };
  }
  if (m.backend === "laya") {
    return {
      cmd: process.execPath, args: [LAYA_WORKER],
      env: { PORT: String(port), HOST: "127.0.0.1", LAYA_MODEL: m.id, LAYA_CACHE: join(config.modelsDir, "laya"), ...(m.path ? { LAYA_MODEL_DIR: m.path } : {}), ...(m.upstream_model ? { LAYA_REVISION: m.upstream_model } : {}) },
    };
  }
  throw new ModelUnavailable(`backend ${m.backend} is not run by mux`);
}

const healthPath = (m: Model) => (m.backend === "mlx" ? "/v1/models" : "/health");

function logTail(id: string, lines = 15): string {
  try { return readFileSync(join(config.logsDir, "models", `${id}.log`), "utf8").trim().split("\n").slice(-lines).join("\n"); } catch { return ""; }
}

async function waitHealthy(inst: Instance, m: Model, timeoutMs: number) {
  const until = Date.now() + timeoutMs;
  while (Date.now() < until) {
    if (inst.proc.exitCode !== null || inst.proc.signalCode) {
      const tail = logTail(m.id, 8);
      throw new Error(`the server exited while loading (code ${inst.proc.exitCode ?? inst.proc.signalCode})${tail ? ":\n" + tail : ""}`);
    }
    try {
      const r = await fetch(`http://127.0.0.1:${inst.port}${healthPath(m)}`, { signal: AbortSignal.timeout(2000) });
      if (r.ok) return;
    } catch { /* not listening yet */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`not healthy after ${Math.round(timeoutMs / 1000)} s`);
}

/**
 * Room for a local service that needs a lot of memory (the backdrop server: FLUX, ~30 GB when it loads; the camera
 * server: ~28 GB while it makes a take; the image server's Qwen-Image: 30 GB): what the service says it still needs
 * (`need_gb` in its /models), else its model's `size_bytes` when it has nothing loaded (a model without `size_bytes` is
 * not checked). The memory governor (governor.ts) makes the room: idle models go, cold before warm, least recently used
 * first; pinned, busy, just-loaded and thrashing ones stay. The llama-servers mux runs may always go; the other model
 * servers only in governorMode "swap" (the service asked for included, when it holds another of its models). If that is
 * not enough the request is refused now, in words and with a Retry-After, rather than failing minutes later in the
 * service (or swapping). mux's budget is not counted: the service is outside it, only the Mac's free memory is.
 */
async function roomForService(m: Model): Promise<void> {
  if (!(m.size_bytes > 0)) return;   // a service registered without a size is not asked
  const st = await serviceState(m);
  const need = st.needGb ?? (st.loaded ? 0 : m.size_bytes / GB);
  if (!(need > 0)) return;
  await refreshServices(true);
  const own = serviceId(portOf(m));
  const except = new Set<string>(st.loaded ? [own] : []);   // its own model is what is asked for: never unload it for itself
  if (settings().governorMode !== "swap") for (const b of currentBackends()) if (b.kind === "service") except.add(b.id);
  // A big video job: the chat models in videoYieldModels are switched off and unloaded first (videoYield.ts), and the
  // freed memory waited for, so the room below and the video server's own check (vm_stat) both see it
  const hold = VIDEO_KINDS.has(m.kind) ? await videoYield.yieldFor(m, need, await governorFree(), governorPolicy().marginGb) : null;
  const r = await gov.makeRoom({ id: `${own}/${m.id}`, name: m.id, needGb: need }, except);
  if (!r.ok) {
    if (hold) { videoYield.claim(m.id); videoYield.drop(hold, "refused for memory even after the yield"); }
    throw new ModelUnavailable(`${config.name} is busy: ${r.why}`, 503, "memory_busy", r.retryAfterS);
  }
}
const VIDEO_KINDS = new Set(["video", "video-camera", "video-subject"]);
/**
 * Room for a LoRA training (lora-training.ts): the trainer is a process of its own outside mux's budget, so only the
 * Mac's free memory counts. The governor lets idle models go as for a service (the model servers only in mode "swap").
 */
export async function roomForTraining(needGb: number): Promise<{ ok: boolean; why: string }> {
  const except = new Set<string>();
  if (settings().governorMode !== "swap") for (const b of currentBackends()) if (b.kind === "service") except.add(b.id);
  const r = await gov.makeRoom({ id: "lora-training", name: "lora-training", needGb }, except);
  return r.ok ? { ok: true, why: "" } : { ok: false, why: r.why };
}

/** Make room for `needGb`: unload idle models, least recently used first. Returns whether it fits. */
async function makeRoom(needGb: number, except: string): Promise<{ ok: boolean; why: string }> {
  const s = settings();
  for (;;) {
    const loaded = [...instances.values()].filter((i) => i.id !== except && i.state !== "failed");
    const used = loaded.reduce((a, i) => a + i.estimateGb, 0);
    const sys = await systemStats();
    const overBudget = used + needGb > s.memoryBudgetGb;
    const overCount = loaded.length + 1 > s.maxLoaded;
    // Free memory already counts the loaded models, so only the newcomer is compared with it.
    const overFree = sys.memFreeGb - needGb < s.memoryHeadroomGb;
    if (!overBudget && !overCount && !overFree) return { ok: true, why: "" };
    // The governor's rules pick (governor.ts): never pinned, busy, loading, just loaded or thrashing; cold before warm,
    // then least recently used. The model servers beside mux count only for free memory, and only in mode "swap".
    if (overFree && s.governorMode === "swap") await refreshServices();
    const pool = currentBackends().filter((b) => b.id !== except && (b.kind === "llama" || (overFree && !overBudget && !overCount && s.governorMode === "swap")));
    const victim = evictionOrder(pool, Date.now(), governorPolicy(), gov.loadsLastHour)[0];
    const why = overBudget ? `mux's memory budget (${used.toFixed(1)} + ${needGb.toFixed(1)} of ${s.memoryBudgetGb} GB)`
      : overCount ? `the most models loaded at once (${s.maxLoaded})`
      : `the Mac's free memory (${sys.memFreeGb.toFixed(1)} GB free, ${needGb.toFixed(1)} GB needed, ${s.memoryHeadroomGb} GB kept for everything else)`;
    if (!victim) return { ok: false, why };
    event("info", "runtime", `unloading ${victim.name} to make room: ${why}`);
    const before = sys.memFreeGb, freed = victim.heldGb;
    const went = await governorUnload(victim, `room for ${except}: ${why}`);
    gov.note({ action: went ? "unload" : "keep", id: victim.id, why: `room for ${except}: ${why}${went ? "" : " (it refused: busy)"}`, freeGb: sys.memFreeGb });
    if (!went) return { ok: false, why: `${why}; ${victim.name} turned busy` };
    // macOS reports a big model's memory as free some seconds after its process has gone: wait for most of it to show
    // before judging again, or the check sees the old figure and refuses (2026-11-20: Qwen3-Coder-Next's 50 GB showed
    // as 26.9 GB free right after the unload, and the swap to qwen3.6 failed).
    if (freed >= 5) for (let i = 0; i < 15; i++) {
      if ((await systemStats()).memFreeGb >= before + freed * 0.7) break;
      await new Promise((r) => setTimeout(r, 1000));
    }
  }
}

const pending = new Map<string, Promise<Instance>>();

async function load(m: Model): Promise<Instance> {
  const need = estimateGb(m);
  if (need > settings().memoryBudgetGb) throw new ModelUnavailable(`${m.id} needs ~${need} GB, more than mux's whole memory budget (${settings().memoryBudgetGb} GB)`, 507, "memory_budget");
  const room = await makeRoom(need, m.id);
  if (!room.ok) throw new ModelUnavailable(`cannot load ${m.id} (~${need} GB): it would exceed ${room.why}, and every loaded model is busy, pinned or just loaded`, 503, "memory_budget", 120);
  const port = await freePort();
  const { cmd, args, env } = command(m, port);
  const logPath = join(config.logsDir, "models", `${m.id}.log`);
  try { if (statSync(logPath).size > 50 * 1024 * 1024) truncateSync(logPath, 0); } catch { /* new */ }
  const log = createWriteStream(logPath, { flags: "a" });
  log.write(`\n===== ${new Date().toISOString()} mux starts ${m.id}: ${cmd} ${args.join(" ")}\n`);
  const proc = spawn(cmd, args, { env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  proc.stdout?.pipe(log);
  proc.stderr?.pipe(log);
  const inst: Instance = {
    id: m.id, backend: m.backend, port, pid: proc.pid ?? 0, proc, state: "loading", startedAt: Date.now(), readyAt: null,
    lastUsed: Date.now(), inflight: 0, estimateGb: need, error: null, requests: 0, ready: Promise.resolve(),
  };
  writeFileSync(join(RUN_DIR, `${m.id}.pid`), String(inst.pid));
  instances.set(m.id, inst);
  event("info", "runtime", `loading ${m.id} on :${port} (~${need} GB)`, { backend: m.backend, port });
  proc.on("exit", (code, signal) => {
    try { unlinkSync(join(RUN_DIR, `${m.id}.pid`)); } catch { /* gone */ }
    if (instances.get(m.id) !== inst) return;
    instances.delete(m.id);
    if (inst.state === "ready") {
      noteUnload(m.id, `crashed (${code ?? signal})`, inst.readyAt);
      lastFailure.set(m.id, { at: Date.now(), error: `exited (${code ?? signal})` });
      event("error", "runtime", `${m.id} exited unexpectedly (${code ?? signal})`, { tail: logTail(m.id) });
      runtimeBus.emit("crash", { id: m.id, code: code ?? signal, tail: logTail(m.id, 30) });
    }
  });
  inst.ready = waitHealthy(inst, m, m.backend === "laya" ? 15 * 60_000 : 10 * 60_000).then(
    () => {
      inst.state = "ready"; inst.readyAt = Date.now();
      lastFailure.delete(m.id);
      gov.noteLoad(m.id, `loaded in ${((inst.readyAt - inst.startedAt) / 1000).toFixed(1)} s`);
      event("info", "runtime", `${m.id} ready in ${((inst.readyAt - inst.startedAt) / 1000).toFixed(1)} s`, { ms: inst.readyAt - inst.startedAt });
      if (m.pinned && m.kind === "chat" && m.backend === "llamacpp") void warmUp(m, inst.port);
    },
    (e: Error) => {
      inst.state = "failed"; inst.error = e.message;
      lastFailure.set(m.id, { at: Date.now(), error: e.message });
      event("error", "runtime", `${m.id} failed to load: ${e.message}`);
      instances.delete(m.id);
      runtimeBus.emit("loadFailed", { id: m.id, error: e.message, tail: logTail(m.id, 30) });
      proc.kill("SIGKILL");
      throw new ModelUnavailable(`${m.id} failed to load: ${e.message.split("\n")[0]}`, 503, "load_failed");
    },
  );
  return inst;
}

/**
 * Where a model that mux does not run itself answers (a cloud API, a node, a service on this machine), without
 * admitting a new request: what a video job's status and content are read from, after `acquire` let the job in.
 */
export function upstreamFor(m: Model): Upstream {
  const p = m.provider_id ? getProvider(m.provider_id) : undefined;
  const key = m.api_key || p?.api_key;
  const headers: Record<string, string> = key ? { authorization: `Bearer ${key}` } : {};
  // A node is asked for exactly this model: the gateway does the falling back, across nodes and clouds.
  if (m.backend === "node") headers["x-mux-no-fallback"] = "1";
  const base = m.backend === "node" ? `${p?.base_url ?? ""}/v1` : m.base_url || p?.base_url || "";
  return { baseUrl: base.replace(/\/$/, ""), model: m.upstream_model || m.id, headers, coldStartMs: 0 };
}

/** What one acquire went through, for turn stats: presence, a cold load, the wait for a slot and why. */
export interface AcquireStats { admitMs: number; loadMs: number; slotWaitMs: number; reasons: string[]; concurrent: number; ahead: number }
export const newAcquireStats = (): AcquireStats => ({ admitMs: 0, loadMs: 0, slotWaitMs: 0, reasons: [], concurrent: 0, ahead: 0 });
export interface AcquireOptions { priority?: Priority; signal?: AbortSignal; stats?: AcquireStats; noSlot?: boolean }

/**
 * Load a model if it is not, and say where to reach it. Pair every call with `release`. Its weights are brought in from
 * the external drive first when they are there (storage.ts), and the request is counted against its tenant while it
 * runs (activity.ts), so another tenant can be told it has to wait.
 */
export async function acquire(m: Model, opts: AcquireOptions = {}): Promise<Upstream> {
  if (m.enabled && (isLocal(m) || isLocalService(m))) {
    try { await ensureInternal(m); }
    catch (e) { if (e instanceof StorageWait) throw new ModelUnavailable(e.message, 503, e.type, e.retryAfterS); throw e; }
  }
  try {
    const up = await acquireModel(m, opts);
    enterModel(m.id);
    return up;
  } catch (e) {
    const u = usage(m.id, currentTenant());
    // Refused for want of memory or a slot while others run on it: they are why this caller waits
    if (u.others > 0 && e instanceof ModelUnavailable && ["memory_busy", "memory_budget", "queue_timeout"].includes(e.type)) {
      noteWait({ reason: "other_tenant", model: m.id, status_url: statusUrl(m.id), others: u.others, ...(e.retryAfterS ? { retry_after_s: e.retryAfterS } : {}) });
    }
    throw e;
  }
}

async function acquireModel(m: Model, opts: AcquireOptions): Promise<Upstream> {
  if (!m.enabled) {
    // Switched off by the video yield, not by the owner: back when the video ends, so ask again (or the next model)
    const v = yieldedFor(m.id);
    if (v) throw new ModelUnavailable(`${m.id} gave way to a video on ${v} while it renders; it loads again when the video ends`, 503, "video_yield", 60);
    throw new ModelUnavailable(`${m.id} is disabled`, 403, "model_disabled");
  }
  if (m.backend === "external" || m.backend === "jev" || m.backend === "node") {
    const p = m.provider_id ? getProvider(m.provider_id) : undefined;
    if (p && !p.enabled) throw new ModelUnavailable(`provider ${p.name} is disabled`, 403, "provider_disabled");
    if (p?.kind === "mux" && p.status !== "online") throw new ModelUnavailable(`node ${p.name} is offline${p.error ? `: ${p.error}` : ""}`, 503, "node_offline");
    // A local image service: this machine's presence decides, as for the models mux runs (presence.ts). Polite: only
    // when its model is already loaded, one request at a time; busy or away: nothing new.
    if (isLocalService(m)) {
      const loaded = presence().state === "polite" ? await serviceLoaded(m) : true;
      try { await admit(m.id, () => loaded, () => serviceInflight.get(m.id) ?? 0); }
      catch (e) { if (e instanceof Resting) throw new ModelUnavailable(e.message, 503, "node_resting"); throw e; }
      await roomForService(m);
      serviceInflight.set(m.id, (serviceInflight.get(m.id) ?? 0) + 1);
      serviceUse.set(portOf(m), Date.now());
    }
    return upstreamFor(m);
  }
  const t0 = Date.now();
  const st = opts.stats;
  // This machine's presence first: a person at it, or its owner, may keep it from new work (presence.ts).
  try { await admit(m.id, () => !!instances.get(m.id) && instances.get(m.id)!.state !== "failed", () => instances.get(m.id)?.inflight ?? 0); }
  catch (e) { if (e instanceof Resting) throw new ModelUnavailable(e.message, 503, "node_resting"); throw e; }
  if (st) { st.admitMs += Date.now() - t0; if (Date.now() - t0 > 50) st.reasons.push("presence: polite, one at a time"); }
  let inst = instances.get(m.id);
  if (!inst) {
    const failed = lastFailure.get(m.id);
    if (failed && Date.now() - failed.at < 30_000) throw new ModelUnavailable(`${m.id} failed to load ${Math.round((Date.now() - failed.at) / 1000)} s ago: ${failed.error.split("\n")[0]}`, 503, "load_failed");
    // One load per model: a second request while it loads (making room included) waits for the same one, rather than
    // making room for it again and failing (2026-11-20: OpenCode's two requests at once, one got a 503)
    let p = pending.get(m.id);
    if (!p) { p = load(m).finally(() => pending.delete(m.id)); pending.set(m.id, p); }
    inst = await p;
  }
  inst.inflight++;
  inst.lastUsed = Date.now();
  try { await inst.ready; } catch (e) { inst.inflight--; throw e; }
  const cold = inst.readyAt && inst.readyAt > t0 ? Date.now() - t0 : 0;
  if (st && cold) { st.loadMs += cold; st.reasons.push("cold: the model was loading"); }
  // A slot, by priority (slots.ts): the wait for it is the queue a person would otherwise sit in inside llama-server.
  if (!opts.noSlot) {
    const prio = opts.priority ?? "normal";
    try {
      const g = await gate.take(m.id, slotsOf(m), settings().priorityReserveSlots, prio, opts.signal);
      granted.set(m.id, [...(granted.get(m.id) ?? []), prio]);
      if (st) { st.slotWaitMs += g.waitMs; st.reasons.push(...g.reasons); st.concurrent = g.concurrent; st.ahead = g.position; }
    } catch (e) {
      inst.inflight = Math.max(0, inst.inflight - 1);
      if (e instanceof QueueTimeout) throw new ModelUnavailable(e.message, 503, "queue_timeout");
      throw e;
    }
  }
  inst.requests++;
  return { baseUrl: `http://127.0.0.1:${inst.port}${m.backend === "laya" ? "" : "/v1"}`, model: m.backend === "mlx" ? (m.path ?? m.id) : m.id, headers: {}, coldStartMs: cold };
}

/** A request done: its slot back to the gate (its own class, else the newest), unless it never took one (`slot` false: warm). */
export function release(id: string, priority?: Priority | null, slot = true) {
  leaveModel(id);
  const list = slot ? granted.get(id) : undefined;
  if (list?.length) {
    const i = priority ? list.lastIndexOf(priority) : -1;
    const p = list.splice(i >= 0 ? i : list.length - 1, 1)[0];
    gate.give(id, p);
  }
  const n = serviceInflight.get(id);
  if (n !== undefined) { if (n <= 1) serviceInflight.delete(id); else serviceInflight.set(id, n - 1); }
  const inst = instances.get(id);
  if (inst) { inst.inflight = Math.max(0, inst.inflight - 1); inst.lastUsed = Date.now(); }
}

export async function unload(id: string, why = "asked") {
  const inst = instances.get(id);
  if (!inst) return false;
  noteUnload(id, why, inst.readyAt);
  inst.state = "unloading";
  instances.delete(id);
  inst.proc.kill("SIGTERM");
  await new Promise<void>((res) => {
    const t = setTimeout(() => { inst.proc.kill("SIGKILL"); res(); }, 15_000);
    inst.proc.once("exit", () => { clearTimeout(t); res(); });
  });
  event("info", "runtime", `unloaded ${id}`);
  return true;
}

/** Requests running against slots, per loaded model: how long a new request would wait. */
export function loadOf(id: string): { inflight: number; slots: number } | null {
  const i = instances.get(id);
  return i && i.state === "ready" ? { inflight: i.inflight, slots: Math.max(1, getModel(id)?.parallel ?? 1) } : null;
}
setLoadReader(() => Object.fromEntries([...instances.keys()].map((id) => [id, loadOf(id)]).filter(([, l]) => l)));

/** Unload every model nobody is using that is not pinned: for the person at a busy machine, or one turned off. */
export async function freeIdle() {
  for (const i of [...instances.values()].filter((x) => x.state === "ready" && x.inflight === 0 && !getModel(x.id)?.pinned)) await unload(i.id, "freed for the person at the machine");
}

export async function warm(id: string) {
  const m = getModel(id);
  if (!m) throw new ModelUnavailable(`no model ${id}`, 404, "not_found");
  if (!isLocal(m)) return;
  await acquire(m, { noSlot: true });
  release(id, null, false);
}

/** A pinned chat model's first real turn should not be its first: one tiny request once it is ready fills its caches. */
async function warmUp(m: Model, port: number) {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/v1/chat/completions`, {
      method: "POST", headers: { "content-type": "application/json" }, signal: AbortSignal.timeout(60_000),
      body: JSON.stringify({ model: m.id, max_tokens: 1, temperature: 0, messages: [{ role: "user", content: "Hi" }], chat_template_kwargs: { enable_thinking: false } }),
    });
    event(r.ok ? "info" : "warn", "runtime", `${m.id} warmed up (${r.status})`);
  } catch (e) { event("warn", "runtime", `${m.id} warm-up failed: ${(e as Error).message}`); }
}

/* -- Slots by priority, and whether a model stayed hot ---------------------------------------------------------- */

export const gate = new SlotGate({
  enabled: () => settings().priorityEnabled,
  backgroundMaxWaitMs: () => settings().priorityBackgroundMaxWaitMs,
  timeoutMs: () => settings().priorityQueueTimeoutMs,
});
/** The classes holding each model's slots now, in grant order (release gives back the caller's own, else the newest). */
const granted = new Map<string, Priority[]>();

/** The model's llama-server slots: its `parallel`, unless its own flags set --parallel / -np. */
export function slotsOf(m: Model): number {
  const at = m.extra_args.findIndex((a) => a === "--parallel" || a === "-np");
  const n = at >= 0 ? Number(m.extra_args[at + 1]) : m.parallel;
  return Math.max(1, Number.isFinite(n) && n > 0 ? Math.floor(n) : 1);
}

const unloads = new Map<string, { at: number; why: string; upMs: number | null }[]>();
function noteUnload(id: string, why: string, readyAt: number | null) {
  const list = unloads.get(id) ?? [];
  list.push({ at: Date.now(), why, upMs: readyAt ? Date.now() - readyAt : null });
  unloads.set(id, list.slice(-20));
}

/** Per model mux runs, has run, or holds pinned: loaded since when, and the last times it went and why (Speed: "hot"). */
export function hotness() {
  const ids = new Set([...instances.keys(), ...unloads.keys(), ...listModels().filter((m) => m.pinned && m.enabled && isLocal(m)).map((m) => m.id)]);
  return [...ids].map((id) => {
    const i = instances.get(id), m = getModel(id), u = unloads.get(id) ?? [];
    return {
      id, pinned: !!m?.pinned, state: i?.state ?? "unloaded", hot: i?.state === "ready", loadedSince: i?.readyAt ?? null,
      lastUnload: u.length ? u[u.length - 1] : null, unloads24h: u.filter((x) => x.at > Date.now() - 86400_000).length, slots: m ? slotsOf(m) : null,
      inflight: i?.inflight ?? 0,
    };
  });
}

export const isLoaded = (id: string) => instances.get(id)?.state === "ready";

/** A model's runtime, for its status: loaded or not (a model server says so itself), and whether its server is busy. */
export async function runtimeOf(m: Model): Promise<{ state: "loaded" | "loading" | "unloaded" | "remote"; busy?: boolean; queued?: number; slots?: number; inflight?: number }> {
  if (isLocal(m)) {
    const i = instances.get(m.id);
    return { state: !i || i.state === "failed" || i.state === "unloading" ? "unloaded" : i.state === "ready" ? "loaded" : "loading", slots: slotsOf(m), inflight: i?.inflight ?? 0 };
  }
  if (isLocalService(m)) {
    const st = await serviceState(m);
    return { state: st.loaded ? "loaded" : "unloaded", busy: !!st.busy || (serviceInflight.get(m.id) ?? 0) > 0, queued: st.queued ?? 0, inflight: serviceInflight.get(m.id) ?? 0 };
  }
  return { state: "remote" };
}

// Cold storage asks before a folder leaves the internal disk: a model loaded or in use keeps it
setBusyCheck(async (m) => isLocal(m) ? instances.has(m.id) || pending.has(m.id)
  : isLocalService(m) ? (serviceInflight.get(m.id) ?? 0) > 0 || (await serviceState(m)).loaded : false);
export const instanceState = (id: string) => instances.get(id)?.state ?? null;
export const loadedIds = () => [...instances.keys()];

export interface InstanceStatus {
  id: string; backend: string; state: State; port: number; pid: number; estimateGb: number; rssGb: number | null;
  startedAt: number; readyAt: number | null; lastUsed: number; inflight: number; requests: number; idleMin: number;
  metrics: Record<string, number> | null;
}

async function scrape(inst: Instance): Promise<Record<string, number> | null> {
  if (inst.backend !== "llamacpp" || inst.state !== "ready") return null;
  try {
    const text = await (await fetch(`http://127.0.0.1:${inst.port}/metrics`, { signal: AbortSignal.timeout(1500) })).text();
    const out: Record<string, number> = {};
    for (const line of text.split("\n")) {
      const m = /^llamacpp:(\w+)\s+([\d.eE+-]+)/.exec(line);
      if (m) out[m[1]] = Number(m[2]);
    }
    return out;
  } catch { return null; }
}

export async function status(): Promise<InstanceStatus[]> {
  const list = [...instances.values()];
  const rss = await rssGb(list.map((i) => i.pid));
  return Promise.all(list.map(async (i) => ({
    id: i.id, backend: i.backend, state: i.state, port: i.port, pid: i.pid, estimateGb: i.estimateGb, rssGb: rss[i.pid] ?? null,
    startedAt: i.startedAt, readyAt: i.readyAt, lastUsed: i.lastUsed, inflight: i.inflight, requests: i.requests,
    idleMin: (Date.now() - i.lastUsed) / 60_000, metrics: await scrape(i),
  })));
}

export const failures = () => Object.fromEntries(lastFailure);
/** Let the next load try at once (the healer decides when to retry, not the 30 s guard). */
export const clearFailure = (id: string) => lastFailure.delete(id);
/** What the healer probes: each instance's port, process and in-flight count. */
export const probeTargets = () => [...instances.values()].map((i) => ({ id: i.id, backend: i.backend, port: i.port, pid: i.pid, state: i.state, inflight: i.inflight, readyAt: i.readyAt, healthPath: healthPath(getModel(i.id) ?? ({ backend: i.backend } as Model)) }));
export const trackedPids = () => new Set([...instances.values()].map((i) => i.pid));
export { logTail, isLocal };

/** Unload what has been idle past its keep-alive, and, under memory pressure, the idle ones LRU first. */
async function sweep() {
  const s = settings();
  for (const inst of [...instances.values()]) if (!getModel(inst.id)) await unload(inst.id, "model removed");
  // Past their idle time (keep_alive_min): the llama-servers as before; the model servers unless only observing
  if (config.role !== "gateway") await refreshServices();
  await gov.sweepIdle();
  if (s.pressureGuard) {
    const sys = await systemStats();
    if (sys.pressure >= 2) {
      // At "warn", only what has been idle 5 minutes: a 50 GB model used a minute ago was unloaded at once and reloaded
      // 20 s later (2026-11-20). At "critical", any idle model, as before.
      const idleFor = sys.pressure >= 4 ? 0 : 5 * 60_000;
      const victim = [...instances.values()].filter((i) => i.inflight === 0 && i.state === "ready" && !getModel(i.id)?.pinned && Date.now() - i.lastUsed >= idleFor).sort((a, b) => a.lastUsed - b.lastUsed)[0];
      if (victim) {
        event("warn", "runtime", `macOS reports memory pressure (${sys.pressure === 4 ? "critical" : "warn"}); unloading idle ${victim.id}`);
        await unload(victim.id, "memory pressure");
      }
    }
  }
}

/** Processes a previous mux left behind (it was killed, not stopped): stop them before starting anew. */
function reapOrphans() {
  for (const m of listModels()) {
    const file = join(RUN_DIR, `${m.id}.pid`);
    if (!existsSync(file)) continue;
    const pid = Number(readFileSync(file, "utf8"));
    try { process.kill(pid, "SIGTERM"); event("info", "runtime", `stopped ${m.id} (pid ${pid}) left by an earlier mux`); } catch { /* already gone */ }
    try { unlinkSync(file); } catch { /* gone */ }
  }
}

export function startRuntime() {
  reapOrphans();
  // Nothing a video job switched off stays off after a crash or a restart (before the pinned models are warmed below)
  if (config.role !== "gateway") {
    videoYield.restoreAtStart();
    setInterval(() => void videoYield.tick().catch((e) => event("error", "memory", `video yield: ${e.message}`)), 15_000).unref();
  }
  if (config.role !== "gateway") setInterval(() => void refreshServices().catch(() => undefined), 15_000).unref();
  setInterval(() => void sweep().catch((e) => event("error", "runtime", `sweep: ${e.message}`)), 30_000).unref();
  // Pinned models are wanted warm: load them once mux is up.
  setTimeout(() => {
    for (const m of listModels().filter((x) => x.pinned && x.enabled && isLocal(x))) void warm(m.id).catch(() => undefined);
  }, 2000);
}

export async function stopAll() {
  await Promise.all([...instances.keys()].map((id) => unload(id, "mux stopping")));
}

/* -- The memory governor (governor.ts, docs/memory.md): every model on this machine that holds memory ----------- */

/** What a Python model server says about each of its models in GET /v1/models (server/mux_governed.py). */
interface ServiceEntry { id?: string; loaded?: boolean; busy?: boolean; need_gb?: number; last_used?: number | null; jobs?: number; can_unload?: boolean }
interface ServiceSeen { port: number; base: string; origin: string; up: boolean; entries: ServiceEntry[]; at: number; loadedAt: number | null; pid: number | null; rssGb: number | null }
/** The model servers beside mux, by port, as last asked (every 15 s, and before room is made). */
const services = new Map<number, ServiceSeen>();
/** When mux last sent each model server work (by port): its last use when the server does not say. */
const serviceUse = new Map<number, number>();
const runFile = (cmd: string, args: string[]) => new Promise<string>((res) => execFile(cmd, args, { timeout: 5000 }, (_e, out) => res(String(out ?? ""))));

const portOf = (m: Model) => { try { const u = new URL(m.base_url ?? ""); return Number(u.port) || 80; } catch { return 0; } };
const serviceId = (port: number) => `service:${port}`;
const localServices = () => listModels().filter((m) => m.enabled && isLocalService(m));

let refreshing: Promise<void> | null = null;
let refreshedAt = 0;
/** Ask every model server how it is (at most every 2 s; concurrent callers share one round). */
export function refreshServices(fresh = false): Promise<void> {
  if (config.role === "gateway") return Promise.resolve();
  if (fresh && !refreshing) refreshedAt = 0;
  if (Date.now() - refreshedAt < 2000) return Promise.resolve();
  return (refreshing ??= doRefresh().finally(() => { refreshing = null; refreshedAt = Date.now(); }));
}
async function doRefresh() {
  const byPort = new Map<number, Model[]>();
  for (const m of localServices()) { const p = portOf(m); if (p) byPort.set(p, [...(byPort.get(p) ?? []), m]); }
  for (const p of [...services.keys()]) if (!byPort.has(p)) services.delete(p);
  await Promise.all([...byPort].map(async ([port, ms]) => {
    const base = (ms[0].base_url ?? "").replace(/\/$/, "");
    const prev = services.get(port);
    let entries: ServiceEntry[] = [], up = false;
    try {
      const r = await fetch(`${base}/models`, { signal: AbortSignal.timeout(1500) });
      entries = ((await r.json()) as { data?: ServiceEntry[] }).data ?? [];
      up = r.ok;
    } catch { /* down, or not started */ }
    const loaded = entries.some((e) => e.loaded === true);
    let loadedAt = prev?.loadedAt ?? null;
    if (loaded && loadedAt == null) {
      loadedAt = Date.now();
      // Seen loading since the last look (at mux's start it may have been loaded for long: not counted as a load)
      if (prev) gov.noteLoad(serviceId(port), `${entries.filter((e) => e.loaded).map((e) => e.id).join(", ")} loaded`);
    }
    if (!loaded) loadedAt = null;
    let pid = prev?.pid ?? null;
    if (loaded && pid == null) pid = Number((await runFile("lsof", ["-nP", `-iTCP:${port}`, "-sTCP:LISTEN", "-t"])).trim().split("\n")[0]) || null;
    const rss = loaded && pid ? (await rssGb([pid]))[pid] ?? null : null;
    services.set(port, { port, base, origin: new URL(base).origin, up, entries, at: Date.now(), loadedAt, pid, rssGb: rss });
  }));
}

function serviceBackend(sv: ServiceSeen, ms: Model[]): Backend {
  const s = settings();
  const loaded = sv.entries.filter((e) => e.loaded === true);
  const rows = loaded.map((e) => ms.find((m) => (m.upstream_model || m.id) === e.id) ?? ms.find((m) => m.id === e.id)).filter((m): m is Model => !!m);
  const registered = rows.reduce((a, m) => a + (typeof m.caps?.memGb === "number" && m.caps.memGb > 0 ? m.caps.memGb : m.size_bytes / GB), 0);
  const heldGb = loaded.length ? Math.round(Math.max(registered, sv.rssGb ?? 0) * 10) / 10 : 0;
  const busy = ms.some((m) => (serviceInflight.get(m.id) ?? 0) > 0) || sv.entries.some((e) => e.busy === true || (e.jobs ?? 0) > 0);
  const keeps = rows.map((m) => m.keep_alive_min).filter((x): x is number => typeof x === "number");
  const cls = rows.some((m) => m.pinned) ? "pinned" : keeps.includes(0) ? "warm" : "cold";
  const idleMin = keeps.length ? Math.max(...keeps) : s.governorServiceIdleMin;
  const said = Math.max(0, ...sv.entries.map((e) => (typeof e.last_used === "number" ? e.last_used * 1000 : 0)));
  const lastUsed = Math.max(said, serviceUse.get(sv.port) ?? 0) || (sv.loadedAt ?? 0);
  return {
    id: serviceId(sv.port), name: `${loaded.length ? loaded.map((e) => e.id).join(", ") : ms.map((m) => m.upstream_model || m.id).join(" / ")} (model server :${sv.port})`,
    kind: "service", models: ms.map((m) => m.id), cls,
    state: !loaded.length ? (busy ? "warming" : "cold") : busy ? "busy" : "hot",
    heldGb, lastUsed, loadedAt: sv.loadedAt, idleMs: cls === "cold" ? idleMin * 60_000 : 0,
    canUnload: sv.entries.some((e) => e.can_unload === true),
  };
}

function llamaBackend(i: Instance): Backend {
  const m = getModel(i.id), s = settings();
  const keep = m?.keep_alive_min ?? s.keepAliveMin;
  const cls = m?.pinned ? "pinned" : keep > 0 ? "cold" : "warm";
  const hot = i.state === "ready" || i.state === "loading";
  return {
    id: i.id, name: i.id, kind: "llama", models: [i.id], cls,
    state: i.state === "loading" ? "warming" : i.state !== "ready" ? "cold" : i.inflight > 0 ? "busy" : "hot",
    heldGb: hot ? i.estimateGb : 0, lastUsed: i.lastUsed, loadedAt: i.readyAt, idleMs: cls === "cold" ? keep * 60_000 : 0, canUnload: true,
  };
}

/** Every backend as last seen: the llama-servers mux runs now, and the model servers beside it. */
export function currentBackends(): Backend[] {
  const ms = localServices();
  return [
    ...[...instances.values()].map(llamaBackend),
    ...[...services.values()].map((sv) => serviceBackend(sv, ms.filter((m) => portOf(m) === sv.port))),
  ];
}

let lastSys: SystemStats | null = null;
const swapFull = () => !meterForTests && !!lastSys && lastSys.swapTotalGb > 0 && lastSys.swapGb / lastSys.swapTotalGb >= 0.9;
/** The rules now. In "swap" (the whole governor) the margin doubles while swap is 90% full or more. */
export function governorPolicy(): Policy {
  const s = settings();
  return { marginGb: s.memoryHeadroomGb * (s.governorMode === "swap" && swapFull() ? 2 : 1), minHotMs: s.governorMinHotSec * 1000, maxLoadsPerHour: s.governorMaxLoadsPerHour };
}
let meterForTests: (() => Promise<number>) | null = null;
/** Tests only: a stand-in for the Mac's free memory. */
export const setGovernorMeterForTests = (fn: (() => Promise<number>) | null) => { meterForTests = fn; };
async function governorFree(): Promise<number> {
  lastSys = await systemStats();
  if (meterForTests) return meterForTests();
  return settings().governorMeter === "pages" ? lastSys.pagesAvailGb : lastSys.memFreeGb;
}

/** Unload one backend: a llama-server stops (if still idle); a model server lets its weights go in-process. */
async function governorUnload(b: Backend, why: string): Promise<boolean> {
  if (b.kind === "llama") {
    const i = instances.get(b.id);
    if (!i || i.inflight > 0 || i.state !== "ready" || getModel(b.id)?.pinned) return false;
    return unload(b.id, why);
  }
  const sv = services.get(Number(b.id.split(":")[1]));
  if (!sv) return false;
  try {
    const r = await fetch(`${sv.origin}/admin/unload`, { method: "POST", signal: AbortSignal.timeout(120_000) });
    const j = (await r.json().catch(() => ({}))) as { unloaded?: boolean; reason?: string };
    if (!r.ok) { event("info", "memory", `${b.name} kept: ${j.reason ?? `answered ${r.status}`}`); return false; }
    noteUnload(b.id, why, sv.loadedAt);
    sv.entries = sv.entries.map((e) => ({ ...e, loaded: false }));
    sv.loadedAt = null;
    refreshedAt = 0;
    event("info", "memory", `unloaded ${b.name} (~${b.heldGb} GB): ${why}`);
    return true;
  } catch (e) {
    event("warn", "memory", `could not unload ${b.name}: ${(e as Error).message}`);
    return false;
  }
}

export const gov = new Governor({
  meter: governorFree,
  backends: async () => { await refreshServices(); return currentBackends(); },
  unload: governorUnload,
  policy: governorPolicy,
  // The llama-servers act in every mode (as mux always has); the model servers not while only observing
  acting: (b) => b.kind === "llama" || settings().governorMode !== "observe",
  log: (d) => { if (d.action !== "unload") event(d.action === "refuse" ? "warn" : "info", "memory", `${d.action} ${d.id}: ${d.why}`); },
});

/** Video yield (videoYield.ts): the chat models a big video job switches off, and back on after it. */
export const videoYield = new VideoYield({
  isLocal,
  busy: (id) => pending.has(id) || (!!instances.get(id) && (instances.get(id)!.inflight > 0 || instances.get(id)!.state === "loading")),
  loaded: (id) => !!instances.get(id) && instances.get(id)!.state !== "failed",
  sizeGb: (id) => instances.get(id)?.estimateGb ?? (getModel(id) ? estimateGb(getModel(id)!) : 0),
  unload: (id, why) => unload(id, why),
  load: async (id) => {
    const m = getModel(id);
    if (!m || !m.enabled || !isLocal(m)) return;
    await acquire(m, { noSlot: true });
    release(id, null, false);
  },
  meter: governorFree,
  jobState: async (job: YieldJob) => {
    try {
      const r = await fetch(job.url, { headers: job.headers, signal: AbortSignal.timeout(10_000) });
      if (r.status === 404) return "ended";
      if (!r.ok) return null;
      const st = String(((await r.json()) as { status?: unknown }).status ?? "");
      return ["queued", "running", "in_progress", "warming"].includes(st) ? "running" : "ended";
    } catch { return null; }
  },
  freeVideo: async (models) => {
    await refreshServices(true);
    for (const b of currentBackends()) {
      if (b.kind !== "service" || b.state !== "hot" || !b.models.some((id) => models.includes(id))) continue;
      const went = await governorUnload(b, "its video job ended: room for the models the video yield switches on again");
      gov.note({ action: went ? "unload" : "keep", id: b.id, why: went ? "video job ended: room for the yielded chat models" : "video job ended, but it is busy" });
    }
  },
  note: (action, id, why) => gov.note({ action, id, why }),
});

/** The job path (router/video.ts): the hold this model's acquire took, if any, is tied to the job it started. */
export const claimVideoYield = (modelId: string) => videoYield.claim(modelId);
export const attachVideoYield = (token: string, job: YieldJob) => videoYield.attach(token, job);
export const dropVideoYield = (token: string, why: string) => videoYield.drop(token, why);

/** GET /api/admin/memory: each model's class, state, memory and last use, the Mac's memory, and the governor's last decisions. */
export async function memoryReport() {
  await refreshServices(true);
  const free = await governorFree();
  const sys = lastSys!;
  const s = settings(), p = governorPolicy(), now = Date.now();
  const live = currentBackends();
  // The local models mux runs that are not loaded now, so every model's class shows
  const cold = listModels().filter((m) => m.enabled && isLocal(m) && !instances.has(m.id)).map((m): Backend => {
    const keep = m.keep_alive_min ?? s.keepAliveMin;
    const cls = m.pinned ? "pinned" : keep > 0 ? "cold" : "warm";
    return { id: m.id, name: m.id, kind: "llama", models: [m.id], cls, state: "cold", heldGb: 0, lastUsed: 0, loadedAt: null, idleMs: cls === "cold" ? keep * 60_000 : 0, canUnload: true };
  });
  const r1 = (n: number) => Math.round(n * 10) / 10;
  return {
    mode: s.governorMode, meter: s.governorMeter, policy: { ...p, minHotSec: p.minHotMs / 1000, serviceIdleMin: s.governorServiceIdleMin, llamaIdleMin: s.keepAliveMin },
    memory: {
      totalGb: r1(sys.memTotalGb), freeGb: r1(free), macosFreeGb: r1(sys.memFreeGb), pagesAvailGb: r1(sys.pagesAvailGb), compressedGb: r1(sys.compressedGb),
      swapUsedGb: r1(sys.swapGb), swapTotalGb: r1(sys.swapTotalGb), swapFull: swapFull(), pressure: sys.pressure === 4 ? "critical" : sys.pressure === 2 ? "warn" : "normal",
      heldByMuxGb: r1(live.reduce((a, b) => a + b.heldGb, 0)),
    },
    backends: [...live, ...cold].map((b) => {
      const e = evictable(b, now, p, gov.loadsLastHour(b.id));
      return {
        id: b.id, name: b.name, kind: b.kind, models: b.models, class: b.cls, state: b.state, heldGb: b.heldGb,
        lastUsed: b.lastUsed || null, idleForMin: b.lastUsed ? r1((now - b.lastUsed) / 60_000) : null, idleMin: b.idleMs ? b.idleMs / 60_000 : null,
        loadedAt: b.loadedAt, loadsLastHour: gov.loadsLastHour(b.id), canUnload: b.canUnload,
        unloadableNow: b.state === "cold" ? null : e.ok ? true : e.why,
        ...(b.kind === "service" ? { up: services.get(Number(b.id.split(":")[1]))?.up ?? false } : {}),
      };
    }),
    videoYield: videoYield.report(),
    decisions: gov.decisions.slice(-50).reverse(),
  };
}

/** POST /api/admin/memory/unload/:id: unload one backend now, under the governor's rules for busy and pinned. */
export async function governorUnloadNow(id: string): Promise<{ ok: boolean; why: string }> {
  await refreshServices(true);
  const b = currentBackends().find((x) => x.id === id || (x.kind === "llama" && x.models.includes(id)));
  if (!b || b.state === "cold") return { ok: false, why: `${id} holds nothing now` };
  if (b.cls === "pinned") return { ok: false, why: `${b.name} is pinned: unpin it first (PATCH /api/admin/models/<id> {pinned: false})` };
  if (b.state !== "hot") return { ok: false, why: `${b.name} is ${b.state}: never unloaded then` };
  const went = await governorUnload(b, "unloaded from the admin API");
  gov.note({ action: went ? "unload" : "keep", id: b.id, why: went ? "unloaded from the admin API" : "asked to unload from the admin API, but it is busy" });
  return { ok: went, why: went ? `unloaded ${b.name}` : `${b.name} is busy` };
}
