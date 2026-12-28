import { getModel, getRoute } from "../models.js";
import { passThrough } from "./audio.js";
import { MuxError, toMuxError } from "./errors.js";
import type { Ctx } from "./metering.js";

/**
 * Faces (docs/faces.md): how alike the faces in some pictures are to a reference face, and how old they look, for
 * Thread's Train a LoRA workflow (its Pick node). POST /v1/faces/compare {reference: [1–3], candidates: [1–64],
 * min_face_px?} and POST /v1/faces/analyze {images: [1–64]} or {image}, on the route `faces` (kind `faces`), answered by
 * the faces server on the Mac (server/faces/faces_server.py, :8355, InsightFace buffalo_l). Opt-in: a tenant must name
 * `+faces` (the model is `caps.optIn`). On the Railway gateway the route names the node's model
 * (`mac-studio/faces-buffalo-l`) and the call is passed on as the gateway's tenant there.
 *
 * The rules, held here as well as on the Mac: only the pictures in the request are compared (there is no gallery and
 * nothing is identified against anything); the pictures are never logged or kept; the answer that goes back is rebuilt
 * from a list of allowed fields, so an embedding can never leave mux even if a server sent one.
 */
export const FACES_MAX_REFERENCE = 3;
export const FACES_MAX_CANDIDATES = 64;
export const FACES_MAX_IMAGE_BYTES = 20 * 1024 * 1024;
/** The JSON body: up to 67 pictures as base64; Thread sends them at ~1–2 MB each. */
export const FACES_BODY_LIMIT = 160 * 1024 * 1024;

export type FacesOp = "compare" | "analyze";

/** A `model` that names a route or model of kind faces is used as it is (a node is asked for its model by name); else `faces`. */
export function facesName(model: unknown): string {
  const asked = typeof model === "string" ? model.trim().replace(/^mux\//, "") : "";
  if (asked && (getRoute(asked)?.kind === "faces" || getModel(asked)?.kind === "faces")) return asked;
  const route = getRoute("faces");
  if (!route || route.kind !== "faces" || !route.candidates.length) throw new MuxError(503, "faces_unavailable", "this mux has no faces route yet (deploy/faces.sh on the Mac)");
  return "faces";
}

const decodedSize = (b64: string) => Math.floor((b64.length * 3) / 4);
const stripData = (s: string) => (s.startsWith("data:") ? s.slice(s.indexOf(",") + 1) : s);

function pictures(v: unknown, what: string, lo: number, hi: number): string[] {
  if (!Array.isArray(v) || v.length < lo || v.length > hi) throw new MuxError(400, "invalid_request", `${what} must be a list of ${lo} to ${hi} base64 pictures`);
  return v.map((x, i) => {
    if (typeof x !== "string" || !x) throw new MuxError(400, "invalid_request", `${what}[${i}] must be a base64 picture`);
    const b = stripData(x);
    if (decodedSize(b) > FACES_MAX_IMAGE_BYTES) throw new MuxError(413, "image_too_large", `${what}[${i}] is over ${FACES_MAX_IMAGE_BYTES / 1024 / 1024} MB`);
    return b;
  });
}

/** Only what the faces server reads goes on: the pictures and min_face_px, nothing else the caller sent. */
export function facesBody(op: FacesOp, body: unknown): Record<string, unknown> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new MuxError(400, "invalid_request", "the body must be a JSON object");
  const b = body as Record<string, unknown>;
  const min = b.min_face_px;
  if (min !== undefined && (typeof min !== "number" || !Number.isFinite(min) || min < 16 || min > 2048)) throw new MuxError(400, "invalid_request", "min_face_px must be a number of pixels from 16 to 2048");
  const extra = min === undefined ? {} : { min_face_px: min };
  if (op === "compare") return { reference: pictures(b.reference, "reference", 1, FACES_MAX_REFERENCE), candidates: pictures(b.candidates, "candidates", 1, FACES_MAX_CANDIDATES), ...extra };
  const images = b.images !== undefined ? b.images : b.image !== undefined ? [b.image] : undefined;
  return { images: pictures(images, "images", 1, FACES_MAX_CANDIDATES), ...extra };
}

// ── the answer, rebuilt from allowed fields only ──────────────────────────────────────────────────────────────────

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const bool = (v: unknown) => (typeof v === "boolean" ? v : null);
const word = (v: unknown, ok: string[]) => (typeof v === "string" && ok.includes(v) ? v : null);
const box = (v: unknown) => (Array.isArray(v) && v.length === 4 && v.every((x) => typeof x === "number") ? (v as number[]).map(Math.round) : null);
const CONF = ["high", "medium", "low"];
const ERRORS = ["no_face", "face_too_small", "image_unreadable"];
const quality = (v: unknown) => {
  if (!v || typeof v !== "object") return null;
  const q = v as Record<string, unknown>;
  return { det_score: num(q.det_score), blur: num(q.blur), sharp: bool(q.sharp) };
};
const ageOf = (o: Record<string, unknown>) => ({
  est_age: num(o.est_age), age_confidence: word(o.age_confidence, CONF),
  // unknown is suspect: a field missing or odd never reads as "old enough"
  under_age_suspected: o.under_age_suspected === false ? false : true,
});
const errorOf = (o: Record<string, unknown>) => { const e = word(o.error, ERRORS); return e ? { error: e } : {}; };
const stats = (v: unknown) => { const s = (v ?? {}) as Record<string, unknown>; return { images: num(s.images), faces: num(s.faces), ms: num(s.ms), ms_per_face: num(s.ms_per_face) }; };
/** The per-feature measurements: only these names, only numbers (% differences from the reference), never landmarks. */
export const FACE_FEATURES = ["face_width", "jaw_width", "face_length", "nose_length", "nose_width", "mouth_width", "lip_thickness", "eye_size", "eye_opening", "brow_height", "brow_arch"] as const;
const features = (v: unknown) => {
  if (!v || typeof v !== "object") return null;
  const f = v as Record<string, unknown>;
  const d = f.diff_pct && typeof f.diff_pct === "object" ? (f.diff_pct as Record<string, unknown>) : null;
  const comparable = f.comparable === true && !!d;
  return { yaw: num(f.yaw), turned: bool(f.turned), comparable, diff_pct: comparable ? Object.fromEntries(FACE_FEATURES.map((k) => [k, num(d![k])])) : null };
};
const MODEL_NAMES = ["arcface-r50-webface600k", "adaface-ir101-webface12m", "1k3d68"];
const models = (v: unknown) => {
  const m = (v ?? {}) as Record<string, unknown>;
  return { score: word(m.score, MODEL_NAMES), adaface: word(m.adaface, MODEL_NAMES), features: word(m.features, MODEL_NAMES) };
};
const rows = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is Record<string, unknown> => !!x && typeof x === "object") : []);

export function cleanFaces(op: FacesOp, raw: unknown): Record<string, unknown> {
  const j = (raw ?? {}) as Record<string, unknown>;
  const head = { object: `faces.${op}`, model: typeof j.model === "string" ? j.model.slice(0, 80) : null, min_face_px: num(j.min_face_px) };
  if (op === "analyze") {
    return { ...head, stats: stats(j.stats), images: rows(j.images).map((p, i) => ({
      index: num(p.index) ?? i, faces_found: num(p.faces_found) ?? 0, ...errorOf(p),
      faces: rows(p.faces).map((f) => ({ box: box(f.box), face_px: num(f.face_px), ...ageOf(f), quality: quality(f.quality) })),
    })) };
  }
  const r = (j.reference ?? {}) as Record<string, unknown>;
  const rf = r.features && typeof r.features === "object" ? { turned: bool((r.features as Record<string, unknown>).turned) } : null;
  return {
    ...head, models: models(j.models), stats: stats(j.stats),
    reference: {
      images: num(r.images), used: num(r.used), consistency: num(r.consistency), adaface_consistency: num(r.adaface_consistency), features: rf,
      under_age_suspected: r.under_age_suspected === false ? false : true,
      faces: rows(r.faces).map((f) => ({ faces_found: num(f.faces_found) ?? 0, ...errorOf(f), best_face_box: box(f.best_face_box), face_px: num(f.face_px), score: num(f.score), adaface: num(f.adaface), yaw: num(f.yaw), turned: bool(f.turned), ...ageOf(f), quality: quality(f.quality) })),
    },
    candidates: rows(j.candidates).map((c, i) => ({
      index: num(c.index) ?? i, faces_found: num(c.faces_found) ?? 0, score: num(c.score), adaface: num(c.adaface), features: features(c.features), best_face_box: box(c.best_face_box), face_px: num(c.face_px),
      ...ageOf(c), quality: quality(c.quality), ...(c.other_face_under_age === true ? { other_face_under_age: true } : {}), ...errorOf(c),
    })),
  };
}

/** The call: checked, passed to the route's model, the answer rebuilt. A tenant without `+faces` hears faces_not_enabled. */
export async function runFaces(ctx: Ctx, op: FacesOp, body: unknown, signal: AbortSignal): Promise<Record<string, unknown>> {
  const out = facesBody(op, body);
  const requested = facesName((body as { model?: unknown }).model);
  let res: Response;
  try {
    res = await passThrough(ctx, "faces", `faces/${op}`, true, requested, Buffer.from(JSON.stringify(out)), "application/json", signal);
  } catch (e) {
    const err = toMuxError(e);
    if (err.type === "permission_denied") throw new MuxError(403, "faces_not_enabled", "this key may not use faces: the tenant must be given +faces (deploy/faces.sh --railway)");
    // The server's own word on a bad request (no_reference_face, invalid_request_error) keeps its type and sentence
    if (err.type === "upstream_error") {
      try {
        const up = (JSON.parse(err.message) as { error?: { type?: string; message?: string } }).error;
        if (up?.type) throw new MuxError(err.status, up.type === "invalid_request_error" ? "invalid_request" : up.type.slice(0, 40), String(up.message ?? "").slice(0, 300));
      } catch (x) { if (x instanceof MuxError) throw x; }
    }
    throw err;
  }
  return cleanFaces(op, await res.json());
}
