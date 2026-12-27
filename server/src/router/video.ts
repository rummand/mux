import { randomBytes } from "node:crypto";
import { db, now } from "../db.js";
import { getModel, getRoute, listModels, type Kind } from "../models.js";
import { acquire, attachVideoYield, claimVideoYield, dropVideoYield, ModelUnavailable, release, upstreamFor } from "../runtime/manager.js";
import type { Tenant } from "../tenants.js";
import { fallbackFields, later, MuxError, noteFallback, retryAfterOf } from "./errors.js";
import { recordFailure, recordSuccess } from "./health.js";
import type { Ctx } from "./metering.js";
import { decide } from "./select.js";
import { loraCaller, LORA_ADULT_HEADER, LORA_TENANT_HEADER, mayUseAdultLoras, parseLoraField, planLoras, type LoraPlan } from "../loras.js";
import type { Model } from "../models.js";
import { noteWait, type Wait } from "../activity.js";
import { publicUrl } from "./reader.js";
import { privateAddress } from "./web.js";

/**
 * Video as async jobs (routes `video`, `video-depth`, `video-camera` and `video-subject`): POST /v1/videos/generations starts one and
 * answers 202 with an id; GET /v1/videos/{id} says how it is going, /content gives the mp4, /cancel stops it. The
 * video server (server/video/video_server.py on the Mac, :8313) does the work, and for `video-camera` the camera
 * server (server/video/camera_server.py, :8315, its models of kind "video-camera"), for `video-subject` the subject
 * server (server/video/subject_server.py, :8317, Phantom-Wan, kind "video-subject"); on the Railway gateway the job
 * goes to the node that has the model, which keeps its own job of it.
 *
 * `video-camera` is a kind of its own so that the two never stand in for each other: a route that lists no models
 * takes every model of its kind, and a Wan model would otherwise make a take while ignoring its camera, or a camera
 * model refuse a plain request. `video-subject` (a subject from reference pictures, no first frame or control) is its
 * own kind for the same reason.
 *
 * Each mux in the way gives the caller an id of its own and remembers, per tenant, which model and which upstream id
 * it stands for: a tenant can only see its own jobs, and the status and content are read from where the job runs
 * even when that machine's presence would take nothing new. Prompts and media are never logged.
 */
db.exec(`CREATE TABLE IF NOT EXISTS video_jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, model_id TEXT NOT NULL, upstream_id TEXT NOT NULL, created_at INTEGER NOT NULL)`);
// Which model the job was meant for, when another took it (owner, 2026-12-27): its status says so for its life
for (const c of ["fallback_from TEXT", "fallback_reason TEXT"]) { try { db.exec(`ALTER TABLE video_jobs ADD COLUMN ${c}`); } catch { /* there */ } }

/** A job is kept by the video server for an hour after it ends; its row here a while longer, then it goes. */
const ROW_KEEP_MS = 26 * 3600_000;

interface JobRow { id: string; tenant_id: string; model_id: string; upstream_id: string; created_at: number; fallback_from?: string | null; fallback_reason?: string | null }

/** The upstream's error message, from its JSON when it has one. */
export async function upstreamError(res: Response): Promise<{ message: string; type?: string }> {
  const text = (await res.text()).slice(0, 1000);
  try {
    const e = (JSON.parse(text) as { error?: { message?: string; type?: string; wait?: Wait } }).error;
    // A node's reason to wait (its model coming in from its drive, another tenant on it): kept for this caller's reply
    if (e?.wait?.reason) noteWait({ ...e.wait, ...(res.headers.get("retry-after") ? { retry_after_s: Number(res.headers.get("retry-after")) } : {}) });
    if (e?.message) return { message: e.message, type: e.type };
  } catch { /* plain text */ }
  return { message: text.slice(0, 300) || `HTTP ${res.status}` };
}

/** Whether the caller named a route or model of this kind (after its aliases, with or without "mux/"). */
function asksForKind(tenant: Tenant, requested: string | undefined, kind: Kind): boolean {
  if (!requested) return false;
  const named = (tenant.aliases[requested.trim()] ?? requested.trim()).replace(/^mux\//, "");
  return getRoute(named)?.kind === kind || getModel(named)?.kind === kind
    || listModels().some((m) => m.kind === kind && m.upstream_model === named);
}

/** Whether the caller named the camera route or a camera model. */
export function asksForCamera(tenant: Tenant, requested: string | undefined): boolean {
  return asksForKind(tenant, requested, "video-camera");
}

/** The route of HunyuanVideo 1.5 (server/video/hunyuan_server.py, :8341): kind "video", opt-in, no fallback. */
export const HUNYUAN_ROUTE = "video-hunyuan";

/** POST /v1/videos/generations: pick a video model, start the job there, and answer with mux's id for it. */
export async function createVideo(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const requested = typeof body.model === "string" ? body.model : undefined;
  if (requested && asksForUpscale(ctx.tenant, requested)) throw new MuxError(400, "invalid_request", `${UPSCALE_ROUTE} makes a clip bigger: POST /v1/videos/upscale with video_b64, video_url or source_video_id, and factor`);
  if (requested && asksForInterpolate(ctx.tenant, requested)) throw new MuxError(400, "invalid_request", `${INTERPOLATE_ROUTE} adds frames to a clip: POST /v1/videos/interpolate with video_b64, video_url or source_video_id, and fps or factor`);
  if (requested === "video-depth" && !body.control) throw new MuxError(400, "invalid_request", "video-depth needs control: {type: \"depth\", video_b64, format}");
  // video-hunyuan (HunyuanVideo 1.5 on the Mac, docs/video-hunyuan.md): the AI label is always burned in; said here too so
  // a request that can never run does not wake the Mac
  if (requested === HUNYUAN_ROUTE && body.label === false) throw new MuxError(400, "invalid_request", "label cannot be turned off on video-hunyuan: every clip carries the AI label");
  const kind: Kind = asksForCamera(ctx.tenant, requested) ? "video-camera" : asksForKind(ctx.tenant, requested, "video-subject") ? "video-subject" : "video";
  if (kind === "video-subject") {
    const refs = body.reference_images_b64;
    if (!Array.isArray(refs) || !refs.length || refs.some((r) => typeof r !== "string" || !r)) throw new MuxError(400, "invalid_request", "video-subject needs reference_images_b64: 1 to 4 pictures of the subject, on white");
  }
  if (kind === "video-camera") {
    // Checked here so a request that can never work does not wake the Mac; the camera server checks the rest
    const cam = body.camera as Record<string, unknown> | undefined;
    if (!cam || typeof cam !== "object" || !Array.isArray(cam.frames) || !cam.frames.length) throw new MuxError(400, "invalid_request", "video-camera needs camera: {convention: \"sets\", sensorMm, aspect, frames: [{t, pos, quat, focalMm}]}");
    if (typeof body.image_b64 !== "string" || !body.image_b64) throw new MuxError(400, "invalid_request", "video-camera needs image_b64: the first frame of the take");
  }
  const d = decide(ctx.tenant, requested, kind, null);
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  // LoRAs (loras.ts): only a model of their family (video-hq's LTX-2.3, video-hunyuan's HunyuanVideo 1.5) takes them; the
  // field is rewritten per upstream
  const uses = parseLoraField(body.loras);
  let plan: LoraPlan<Model> | null = null;
  let candidates = d.candidates;
  if (uses?.length) {
    plan = await planLoras(loraCaller(ctx.tenant, ctx.loraOnBehalf, ctx.loraAdult), uses, candidates, d.route?.name ?? requested, body.prompt);
    candidates = plan.candidates;
    ctx.reason = `${ctx.reason}; loras ${uses.map((u) => u.id).join(", ")}`;
  }
  try {
    return await startJob(ctx, candidates, "generations", async (m, up) => ({ ...body, model: up.model, ...(plan ? { loras: plan.forUpstream(m) } : {}) }), signal, plan);
  } finally { plan?.release(); }
}

/**
 * The job starts on the first candidate that takes it (POST {upstream}/videos/{path}); mux's id for it is kept per
 * tenant in video_jobs, so GET /v1/videos/{id}, /content and /cancel work the same for every video route.
 */
async function startJob(ctx: Ctx, candidates: Model[], path: "generations" | "upscale" | "interpolate",
  bodyFor: (m: Model, up: { model: string }) => Promise<Record<string, unknown>>, signal: AbortSignal, plan: LoraPlan<Model> | null = null): Promise<Record<string, unknown>> {
  db.prepare("DELETE FROM video_jobs WHERE created_at < ?").run(now() - ROW_KEEP_MS);
  let last = "";
  let retry: number | undefined;
  let mismatch = "";
  for (const [i, m] of (ctx.noFallback ? candidates.slice(0, 1) : candidates).entries()) {
    if (i > 0) ctx.fallbacks = i;
    let up;
    try { up = await acquire(m); } catch (e) {
      retry = later(retry, retryAfterOf(e));
      // This machine resting (presence) or short of memory is not the model failing: no cooldown for it
      if (!(e instanceof ModelUnavailable && (e.type === "node_resting" || e.type === "memory_busy"))) recordFailure(m.id);
      noteFallback(ctx, m.id, e);
      last = `${m.id}: ${(e as Error).message}`;
      continue;
    }
    ctx.modelId = m.id;
    const tu = performance.now();
    // A big video job may have switched chat models off for its memory (runtime/videoYield.ts): back on when it ends
    const hold = claimVideoYield(m.id);
    let held = false;
    try {
      // The route the caller named goes on as the model's own name; video-depth's control and video-camera's camera
      // are checked above
      const headers: Record<string, string> = { ...up.headers, "content-type": "application/json" };
      if (plan && m.backend === "node") headers[LORA_TENANT_HEADER] = ctx.tenant.id;
      if (plan && m.backend === "node" && mayUseAdultLoras(ctx.tenant)) headers[LORA_ADULT_HEADER] = "1";
      const res = await fetch(`${up.baseUrl}/videos/${path}`, { method: "POST", headers, body: JSON.stringify(await bodyFor(m, up)), signal });
      ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
      if (res.ok) {
        const job = (await res.json()) as Record<string, unknown>;
        if (typeof job.id !== "string") throw new Error("the video server answered without an id");
        const id = `video_${randomBytes(12).toString("hex")}`;
        db.prepare("INSERT INTO video_jobs(id, tenant_id, model_id, upstream_id, created_at, fallback_from, fallback_reason) VALUES(?, ?, ?, ?, ?, ?, ?)")
          .run(id, ctx.tenant.id, m.id, job.id, now(), ctx.fallbackFrom ?? null, ctx.fallbackReason ?? null);
        if (hold) { attachVideoYield(hold, { url: `${up.baseUrl}/videos/${encodeURIComponent(job.id)}`, headers: up.headers }); held = true; }
        recordSuccess(m.id, null, null);
        return { ...job, id, model: job.model ?? m.id, ...fallbackFields(ctx) };
      }
      const err = await upstreamError(res);
      // A family mismatch on one of the gateway's nodes tries the next model; any other LoRA error is the caller's
      if (plan?.gateway && err.type === "lora_family_mismatch") { mismatch = err.message; noteFallback(ctx, m.id, new Error(err.message), err.type); last = `${m.id}: ${err.message}`; continue; }
      // The request itself is wrong (or the queue is full there): another model would say the same
      if (res.status < 500 && res.status !== 429) throw new MuxError(res.status, err.type ?? "invalid_request", err.message);
      if (res.status !== 429 && err.type !== "memory_busy") recordFailure(m.id);   // busy or short of memory is not failing
      retry = later(retry, retryAfterOf(null, res));
      noteFallback(ctx, m.id, new Error(err.message), err.type ?? `http_${res.status}`);
      last = `${m.id}: HTTP ${res.status} ${err.message.slice(0, 200)}`;
    } catch (e) {
      if (e instanceof MuxError || signal.aborted) throw e;
      recordFailure(m.id);
      noteFallback(ctx, m.id, e);
      last = `${m.id}: ${(e as Error).message}`;
    } finally {
      release(m.id);
      if (hold && !held) dropVideoYield(hold, "its job was not accepted");
    }
  }
  if (mismatch) throw new MuxError(400, "lora_family_mismatch", mismatch);
  throw new MuxError(503, "all_models_failed", last || "no video model could take the request", retry);
}

function jobOf(tenant: Tenant, id: string): { row: JobRow; base: string; headers: Record<string, string> } {
  const row = db.prepare("SELECT * FROM video_jobs WHERE id = ? AND tenant_id = ?").get(id, tenant.id) as JobRow | undefined;
  if (!row) throw new MuxError(404, "not_found", "no such video (or it expired: videos are kept 1 hour)");
  const m = getModel(row.model_id);
  if (!m) throw new MuxError(404, "not_found", `the model that made this video (${row.model_id}) is gone`);
  const up = upstreamFor(m);
  return { row, base: up.baseUrl, headers: up.headers };
}

export async function ask(url: string, init: RequestInit & { headers: Record<string, string> }, signal: AbortSignal | undefined, timeoutMs: number): Promise<Response> {
  try {
    return await fetch(url, { ...init, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs) });
  } catch (e) {
    throw new MuxError(502, "upstream_unreachable", `the machine doing this job did not answer: ${(e as Error).message}`);
  }
}

export async function failed(res: Response): Promise<never> {
  const err = await upstreamError(res);
  throw new MuxError(res.status, err.type ?? (res.status === 404 ? "not_found" : "upstream_error"), err.message);
}

/** GET /v1/videos/{id}: the job as the video server says, under mux's id. */
export async function videoStatus(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/videos/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, ...fallbackFields({ fallbackFrom: row.fallback_from, fallbackReason: row.fallback_reason }) };
}

/** GET /v1/videos/{id}/content: the mp4. */
export async function videoContent(tenant: Tenant, id: string, signal?: AbortSignal): Promise<{ type: string; body: Buffer }> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/videos/${encodeURIComponent(row.upstream_id)}/content`, { headers }, signal, 300_000);
  if (!res.ok) return failed(res);
  return { type: res.headers.get("content-type") ?? "video/mp4", body: Buffer.from(await res.arrayBuffer()) };
}

/** POST /v1/videos/{id}/cancel. */
export async function cancelVideo(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/videos/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

// ── Upscaling (route `video-upscale`: Kandinsky VSR 2.0 on the Mac, server/video/upscale_server.py, docs/video-upscale.md)

/** The route of the video upscaler. Its models are kind "video" and opt-in: they answer only on this route. */
export const UPSCALE_ROUTE = "video-upscale";
/** A clip fetched from video_url (or a source video) at most this big: as base64 it still fits the 200 MB body to the Mac. */
export const UPSCALE_MAX_BYTES = 140 * 1024 * 1024;
const MAX_HOPS = 5;

/** Whether the caller named the upscale route or one of its models (as listed, or by its name upstream). */
export function asksForUpscale(tenant: Tenant, requested: string): boolean {
  return asksForRoute(tenant, requested, UPSCALE_ROUTE);
}

/** The route of frame interpolation (RIFE 4.25 on the Mac, server/video/interpolate_server.py, docs/video-interpolate.md):
 * a clip in, the same clip at a higher frame rate out. Its model is kind "video" and opt-in, as the upscaler's. */
export const INTERPOLATE_ROUTE = "video-interpolate";

/** Whether the caller named the interpolation route or one of its models. */
export function asksForInterpolate(tenant: Tenant, requested: string): boolean {
  return asksForRoute(tenant, requested, INTERPOLATE_ROUTE);
}

function asksForRoute(tenant: Tenant, requested: string, route: string): boolean {
  const named = (tenant.aliases[requested.trim()] ?? requested.trim()).replace(/^mux\//, "");
  if (named === route) return true;
  const r = getRoute(route);
  return !!r && r.candidates.some((id) => id === named || getModel(id)?.upstream_model === named);
}

/** The clip at video_url, fetched on the public web only (each redirect checked again), at most UPSCALE_MAX_BYTES. */
export async function fetchVideo(raw: string, signal: AbortSignal, isPrivate: (ip: string) => boolean): Promise<Buffer> {
  const check = async (u: string) => {
    try { return await publicUrl(u, isPrivate); } catch (e) {
      throw new MuxError(400, "invalid_request", `video_url: ${(e as Error).message.replace("only pages on the public web can be read", "only an address on the public web can be fetched")}`);
    }
  };
  let url = await check(raw);
  for (let hop = 0; ; hop++) {
    const res = await fetch(url, { redirect: "manual", signal: AbortSignal.any([signal, AbortSignal.timeout(180_000)]) }).catch((e) => {
      if (signal.aborted) throw e;
      throw new MuxError(502, "upstream_error", `video_url could not be fetched (${(e as Error).name === "TimeoutError" ? "no answer in time" : (e as Error).name})`);
    });
    const loc = res.headers.get("location");
    if (res.status >= 300 && res.status < 400 && loc) {
      await res.body?.cancel().catch(() => {});
      if (hop >= MAX_HOPS) throw new MuxError(400, "invalid_request", `video_url redirects more than ${MAX_HOPS} times`);
      let next: URL;
      try { next = new URL(loc, url); } catch { throw new MuxError(400, "invalid_request", "video_url redirects to an address that is not one"); }
      url = await check(next.toString());
      continue;
    }
    if (!res.ok) {
      await res.body?.cancel().catch(() => {});
      throw new MuxError(400, "invalid_request", `video_url answered HTTP ${res.status}`);
    }
    const tooBig = () => new MuxError(413, "file_too_large", `the clip at video_url is over ${UPSCALE_MAX_BYTES / 1024 / 1024} MB`);
    if (Number(res.headers.get("content-length")) > UPSCALE_MAX_BYTES) { await res.body?.cancel().catch(() => {}); throw tooBig(); }
    const chunks: Buffer[] = [];
    let n = 0;
    if (res.body) {
      const reader = res.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        n += value.byteLength;
        if (n > UPSCALE_MAX_BYTES) { await reader.cancel().catch(() => {}); throw tooBig(); }
        chunks.push(Buffer.from(value));
      }
    }
    if (!n) throw new MuxError(400, "invalid_request", "video_url answered with nothing");
    return Buffer.concat(chunks, n);
  }
}

export interface UpscaleOptions { isPrivate?: (ip: string) => boolean }

/**
 * POST /v1/videos/upscale {model: "video-upscale", video_b64 | video_url | source_video_id, factor: 2 | 4, seed?, label?}:
 * the clip goes to the upscaler as video_b64. video_url is fetched here (public web only); source_video_id is one of
 * the tenant's own mux videos (an H3 clip it just made, say): its mp4 is read from where it was made, or, when the
 * source and the upscaler are on the same node (Railway → the Mac), only the node's id for it is passed on and the
 * node reads it itself. The answer is a video job like any other: GET /v1/videos/{id}, /content, /cancel.
 */
export async function createUpscale(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal, opts: UpscaleOptions = {}): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const requested = typeof body.model === "string" ? body.model : UPSCALE_ROUTE;
  if (!asksForUpscale(ctx.tenant, requested)) throw new MuxError(400, "invalid_request", `POST /v1/videos/upscale takes model ${UPSCALE_ROUTE} (got ${requested.slice(0, 40)}); other video routes use /v1/videos/generations`);
  if (body.factor !== undefined && !["2", "4"].includes(String(body.factor).toLowerCase().replace(/x/g, "").trim())) throw new MuxError(400, "invalid_request", "factor must be 2 or 4");
  return clipJob(ctx, body, signal, opts, requested, "upscale");
}

/**
 * POST /v1/videos/interpolate {model: "video-interpolate", video_b64 | video_url | source_video_id, fps? | factor?, scale?, label?}:
 * the same clip at a higher frame rate (RIFE 4.25 on the Mac), its sound kept and the AI label burned in. The clip is
 * found as for an upscale (a video of the tenant's own, e.g. a Wan clip, by its id); the answer is a video job.
 */
export async function createInterpolate(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal, opts: UpscaleOptions = {}): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const requested = typeof body.model === "string" ? body.model : INTERPOLATE_ROUTE;
  if (!asksForInterpolate(ctx.tenant, requested)) throw new MuxError(400, "invalid_request", `POST /v1/videos/interpolate takes model ${INTERPOLATE_ROUTE} (got ${requested.slice(0, 40)}); other video routes use /v1/videos/generations`);
  if (body.label === false) throw new MuxError(400, "invalid_request", "label cannot be turned off: every interpolated clip carries the AI label");
  if (body.factor !== undefined && ![2, 2.5, 3, 4].includes(Number(body.factor))) throw new MuxError(400, "invalid_request", "factor must be 2, 2.5, 3 or 4");
  if (body.fps !== undefined && !(typeof body.fps === "number" && body.fps >= 24 && body.fps <= 120)) throw new MuxError(400, "invalid_request", "fps must be a number from 24 to 120");
  return clipJob(ctx, body, signal, opts, requested, "interpolate");
}

/** A job on a clip (upscale, interpolate): the clip from video_b64, video_url or source_video_id, sent on as video_b64
 * (or, on the node that made it, as that node's id for it). */
async function clipJob(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal, opts: UpscaleOptions, requested: string,
  path: "upscale" | "interpolate"): Promise<Record<string, unknown>> {
  const given = (["video_b64", "video_url", "source_video_id"] as const).filter((k) => body[k] !== undefined && body[k] !== null);
  if (given.length !== 1) throw new MuxError(400, "invalid_request", "send one of video_b64, video_url or source_video_id (a video of yours that mux made, e.g. an H3 clip)");
  const src = body[given[0]];
  if (typeof src !== "string" || !src.trim()) throw new MuxError(400, "invalid_request", `${given[0]} must be text`);
  const d = decide(ctx.tenant, requested, "video", null);
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  const { video_url: _url, source_video_id: _source, ...rest } = body;
  let videoB64: string | null = null;
  let source: JobRow | null = null;
  if (given[0] === "video_url") videoB64 = (await fetchVideo(src, signal, opts.isPrivate ?? privateAddress)).toString("base64");
  if (given[0] === "source_video_id") {
    source = (db.prepare("SELECT * FROM video_jobs WHERE id = ? AND tenant_id = ?").get(src, ctx.tenant.id) as JobRow | undefined) ?? null;
    if (!source) throw new MuxError(404, "not_found", "no such source_video_id (or it expired: videos are kept 1 hour)");
    const made = getModel(source.model_id);
    const sameNode = (m: Model) => !!made && m.backend === "node" && made.backend === "node" && !!m.provider_id && m.provider_id === made.provider_id;
    if (!d.candidates.length || !d.candidates.every(sameNode)) {
      try {
        const v = await videoContent(ctx.tenant, src, signal);
        if (v.body.length > UPSCALE_MAX_BYTES) throw new MuxError(413, "file_too_large", `the source video is over ${UPSCALE_MAX_BYTES / 1024 / 1024} MB`);
        videoB64 = v.body.toString("base64");
      } catch (e) {
        if (e instanceof MuxError) throw new MuxError(e.status, e.type, `source_video_id: ${e.message}`);
        throw e;
      }
      source = null;
    }
  }
  return startJob(ctx, d.candidates, path, async (_m, up) => ({
    ...rest, model: up.model, ...(videoB64 ? { video_b64: videoB64 } : {}), ...(source ? { source_video_id: source.upstream_id } : {}),
  }), signal);
}
