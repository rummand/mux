import { createHash, randomBytes } from "node:crypto";
import { db, now } from "../db.js";
import { getModel, getRoute, routeOptIn } from "../models.js";
import { acquire, ModelUnavailable, release, upstreamFor } from "../runtime/manager.js";
import { mayUse, type Tenant } from "../tenants.js";
import { MuxError } from "./errors.js";
import { recordFailure, recordSuccess } from "./health.js";
import type { Ctx } from "./metering.js";
import { decide, RouteError } from "./select.js";
import { ask, failed, upstreamError } from "./video.js";

/**
 * Thread Lab (docs/lab.md): rooms from photos (`lab-polylayout`: MapAnything + PolyLayout, server/lab/polylayout_server.py,
 * :8336) and a portrait animated by a driving face (`lab-portrait`: PersonaLive, server/lab/portrait_server.py, :8337).
 * Both are async jobs, as the scene renders are (router/scene.ts): POST /v1/lab/<what> answers 202 with mux's own id,
 * GET /v1/lab/<what>/{id} says how it is going and holds the result, a file comes from /v1/lab/<what>/{id}/<file>, and
 * /cancel stops it. Each mux on the way keeps, per tenant, which model and upstream id its id stands for: a tenant only
 * sees its own jobs. Both models are opt-in: a tenant reaches them only when its `allowed` names the route.
 *
 * Portraits: `subject` ("fictional" | {consent_id}) is required here as on the Mac (403 consent_required), and every
 * job's consent use is written to lab_consent (time, tenant, job, fictional or the consent id, the portrait's SHA-256;
 * never the picture). The age check and the AI label are the Mac server's (it refuses `label: false` too).
 */
db.exec(`CREATE TABLE IF NOT EXISTS lab_jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, what TEXT NOT NULL, model_id TEXT NOT NULL, upstream_id TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS lab_consent (
  ts INTEGER NOT NULL, tenant_id TEXT NOT NULL, job_id TEXT, subject TEXT NOT NULL, consent_id TEXT, portrait_sha256 TEXT, outcome TEXT NOT NULL)`);

const ROW_KEEP_MS = 26 * 3600_000;

export type LabWhat = "polylayout" | "portrait";
export const LAB_WHATS: LabWhat[] = ["polylayout", "portrait"];
const ROUTE: Record<LabWhat, string> = { polylayout: "lab-polylayout", portrait: "lab-portrait" };
const PREFIX: Record<LabWhat, string> = { polylayout: "layout_", portrait: "portrait_" };
const NONE: Record<LabWhat, string> = { polylayout: "no layout can be made now", portrait: "no portrait can be animated now" };
/** The files a finished job serves, and the query they pass on. */
export const LAB_FILES: Record<LabWhat, Record<string, string[]>> = { polylayout: { preview: ["photo"] }, portrait: { video: [] } };
/** Up to 30 photos of up to ~12 MB each as base64; a portrait and a driving clip. */
export const LAB_BODY_LIMIT: Record<LabWhat, number> = { polylayout: 400 * 1024 * 1024, portrait: 120 * 1024 * 1024 };

/**
 * Live webcam driving (docs/lab.md "Live"): off until the Mac reaches the owner's bar of 10 frames a second. The numbers
 * are the measured ones (docs/personalive.md); they change only with a new measurement.
 */
export const PORTRAIT_LIVE = {
  available: false,
  why: "PersonaLive on the Mac Studio (MPS, fp16) makes fewer than the 10 frames a second live driving needs; record a clip and animate it instead",
  measured_fps: null as number | null,
  latency_ms: null as number | null,
};

interface JobRow { id: string; tenant_id: string; what: LabWhat; model_id: string; upstream_id: string; created_at: number }

function routeOf(what: LabWhat): string {
  const name = ROUTE[what];
  const r = getRoute(name);
  if (!r || r.kind !== "lab") throw new MuxError(503, "route_missing", `this mux has no route ${name}: run deploy/lab-${what === "portrait" ? "personalive" : "polylayout"}.sh on the Mac`);
  return name;
}

function readSubject(v: unknown): { subject: string; consent_id: string | null } {
  if (v === "fictional") return { subject: "fictional", consent_id: null };
  const id = v && typeof v === "object" && !Array.isArray(v) ? (v as { consent_id?: unknown }).consent_id : undefined;
  if (typeof id === "string" && id.trim().length >= 1 && id.trim().length <= 128) return { subject: "consent", consent_id: id.trim() };
  throw new MuxError(403, "consent_required", "subject is required: \"fictional\" for an invented person, or {consent_id} for a real person who has given consent; a real person's portrait without consent is refused");
}

/** Checked here so a request that can never work does not wake the Mac; the lab servers check the rest. */
function precheck(what: LabWhat, body: Record<string, unknown>): { subject?: string; consent_id?: string | null; sha?: string } {
  if (what === "polylayout") {
    const imgs = body.images_b64;
    if (!Array.isArray(imgs) || imgs.length < 3 || imgs.length > 30 || imgs.some((s) => typeof s !== "string" || !s)) {
      throw new MuxError(400, "invalid_request", "images_b64 is required: 3 to 30 photos of one home, each a base64 JPEG or PNG");
    }
    return {};
  }
  const s = readSubject(body.subject);
  if (body.label === false) throw new MuxError(400, "invalid_request", "label: false is refused: the AI label is always burned into every frame");
  if (typeof body.portrait_b64 !== "string" || !body.portrait_b64) throw new MuxError(400, "invalid_request", "portrait_b64 is required: one face, a base64 JPEG or PNG");
  const d = body.driving as Record<string, unknown> | undefined;
  if (!d || typeof d !== "object" || Array.isArray(d) || (("video_b64" in d) === ("take" in d))) {
    throw new MuxError(400, "invalid_request", "driving is required: {video_b64} (a face video) or {take} (ARKit tracks for the Performer)");
  }
  const raw = body.portrait_b64.replace(/^data:[^,]*,/, "");
  return { ...s, sha: createHash("sha256").update(Buffer.from(raw, "base64")).digest("hex") };
}

function logConsent(tenant: Tenant, jobId: string | null, c: { subject?: string; consent_id?: string | null; sha?: string }, outcome: string) {
  db.prepare("INSERT INTO lab_consent(ts, tenant_id, job_id, subject, consent_id, portrait_sha256, outcome) VALUES(?, ?, ?, ?, ?, ?, ?)")
    .run(now(), tenant.id, jobId, c.subject ?? "fictional", c.consent_id ?? null, c.sha ?? null, outcome);
}

/** GET /api/admin/lab/consent: each portrait job's consent use, newest first. */
export function consentLog(limit = 200): Record<string, unknown>[] {
  return db.prepare("SELECT * FROM lab_consent ORDER BY ts DESC LIMIT ?").all(Math.max(1, Math.min(5000, limit))) as Record<string, unknown>[];
}

/** POST /v1/lab/<what>: start the job where the route's model runs, and answer with mux's id for it. */
export async function createLab(ctx: Ctx, what: LabWhat, body: Record<string, unknown>, signal: AbortSignal): Promise<Record<string, unknown>> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const consent = precheck(what, body);
  const requested = routeOf(what);
  let d;
  try { d = decide(ctx.tenant, requested, "lab", null); } catch (e) {
    if (e instanceof RouteError && e.status === 503) throw new MuxError(503, "all_models_failed", `${NONE[what]}: ${e.message}`);
    throw e;
  }
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  db.prepare("DELETE FROM lab_jobs WHERE created_at < ?").run(now() - ROW_KEEP_MS);
  const why: string[] = [];
  try {
    for (const [i, m] of (ctx.noFallback ? d.candidates.slice(0, 1) : d.candidates).entries()) {
      if (i > 0) ctx.fallbacks = i;
      let up;
      try { up = await acquire(m); } catch (e) {
        const busy = e instanceof ModelUnavailable && (e.type === "node_resting" || e.type === "memory_busy");
        if (!busy) recordFailure(m.id);
        why.push((e as Error).message);
        continue;
      }
      ctx.modelId = m.id;
      const tu = performance.now();
      try {
        const res = await fetch(`${up.baseUrl}/lab/${what}`, {
          method: "POST", headers: { ...up.headers, "content-type": "application/json" },
          body: JSON.stringify({ ...body, model: up.model }), signal,
        });
        ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
        if (res.ok) {
          const job = (await res.json()) as Record<string, unknown>;
          if (typeof job.id !== "string") throw new Error("the lab server answered without an id");
          const id = `${PREFIX[what]}${randomBytes(12).toString("hex")}`;
          db.prepare("INSERT INTO lab_jobs(id, tenant_id, what, model_id, upstream_id, created_at) VALUES(?, ?, ?, ?, ?, ?)").run(id, ctx.tenant.id, what, m.id, job.id, now());
          recordSuccess(m.id, null, null);
          if (what === "portrait") logConsent(ctx.tenant, id, consent, "accepted");
          return { ...job, id, model: ROUTE[what] };
        }
        const err = await upstreamError(res);
        if (res.status < 500 && res.status !== 429) throw new MuxError(res.status, err.type ?? "invalid_request", err.message);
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
  } catch (e) {
    if (what === "portrait") logConsent(ctx.tenant, null, consent, `refused: ${e instanceof MuxError ? e.type : "error"}`);
    throw e;
  }
  if (what === "portrait") logConsent(ctx.tenant, null, consent, "refused: all_models_failed");
  throw new MuxError(503, "all_models_failed", why.length ? `${NONE[what]}: ${[...new Set(why)].join("; ")}` : `no ${ROUTE[what]} model is set up: run deploy/lab-${what === "portrait" ? "personalive" : "polylayout"}.sh on the Mac`);
}

function jobOf(tenant: Tenant, what: LabWhat, id: string): { row: JobRow; base: string; headers: Record<string, string> } {
  const row = id.startsWith(PREFIX[what]) ? db.prepare("SELECT * FROM lab_jobs WHERE id = ? AND tenant_id = ? AND what = ?").get(id, tenant.id, what) as JobRow | undefined : undefined;
  if (!row) throw new MuxError(404, "not_found", `no such ${what} job (or it expired: results are kept 1 hour)`);
  const m = getModel(row.model_id);
  if (!m) throw new MuxError(404, "not_found", `the model that ran this job (${row.model_id}) is gone`);
  const up = upstreamFor(m);
  return { row, base: up.baseUrl, headers: up.headers };
}

/** GET /v1/lab/<what>/{id}: the job as the lab server says, under mux's id. */
export async function labStatus(tenant: Tenant, what: LabWhat, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, what, id);
  const res = await ask(`${base}/lab/${what}/${encodeURIComponent(row.upstream_id)}`, { headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id, model: ROUTE[what] };
}

/** GET /v1/lab/<what>/{id}/<file>: a finished job's file, as it came (with the query its file takes). */
export async function labFile(tenant: Tenant, what: LabWhat, id: string, file: string, query: Record<string, unknown>, signal?: AbortSignal): Promise<{ type: string; body: Buffer }> {
  const keys = LAB_FILES[what][file];
  if (!keys) throw new MuxError(404, "not_found", `a ${what} job has no ${file}`);
  const { row, base, headers } = jobOf(tenant, what, id);
  const q = new URLSearchParams();
  for (const k of keys) if (typeof query[k] === "string" || typeof query[k] === "number") q.set(k, String(query[k]));
  const qs = q.toString() ? `?${q}` : "";
  const res = await ask(`${base}/lab/${what}/${encodeURIComponent(row.upstream_id)}/${file}${qs}`, { headers }, signal, 300_000);
  if (!res.ok) return failed(res);
  return { type: res.headers.get("content-type") ?? "application/octet-stream", body: Buffer.from(await res.arrayBuffer()) };
}

/** POST /v1/lab/<what>/{id}/cancel. */
export async function labCancel(tenant: Tenant, what: LabWhat, id: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const { row, base, headers } = jobOf(tenant, what, id);
  const res = await ask(`${base}/lab/${what}/${encodeURIComponent(row.upstream_id)}/cancel`, { method: "POST", headers }, signal, 15_000);
  if (!res.ok) return failed(res);
  return { ...((await res.json()) as Record<string, unknown>), id };
}

/** GET /v1/lab: what the Lab can do for this tenant now, each with the reason when it can't. */
export function labInfo(tenant: Tenant): Record<string, unknown> {
  const one = (what: LabWhat) => {
    const name = ROUTE[what];
    const r = getRoute(name);
    let available = false, why: string | undefined;
    if (!r || r.kind !== "lab" || !r.candidates.length) why = `the Mac has no ${name} yet (deploy/lab-${what === "portrait" ? "personalive" : "polylayout"}.sh)`;
    else if (!mayUse(tenant, name, routeOptIn(r))) why = `this key may not use ${name}: the tenant needs +${name}`;
    else {
      try { decide(tenant, name, "lab", null); available = true; } catch (e) { why = (e as Error).message; }
    }
    return { available, ...(why ? { why } : {}), model: name };
  };
  return {
    object: "lab",
    polylayout: { ...one("polylayout"), photos: [3, 30] },
    portrait: { ...one("portrait"), max_seconds: 10, sizes: ["512x512"], fps: [12, 30], live: { ...PORTRAIT_LIVE } },
  };
}
