import { randomBytes } from "node:crypto";
import { db, now } from "../db.js";
import { getModel } from "../models.js";
import { acquire, ModelUnavailable, release, upstreamFor } from "../runtime/manager.js";
import type { Tenant } from "../tenants.js";
import { fallbackFields, later, MuxError, noteFallback, retryAfterOf } from "./errors.js";
import { recordFailure, recordSuccess } from "./health.js";
import type { Ctx } from "./metering.js";
import { decide, RouteError } from "./select.js";
import { ask, failed, upstreamError } from "./video.js";

/**
 * Images as async jobs, for the models that take longer than a gateway may hold a request open (Qwen-Image-2.1:
 * 6–8 minutes an image on the Mac, Railway cuts a request at 5): POST /v1/images/jobs answers 202 with an id;
 * GET /v1/images/jobs/{id} says how it is going (status queued | in_progress | completed | failed | cancelled,
 * progress 0–1, step, steps); /content gives the picture as /v1/images/generations would ({created, model, data:
 * [{b64_json}]}); /cancel stops it between two steps. The image server (server/images/image_server.py, :8312) does
 * the work and takes jobs for Qwen only; on the Railway gateway the job goes to the node that has the model, which
 * keeps its own job of it, as video and backdrops do.
 *
 * Body (JSON): {model: a route or model of kind image (image-qwen, image-edit-qwen), prompt, size?, seed?, steps?,
 * images?: [base64 PNG or JPEG, or data URLs; up to 10, the first the picture being edited]}.
 *
 * Each mux in the way gives the caller an id of its own and remembers, per tenant, which model and which upstream id
 * it stands for: a tenant can only see its own jobs. Prompts and pictures are never logged. A busy Mac (another image
 * on the GPU, or short of memory) is a 503 all_models_failed at once, saying why in words.
 */
db.exec(`CREATE TABLE IF NOT EXISTS image_jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, model_id TEXT NOT NULL, upstream_id TEXT NOT NULL, created_at INTEGER NOT NULL)`);
for (const c of ["fallback_from TEXT", "fallback_reason TEXT"]) { try { db.exec(`ALTER TABLE image_jobs ADD COLUMN ${c}`); } catch { /* there */ } }

/** The image server keeps a job an hour after it ends; its row here a while longer, then it goes. */
const ROW_KEEP_MS = 26 * 3600_000;
/** JSON with up to 10 pictures as base64. */
export const IMAGE_JOB_BODY_LIMIT = 96 * 1024 * 1024;

interface JobRow { id: string; tenant_id: string; model_id: string; upstream_id: string; created_at: number; fallback_from?: string | null; fallback_reason?: string | null }

/** POST /v1/images/jobs: start the job where the route's model runs, and answer with mux's id for it. */
export async function createImageJob(ctx: Ctx, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  if (typeof body.prompt !== "string" || !body.prompt.trim()) throw new MuxError(400, "invalid_request", "prompt is required");
  if (typeof body.model !== "string" || !body.model.trim()) throw new MuxError(400, "invalid_request", "model is required: an image route that runs as a job (image-qwen, image-edit-qwen)");
  if (body.images !== undefined && (!Array.isArray(body.images) || body.images.length > 10 || !body.images.every((x) => typeof x === "string")))
    throw new MuxError(400, "invalid_request", "images must be a list of up to 10 base64 pictures");
  const requested = body.model;
  let d;
  try { d = decide(ctx.tenant, requested, "image", null); } catch (e) {
    if (e instanceof RouteError && e.status === 503) throw new MuxError(503, "all_models_failed", `no image can be made now: ${e.message}`);
    throw e;
  }
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  db.prepare("DELETE FROM image_jobs WHERE created_at < ?").run(now() - ROW_KEEP_MS);
  const why: string[] = [];
  let retry: number | undefined;
  // A job is a try of the model asked for: never another model in its place (no fallback past the first that answers)
  for (const [i, m] of (ctx.noFallback ? d.candidates.slice(0, 1) : d.candidates).entries()) {
    if (i > 0) ctx.fallbacks = i;
    let up;
    try { up = await acquire(m); } catch (e) {
      const busy = e instanceof ModelUnavailable && (e.type === "node_resting" || e.type === "memory_busy");
      if (!busy) recordFailure(m.id);
      retry = later(retry, retryAfterOf(e));
      noteFallback(ctx, m.id, e);
      why.push((e as Error).message);
      continue;
    }
    ctx.modelId = m.id;
    const tu = performance.now();
    try {
      const res = await fetch(`${up.baseUrl}/images/jobs`, {
        method: "POST", headers: { ...up.headers, "content-type": "application/json" },
        body: JSON.stringify({ ...body, model: up.model }), signal,
      });
      ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
      if (res.ok) {
        const job = (await res.json()) as Record<string, unknown>;
        if (typeof job.id !== "string") throw new Error("the image server answered without a job id");
        const id = `imgjob_${randomBytes(12).toString("hex")}`;
        db.prepare("INSERT INTO image_jobs(id, tenant_id, model_id, upstream_id, created_at, fallback_from, fallback_reason) VALUES(?, ?, ?, ?, ?, ?, ?)")
          .run(id, ctx.tenant.id, m.id, job.id, now(), ctx.fallbackFrom ?? null, ctx.fallbackReason ?? null);
        recordSuccess(m.id, null, null);
        return { ...job, id, model: m.id, ...fallbackFields(ctx) };
      }
      const err = await upstreamError(res);
      // The request itself is wrong (or this model takes no jobs): another model would say the same
      if (res.status < 500 && res.status !== 429) throw new MuxError(res.status, err.type ?? "invalid_request", err.message);
      // Busy there (another image, its memory) or a node whose own models could not: not this model failing
      const busy = res.status === 503 || res.status === 429 || err.type === "all_models_failed";
      retry = later(retry, retryAfterOf(null, res));
      if (!busy) recordFailure(m.id);
      noteFallback(ctx, m.id, new Error(err.message), err.type ?? `http_${res.status}`);
      why.push(busy ? err.message : `${m.id}: HTTP ${res.status} ${err.message.slice(0, 200)}`);
    } catch (e) {
      if (e instanceof MuxError || signal.aborted) throw e;
      recordFailure(m.id);
      noteFallback(ctx, m.id, e);
      why.push(`${m.id}: ${(e as Error).message}`);
    } finally {
      release(m.id);
    }
  }
  throw new MuxError(503, "all_models_failed", why.length ? `no image can be made now: ${[...new Set(why)].join("; ")}` : "no model on this route takes image jobs", retry);
}

function jobOf(tenant: Tenant, id: string): { row: JobRow; base: string; headers: Record<string, string> } {
  const row = db.prepare("SELECT * FROM image_jobs WHERE id = ? AND tenant_id = ?").get(id, tenant.id) as JobRow | undefined;
  if (!row) throw new MuxError(404, "not_found", "no such image job (or it expired: jobs are kept 1 hour after they end)");
  const m = getModel(row.model_id);
  if (!m) throw new MuxError(404, "not_found", `the model of this job (${row.model_id}) is gone`);
  const up = upstreamFor(m);
  return { row, base: up.baseUrl, headers: up.headers };
}

/** GET /v1/images/jobs/{id}: the job as the image server says, under mux's id. */
export async function imageJobStatus(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/images/jobs/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: row.model_id, ...fallbackFields({ fallbackFrom: row.fallback_from, fallbackReason: row.fallback_reason }) };
}

/** GET /v1/images/jobs/{id}/content: {created, model, data: [{b64_json}]}. */
export async function imageJobContent(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/images/jobs/${encodeURIComponent(row.upstream_id)}/content`, { headers }, signal, 120_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), model: row.model_id };
}

/** POST /v1/images/jobs/{id}/cancel. */
export async function cancelImageJob(tenant: Tenant, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, id);
  const res = await ask(`${base}/images/jobs/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: row.model_id };
}
