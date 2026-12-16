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
 */
db.exec(`CREATE TABLE IF NOT EXISTS scene_jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, model_id TEXT NOT NULL, upstream_id TEXT NOT NULL, created_at INTEGER NOT NULL)`);

/** A render is kept by the scene server for an hour after it ends; its row here a while longer, then it goes. */
const ROW_KEEP_MS = 26 * 3600_000;

export const SCENE_PASSES = ["colour", "depth"] as const;
export type ScenePass = (typeof SCENE_PASSES)[number];
/** A GLB of up to 150 MB as base64, and the rest of the request. */
export const SCENE_BODY_LIMIT = 210 * 1024 * 1024;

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
  const requested = routeName(body.model);
  let d;
  try { d = decide(ctx.tenant, requested, "scene-render", null); } catch (e) {
    // Every scene model out for now (its machine busy or away, cooling down): the contract's 503, in words
    if (e instanceof RouteError && e.status === 503) throw new MuxError(503, "all_models_failed", `no scene can be rendered now: ${e.message}`);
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
      const res = await fetch(`${up.baseUrl}/scenes/renders`, {
        method: "POST", headers: { ...up.headers, "content-type": "application/json" },
        body: JSON.stringify({ ...body, model: up.model }), signal,
      });
      ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
      if (res.ok) {
        const job = (await res.json()) as Record<string, unknown>;
        if (typeof job.id !== "string") throw new Error("the scene server answered without an id");
        const id = `scene_${randomBytes(12).toString("hex")}`;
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
  throw new MuxError(503, "all_models_failed", why.length ? `no scene can be rendered now: ${[...new Set(why)].join("; ")}` : "no scene render model is set up: run deploy/scene-render.sh on the Mac");
}

function jobOf(tenant: Tenant, id: string): { row: JobRow; base: string; headers: Record<string, string> } {
  const row = db.prepare("SELECT * FROM scene_jobs WHERE id = ? AND tenant_id = ?").get(id, tenant.id) as JobRow | undefined;
  if (!row) throw new MuxError(404, "not_found", "no such scene render (or it expired: renders are kept 1 hour)");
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
