import { randomBytes } from "node:crypto";
import { db, now } from "../db.js";
import { getModel, getRoute, listModels } from "../models.js";
import { acquire, ModelUnavailable, release, upstreamFor } from "../runtime/manager.js";
import type { Tenant } from "../tenants.js";
import { MuxError } from "./errors.js";
import { recordFailure, recordSuccess } from "./health.js";
import type { Ctx } from "./metering.js";
import { decide, RouteError } from "./select.js";
import { ask, failed, upstreamError } from "./video.js";

/**
 * Scene renders (Thread's Sets: the hidden builder), route and kind `scene-render`, answered by the scene server
 * (server/scene/scene_server.py on the Mac, :8319, model `blender`): Thread's set as a GLB, dressed with PBR materials,
 * a ground, a sky and plants and rendered with Blender's Cycles, an async job as backdrops are. POST /v1/scenes/renders
 * answers 202 with an id; GET /v1/scenes/renders/{id} says how it is going (and, once done, seconds, peak memory and
 * samples); /colour?camera= and /depth?camera= give one camera's picture; /cancel stops it. On the Railway gateway the
 * job goes to the node that has the model, which keeps its own job of it. docs/scene-render.md.
 *
 * Each mux in the way gives the caller an id of its own and remembers, per tenant, which model and which upstream id
 * it stands for: a tenant only sees its own jobs. The set and its words are never logged. When the Mac cannot take a
 * render (its presence, its memory, its queue) the answer is 503 all_models_failed, saying why in words.
 *
 * Performer renders (Thread's Character and performance) go the same way, on the same route, model and server: a take
 * ({fps, seconds, tracks}) of the grey MakeHuman Performer, rendered with Blender's Eevee as an mp4. POST
 * /v1/scenes/performances, GET /v1/scenes/performances/{id}, /video, /cancel. docs/performer-render.md.
 *
 * Motions (Thread's Character Studio) too: the library of body motion clips (CMU's capture and clips learned from a
 * video) is searched and read straight through (GET /v1/scenes/motions?q=, GET /v1/scenes/motions/{id}, POST
 * /v1/scenes/motions/youtube-search); learning a motion from a video or a YouTube segment is a job (POST
 * /v1/scenes/motions/learn → motion_…, GET …/learn/{id}, POST …/learn/{id}/cancel). docs/motion.md.
 *
 * Bodies (Thread's body sculpt and fit): MakeHuman's dials fitted to 1–4 photos (POST /v1/scenes/bodies/fit →
 * bodyfit_…, GET …/fit/{id}, …/fit/{id}/overlay?photo=&view=, POST …/fit/{id}/cancel) and a shaped body GLB with live
 * morphs (POST /v1/scenes/bodies → body_…, GET /v1/scenes/bodies/{id}, …/{id}/glb, POST …/{id}/cancel). Adults only:
 * an age under 18 is refused here as well as on the Mac (422 age_floor), never clamped. The photos are never logged
 * and are deleted on the Mac when the fit ends. docs/body-fit.md.
 */
db.exec(`CREATE TABLE IF NOT EXISTS scene_jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, model_id TEXT NOT NULL, upstream_id TEXT NOT NULL, created_at INTEGER NOT NULL)`);

/** A render is kept by the scene server for an hour after it ends; its row here a while longer, then it goes. */
const ROW_KEEP_MS = 26 * 3600_000;

export const SCENE_PASSES = ["colour", "depth"] as const;
export type ScenePass = (typeof SCENE_PASSES)[number];
/** A GLB of up to 150 MB as base64, and the rest of the request. */
export const SCENE_BODY_LIMIT = 210 * 1024 * 1024;
/** A take is keys only: the scene server takes up to 8 MB of it. */
export const PERFORMANCE_BODY_LIMIT = 8 * 1024 * 1024;

/** A video of up to 48 MB as base64 (about 30 s at 720p), and the rest of the request. */
export const MOTION_BODY_LIMIT = 70 * 1024 * 1024;

/** Up to four photos of up to 6 MB as base64, and the hints. */
export const BODY_FIT_LIMIT = 34 * 1024 * 1024;
/** A body is dials and targets only. */
export const BODY_BUILD_LIMIT = 64 * 1024;
/** MakeHuman's age dial at 18 years: the floor, refused below (never clamped). */
export const AGE_FLOOR = 0.34375;

/** What a job is on the scene server: its path there and the prefix of mux's id for it. */
type What = "renders" | "performances" | "motions/learn" | "bodies/fit" | "bodies";
const PREFIX: Record<What, string> = { renders: "scene_", performances: "perf_", "motions/learn": "motion_", "bodies/fit": "bodyfit_", bodies: "body_" };
const NOUN: Record<What, string> = { renders: "scene render", performances: "performance render", "motions/learn": "motion job", "bodies/fit": "body fit", bodies: "body" };
const NONE: Record<What, string> = { renders: "no scene can be rendered now", performances: "no performance can be rendered now", "motions/learn": "no motion can be learned now", "bodies/fit": "no body can be fitted now", bodies: "no body can be made now" };

interface JobRow { id: string; tenant_id: string; model_id: string; upstream_id: string; created_at: number }

/** The route to send a render to: one the caller names if it is a scene-render route or model, else `scene-render`. */
function routeName(model: unknown): string {
  const asked = typeof model === "string" ? model.trim().replace(/^mux\//, "") : "";
  if (asked && (getRoute(asked)?.kind === "scene-render" || getModel(asked)?.kind === "scene-render"
    || listModels().some((m) => m.kind === "scene-render" && m.upstream_model === asked))) return asked;
  const route = getRoute("scene-render");
  if (!route || route.kind !== "scene-render") throw new MuxError(503, "route_missing", "this mux has no route scene-render: run deploy/scene-render.sh on the Mac");
  return "scene-render";
}

/** POST /v1/scenes/renders: start the job where the route's model runs, and answer with mux's id for it. */
export async function createScene(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  // Checked here so a request that can never work does not wake the Mac; the scene server checks the rest
  if (typeof body.glb_b64 !== "string" || !body.glb_b64) throw new MuxError(400, "invalid_request", "glb_b64 is required: the set as a binary glTF (GLB), base64");
  if (!Array.isArray(body.cameras) || !body.cameras.length) throw new MuxError(400, "invalid_request", "cameras is required: [{id, pos: [x,y,z], quat: [x,y,z,w], focalMm, sensorMm: [w,h]}]");
  return create(ctx, body, signal, "renders");
}

/** POST /v1/scenes/performances: a Performer take, rendered grey as a clip. The scene server checks the take in full. */
export async function createPerformance(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const take = body.take as Record<string, unknown> | undefined;
  if (!take || typeof take !== "object" || Array.isArray(take)) throw new MuxError(400, "invalid_request", "take is required: {fps, seconds, tracks: {control: [[t_seconds, value, ease?], ...]}}");
  if (typeof take.seconds !== "number" || !(take.seconds >= 1 && take.seconds <= 10)) throw new MuxError(400, "invalid_request", "take.seconds must be from 1 to 10");
  return create(ctx, body, signal, "performances");
}

async function create(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal, what: What): Promise<Record<string, unknown>> {
  const requested = routeName(body.model);
  let d;
  try { d = decide(ctx.tenant, requested, "scene-render", null); } catch (e) {
    // Every scene model out for now (its machine busy or away, cooling down): the contract's 503, in words
    if (e instanceof RouteError && e.status === 503) throw new MuxError(503, "all_models_failed", `${NONE[what]}: ${e.message}`);
    throw e;
  }
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  db.prepare("DELETE FROM scene_jobs WHERE created_at < ?").run(now() - ROW_KEEP_MS);
  const why: string[] = [];
  for (const [i, m] of (ctx.noFallback ? d.candidates.slice(0, 1) : d.candidates).entries()) {
    if (i > 0) ctx.fallbacks = i;
    let up;
    try { up = await acquire(m); } catch (e) {
      // The machine resting (presence) or short of memory for now is not the model failing: no cooldown for it
      const busy = e instanceof ModelUnavailable && (e.type === "node_resting" || e.type === "memory_busy");
      if (!busy) recordFailure(m.id);
      why.push((e as Error).message);
      continue;
    }
    ctx.modelId = m.id;
    const tu = performance.now();
    try {
      const res = await fetch(`${up.baseUrl}/scenes/${what}`, {
        method: "POST", headers: { ...up.headers, "content-type": "application/json" },
        body: JSON.stringify({ ...body, model: up.model }), signal,
      });
      ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
      if (res.ok) {
        const job = (await res.json()) as Record<string, unknown>;
        if (typeof job.id !== "string") throw new Error("the scene server answered without an id");
        const id = `${PREFIX[what]}${randomBytes(12).toString("hex")}`;
        db.prepare("INSERT INTO scene_jobs(id, tenant_id, model_id, upstream_id, created_at) VALUES(?, ?, ?, ?, ?)").run(id, ctx.tenant.id, m.id, job.id, now());
        recordSuccess(m.id, null, null);
        return { ...job, id, model: "scene-render" };
      }
      const err = await upstreamError(res);
      // The request itself is wrong: another model would say the same
      if (res.status < 500 && res.status !== 429) throw new MuxError(res.status, err.type ?? "invalid_request", err.message);
      // Busy there (its queue, its memory) or a node whose own models could not: not this model failing
      if (res.status !== 429 && err.type !== "all_models_failed") recordFailure(m.id);
      why.push(res.status === 429 || err.type === "all_models_failed" ? err.message : `${m.id}: HTTP ${res.status} ${err.message.slice(0, 200)}`);
    } catch (e) {
      if (e instanceof MuxError || signal.aborted) throw e;
      recordFailure(m.id);
      why.push(`${m.id}: ${(e as Error).message}`);
    } finally {
      release(m.id);
    }
  }
  throw new MuxError(503, "all_models_failed", why.length ? `${NONE[what]}: ${[...new Set(why)].join("; ")}` : "no scene render model is set up: run deploy/scene-render.sh on the Mac");
}

function jobOf(tenant: Tenant, id: string, what: What = "renders"): { row: JobRow; base: string; headers: Record<string, string> } {
  const row = id.startsWith(PREFIX[what]) ? db.prepare("SELECT * FROM scene_jobs WHERE id = ? AND tenant_id = ?").get(id, tenant.id) as JobRow | undefined : undefined;
  if (!row) throw new MuxError(404, "not_found", `no such ${NOUN[what]} (or it expired: renders are kept 1 hour)`);
  const m = getModel(row.model_id);
  if (!m) throw new MuxError(404, "not_found", `the model that made this render (${row.model_id}) is gone`);
  const up = upstreamFor(m);
  return { row, base: up.baseUrl, headers: up.headers };
}

/** GET /v1/scenes/renders/{id}: the job as the scene server says, under mux's id. */
export async function sceneStatus(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/scenes/renders/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: "scene-render" };
}

/** GET /v1/scenes/renders/{id}/colour | depth ?camera=: one camera's picture, as it came. */
export async function sceneFile(tenant: Tenant, id: string, pass: ScenePass, camera: string | undefined, signal?: AbortSignal): Promise<{ type: string; body: Buffer }> {
  const { row, base, headers } = jobOf(tenant, id);
  const q = typeof camera === "string" && camera ? `?camera=${encodeURIComponent(camera)}` : "";
  const res = await ask(`${base}/scenes/renders/${encodeURIComponent(row.upstream_id)}/${pass}${q}`, { headers }, signal, 120_000);
  if (!res.ok) return failed(res);
  return { type: res.headers.get("content-type") ?? "image/png", body: Buffer.from(await res.arrayBuffer()) };
}

/** POST /v1/scenes/renders/{id}/cancel. */
export async function cancelScene(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/scenes/renders/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

/** GET /v1/scenes/performances/{id}: the take's render as the scene server says, under mux's id. */
export async function performanceStatus(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, "performances");
  const res = await ask(`${base}/scenes/performances/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: "scene-render" };
}

/** GET /v1/scenes/performances/{id}/video: the clip (video/mp4), as it came. */
export async function performanceVideo(tenant: Tenant, id: string, signal?: AbortSignal): Promise<{ type: string; body: Buffer }> {
  const { row, base, headers } = jobOf(tenant, id, "performances");
  const res = await ask(`${base}/scenes/performances/${encodeURIComponent(row.upstream_id)}/video`, { headers }, signal, 300_000);
  if (!res.ok) return failed(res);
  return { type: res.headers.get("content-type") ?? "video/mp4", body: Buffer.from(await res.arrayBuffer()) };
}

/** POST /v1/scenes/performances/{id}/cancel. */
export async function cancelPerformance(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, "performances");
  const res = await ask(`${base}/scenes/performances/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

/** POST /v1/scenes/motions/learn: a motion from a video (video_b64) or a YouTube segment (youtube_url, start, end). */
export async function createMotionLearn(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  if ((body.video_b64 == null) === (body.youtube_url == null)) throw new MuxError(400, "invalid_request", "send one of video_b64 (an mp4, mov or webm, at most 30 s) or youtube_url with start and end");
  if (body.youtube_url != null && (typeof body.start !== "number" || typeof body.end !== "number")) throw new MuxError(400, "invalid_request", "start and end are required with youtube_url: seconds into the video, at most 30 s apart");
  const out = await create(ctx, body, signal, "motions/learn");
  delete out.model;
  return out;
}

/** GET /v1/scenes/motions/learn/{id}: the job; once done, stats.motion_id names the clip in the library. */
export async function motionLearnStatus(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, "motions/learn");
  const res = await ask(`${base}/scenes/motions/learn/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

/** POST /v1/scenes/motions/learn/{id}/cancel. */
export async function cancelMotionLearn(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, "motions/learn");
  const res = await ask(`${base}/scenes/motions/learn/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

/** The age in a body request: under 18 years (hints.age_years) or under the floor (macros.age) is refused, never clamped. */
function ageFloor(macros: unknown, years?: unknown): void {
  if (typeof years === "number" && years < 18) throw new MuxError(422, "age_floor", "hints.age_years is under 18; refused");
  const age = macros && typeof macros === "object" && !Array.isArray(macros) ? (macros as Record<string, unknown>).age : undefined;
  if (typeof age === "number" && age < AGE_FLOOR - 1e-9) throw new MuxError(422, "age_floor", `age ${age.toFixed(3)} is under 18 years (${AGE_FLOOR}); refused`);
}

/** POST /v1/scenes/bodies/fit: MakeHuman's dials fitted to 1–4 photos. The scene server checks the photos in full. */
export async function createBodyFit(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const imgs = body.images_b64;
  if (!Array.isArray(imgs) || imgs.length < 1 || imgs.length > 4 || imgs.some((s) => typeof s !== "string" || !s)) {
    throw new MuxError(400, "invalid_request", "images_b64 is required: 1 to 4 photos (JPEG, PNG or WebP), base64");
  }
  const hints = body.hints && typeof body.hints === "object" && !Array.isArray(body.hints) ? body.hints as Record<string, unknown> : {};
  ageFloor(hints.macros, hints.age_years);
  return create(ctx, body, signal, "bodies/fit");
}

/** POST /v1/scenes/bodies: a shaped body GLB ({macros?, targets?, dials?}). */
export async function createBody(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  ageFloor(body.macros);
  return create(ctx, body, signal, "bodies");
}

type BodyWhat = "bodies/fit" | "bodies";

/** GET /v1/scenes/bodies/fit/{id} or /v1/scenes/bodies/{id}: the job under mux's id. */
export async function bodyStatus(tenant: Tenant, id: string, what: BodyWhat, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, what);
  const res = await ask(`${base}/scenes/${what}/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: "scene-render" };
}

/** GET /v1/scenes/bodies/{id}/glb, or /v1/scenes/bodies/fit/{id}/overlay?photo=&view=: the file, as it came. */
export async function bodyFile(tenant: Tenant, id: string, what: BodyWhat, query: Record<string, unknown>, signal?: AbortSignal): Promise<{ type: string; body: Buffer }> {
  const { row, base, headers } = jobOf(tenant, id, what);
  let path = `${base}/scenes/${what}/${encodeURIComponent(row.upstream_id)}/glb`;
  if (what === "bodies/fit") {
    const photo = typeof query.photo === "string" && /^[0-3]$/.test(query.photo) ? query.photo : "0";
    const view = query.view === "side" ? "side" : "overlay";
    path = `${base}/scenes/bodies/fit/${encodeURIComponent(row.upstream_id)}/overlay?photo=${photo}&view=${view}`;
  }
  const res = await ask(path, { headers }, signal, 120_000);
  if (!res.ok) return failed(res);
  return { type: res.headers.get("content-type") ?? (what === "bodies" ? "model/gltf-binary" : "image/jpeg"), body: Buffer.from(await res.arrayBuffer()) };
}

/** POST /v1/scenes/bodies/fit/{id}/cancel or /v1/scenes/bodies/{id}/cancel. */
export async function cancelBody(tenant: Tenant, id: string, what: BodyWhat, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id, what);
  const res = await ask(`${base}/scenes/${what}/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

const MOTION_ID = /^(cmu-\d{1,3}_\d{2}|learned-[0-9a-f]{16})$/;
const MOTION_QUERY = ["q", "limit", "walk", "seconds", "start", "end", "fps", "rate"] as const;

/**
 * The library, read straight through on the scene-render route's model (no job): GET /v1/scenes/motions?q=,
 * GET /v1/scenes/motions/{id}, POST /v1/scenes/motions/youtube-search. Answers come back as the scene server gave them.
 */
export async function motionLibrary(ctx: Ctx, call: { op: "search" | "clip" | "youtube"; id?: string; query?: Record<string, unknown>; body?: unknown }, signal: AbortSignal): Promise<unknown> {
  if (call.op === "clip" && !MOTION_ID.test(call.id ?? "")) throw new MuxError(404, "not_found", "no such motion: ids are cmu-<subject>_<trial> or learned-<16 hex>");
  const q = new URLSearchParams();
  for (const k of MOTION_QUERY) {
    const v = call.query?.[k];
    if (typeof v === "string") q.set(k, v);
  }
  // The model goes on in the query (GET) or the body, as create's does, so a node in the way asks its own scene server
  const body = (call.body && typeof call.body === "object" && !Array.isArray(call.body) ? call.body : {}) as Record<string, unknown>;
  const requested = routeName(call.op === "youtube" ? body.model : call.query?.model);
  let d;
  try { d = decide(ctx.tenant, requested, "scene-render", null); } catch (e) {
    if (e instanceof RouteError && e.status === 503) throw new MuxError(503, "all_models_failed", `the motion library can't be reached now: ${e.message}`);
    throw e;
  }
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  const why: string[] = [];
  for (const m of d.candidates) {
    let up;
    try { up = await acquire(m); } catch (e) { why.push((e as Error).message); continue; }
    ctx.modelId = m.id;
    try {
      const mq = new URLSearchParams(q);
      mq.set("model", up.model);
      const path = call.op === "search" ? `/scenes/motions?${mq}` : call.op === "clip" ? `/scenes/motions/${call.id}?${mq}` : "/scenes/motions/youtube-search";
      const res = await ask(`${up.baseUrl}${path}`, call.op === "youtube"
        ? { method: "POST", headers: { ...up.headers, "content-type": "application/json" }, body: JSON.stringify({ ...body, model: up.model }) }
        : { headers: up.headers }, signal, call.op === "youtube" ? 90_000 : 120_000);
      if (res.ok) return await res.json();
      const err = await upstreamError(res);
      if (res.status < 500 || res.status === 502 || res.status === 503) throw new MuxError(res.status, err.type ?? "invalid_request", err.message);
      why.push(`${m.id}: HTTP ${res.status} ${err.message.slice(0, 200)}`);
    } catch (e) {
      if (e instanceof MuxError || signal.aborted) throw e;
      why.push(`${m.id}: ${(e as Error).message}`);
    } finally {
      release(m.id);
    }
  }
  throw new MuxError(503, "all_models_failed", why.length ? `the motion library can't be reached now: ${[...new Set(why)].join("; ")}` : "no scene render model is set up: run deploy/scene-render.sh on the Mac");
}
