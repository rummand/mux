import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { closeSync, copyFileSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { config } from "./config.js";
import { db, event, json, now, settings } from "./db.js";
import { getModel, getRoute, routeOptIn, type Model } from "./models.js";
import { freeMemoryGb, laneView, ROOT } from "./ops.js";
import { addTrained, getLora, LORA_FAMILIES, screen, type Lora, type LoraCaller, type LoraFamily } from "./loras.js";
import { ensureInternal, StorageWait } from "./storage.js";
import { MuxError } from "./router/errors.js";
import { acquire, release, roomForTraining } from "./runtime/manager.js";
import { mayUse, type Tenant } from "./tenants.js";

/**
 * LoRA training on the Mac (docs/lora-training.md, the contract with Thread). A tenant sends 10–60 pictures; this
 * module checks them, writes them to the job's folder, captions the ones without a caption (mux's own `vision` route,
 * a model on this machine only), and runs the trainer (`server/loras/train_lora.py` in its own venv: mflux 0.24.0's
 * training over FLUX.2 klein 4B) as a process group of its own, one training at a time, holding the gpu lane
 * (gpu-hold.ts). The trainer writes `progress.jsonl` in the job's folder; this module reads it again on every tick, so
 * a restart of mux picks a running training up where it is. The finished file goes into the LoRA library as the
 * caller's own (loras.ts addTrained). No picture, caption or prompt is ever logged.
 */

/** Where a base's weights are and which mux id cold storage knows them by (its folders, `PUT /storage/folders`). */
export interface Weights { mflux_model: string; model_id: string; path: () => string }
export interface TrainBase {
  id: string; name: string; family: LoraFamily; routes: string[]; licence: string; trainer: string;
  /** "distilled": the 4-step model mux serves (the first base, 2026-12-27); "base": BFL's undistilled Base, which BFL
   *  and mflux recommend for LoRAs (docs/lora-training.md *Base*) and whose LoRA is used on the distilled model */
  kind: "distilled" | "base";
  mflux_model: string; model_id: string; model_path: () => string;
  /** mflux's `quantize` while training (null: the weights as they are, bf16 for a Base) */
  quantize: number | null;
  /** the model the LoRA is served on: its samples at 4 steps are made with it (for a distilled base, the base itself) */
  serve: Weights;
  defaults: { steps: number; rank: number; learning_rate: number; resolution: number; sample_every: number; checkpoint_every: number; sample_steps: number; sample_guidance: number };
  seconds_per_step: number | null; need_gb: number;
}
const MODELS = () => join(config.home, "models");
const KLEIN_4B_Q4: Weights = { mflux_model: "flux2-klein-4b", model_id: "flux2-klein-4b-q4", path: () => process.env.MUX_LORA_TRAIN_FLUX2_PATH ?? join(MODELS(), "flux2-klein-4b-mflux-q4") };
const KLEIN_9B_Q8: Weights = { mflux_model: "flux2-klein-9b", model_id: "flux2-klein-9b-q8", path: () => process.env.MUX_LORA_TRAIN_FLUX2_9B_SERVE_PATH ?? join(MODELS(), "flux2-klein-9b-mflux-q8") };
const BASE_DEFAULTS = { steps: 2000, rank: 32, learning_rate: 1e-4, resolution: 1024, sample_every: 250, checkpoint_every: 250, sample_steps: 50, sample_guidance: 4 };
export const TRAIN_BASES: TrainBase[] = [{
  id: "flux2-klein-4b", name: "FLUX.2 [klein] 4B (distilled, 4-bit)", family: "flux2", routes: ["image", "image-edit"], licence: "Apache-2.0", trainer: "mflux 0.24.0 (MIT)",
  kind: "distilled", mflux_model: "flux2-klein-4b", model_id: KLEIN_4B_Q4.model_id, model_path: KLEIN_4B_Q4.path, quantize: null, serve: KLEIN_4B_Q4,
  defaults: { steps: 1200, rank: 16, learning_rate: 1e-4, resolution: 768, sample_every: 200, checkpoint_every: 200, sample_steps: 4, sample_guidance: 1 },
  seconds_per_step: null, need_gb: Number(process.env.MUX_LORA_TRAIN_MIN_FREE_GB) || 24,
}, {
  id: "flux2-klein-base-4b", name: "FLUX.2 [klein] Base 4B", family: "flux2", routes: ["image", "image-edit"], licence: "Apache-2.0", trainer: "mflux 0.24.0 (MIT)",
  kind: "base", mflux_model: "flux2-klein-base-4b", model_id: "flux2-klein-base-4b",
  model_path: () => process.env.MUX_LORA_TRAIN_BASE_4B_PATH ?? join(MODELS(), "flux-2-klein-base-4b-mflux-bf16"), quantize: null, serve: KLEIN_4B_Q4,
  defaults: BASE_DEFAULTS, seconds_per_step: null, need_gb: Number(process.env.MUX_LORA_TRAIN_BASE_4B_MIN_FREE_GB) || 36,
}, {
  id: "flux2-klein-base-9b", name: "FLUX.2 [klein] Base 9B", family: "flux2-9b", routes: ["image-9b", "image-edit-9b"],
  licence: "FLUX Non-Commercial License v2.1 (non-commercial use only; allowed: we are research, docs/lora-training.md)", trainer: "mflux 0.24.0 (MIT)",
  kind: "base", mflux_model: "flux2-klein-base-9b", model_id: "flux2-klein-base-9b",
  model_path: () => process.env.MUX_LORA_TRAIN_BASE_9B_PATH ?? join(MODELS(), "flux-2-klein-base-9b-mflux-bf16"), quantize: null, serve: KLEIN_9B_Q8,
  defaults: BASE_DEFAULTS, seconds_per_step: null, need_gb: Number(process.env.MUX_LORA_TRAIN_BASE_9B_MIN_FREE_GB) || 64,
}];
const NOT_YET: Record<string, string> = {
  "qwen-image": "mflux 0.24.0 has no Qwen-Image trainer, and mux's Qwen-Image route takes no LoRAs yet",
  "qwen-image-2.1": "mflux 0.24.0 has no Qwen-Image trainer, and mux's Qwen-Image route takes no LoRAs yet",
  "flux3-image-klein": "mflux 0.24.0 has no FLUX 3 trainer",
};

export const TRAINING_ROUTE = "lora-training";
export const LIMITS = { minImages: 10, maxImages: 60, maxImageBytes: 10 * 1024 * 1024, minSide: 512, maxBody: 400 * 1024 * 1024, perTenant: 5, total: 20, keepDays: 7, maxSteps: 6000 };
/** The longest side pictures are trained at: 1024 is the Base default (BFL: ≥ 1024 for a likeness); 1280 and 1536 cost memory and time. */
export const RESOLUTIONS = [512, 768, 1024, 1280, 1536];
export const trainHome = () => join(config.home, "lora-training");

type Status = "queued" | "checking" | "captioning" | "training" | "registering" | "succeeded" | "failed" | "cancelled";
const RUNNING: Status[] = ["checking", "captioning", "training", "registering"];
const ENDED: Status[] = ["succeeded", "failed", "cancelled"];

db.exec(`CREATE TABLE IF NOT EXISTS lora_trainings (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, shown_as TEXT NOT NULL, tenant_id TEXT NOT NULL, name TEXT NOT NULL, base TEXT NOT NULL,
  trigger_word TEXT NOT NULL, subject TEXT NOT NULL, params TEXT NOT NULL, status TEXT NOT NULL, step INTEGER NOT NULL DEFAULT 0,
  steps INTEGER NOT NULL, images INTEGER NOT NULL, captions TEXT NOT NULL DEFAULT '{}', lora_id TEXT, error TEXT, pid INTEGER,
  waiting_for TEXT, created_at INTEGER NOT NULL, started_at INTEGER, ended_at INTEGER, training_started_at INTEGER)`);
// The checkpoints picked into the library: {"<step>": "<lora id>"} (added 2026-12-28)
try { db.exec("ALTER TABLE lora_trainings ADD COLUMN checkpoint_loras TEXT NOT NULL DEFAULT '{}'"); } catch { /* there already */ }

interface Row {
  id: string; owner: string; shown_as: string; tenant_id: string; name: string; base: string; trigger_word: string; subject: string; params: string;
  status: Status; step: number; steps: number; images: number; captions: string; lora_id: string | null; error: string | null; pid: number | null;
  waiting_for: string | null; created_at: number; started_at: number | null; ended_at: number | null; training_started_at: number | null;
  checkpoint_loras: string;
}
interface Params {
  rank: number; learning_rate: number; resolution: number; sample_every: number; sample_prompts: string[]; default_scale: number;
  // since 2026-12-28 (older rows lack them: the base's defaults stand in)
  checkpoint_every?: number; sample_steps?: number; sample_guidance?: number;
}
type PublicParams = { rank: number; learning_rate: number; resolution: number; sample_every: number; checkpoint_every: number; sample_steps: number; sample_guidance: number };
/** A sample picture: on the Base (`model: "base"`, sample_steps, CFG sample_guidance) or on the distilled model mux
 *  serves the LoRA on (`"distilled"`, 4 steps, no CFG); the same seed for a prompt at every step, so steps compare. */
export interface Sample { step: number; index: number; prompt: string; model: "base" | "distilled"; steps: number; guidance: number; seed: number; url: string }
type Subject = { type: "fictional" | "style" | "object" } | { type: "consent"; consent_id: string };

export interface Training {
  id: string; object: "lora.training"; name: string; base: string; family: string; trigger: string; subject: Subject; status: Status;
  queue_position: number | null; waiting_for: string | null; step: number; steps: number; progress: number; images: number;
  params: PublicParams; captions: { given: number; auto: number; trigger_only: number };
  loss: { step: number; loss: number }[]; samples: Sample[];
  /** every checkpoint kept (each `checkpoint_every` steps, and the last): pick one with POST …/checkpoints/{step} */
  checkpoints: { step: number; size_bytes: number; lora_id: string | null; final: boolean }[];
  eta_s: number | null;
  lora_id: string | null; lora: Lora | null; error: { type: string; message: string } | null;
  created_at: number; started_at: number | null; ended_at: number | null;
}

const dirOf = (id: string) => join(trainHome(), id);
const rowOf = (id: string) => db.prepare("SELECT * FROM lora_trainings WHERE id = ?").get(id) as Row | undefined;
const set = (id: string, f: Partial<Row>) => {
  const keys = Object.keys(f);
  if (keys.length) db.prepare(`UPDATE lora_trainings SET ${keys.map((k) => `${k} = @${k}`).join(", ")} WHERE id = @id`).run({ ...f, id });
};
const fail = (id: string, type: string, message: string) => {
  set(id, { status: "failed", error: JSON.stringify({ type, message }), ended_at: now(), waiting_for: null });
  cleanData(id);
  event("warn", "lora-training", `${id} failed: ${type}`);   // the type only: a message may name a picture's index, never its content
};
const cleanData = (id: string) => rmSync(join(dirOf(id), "data"), { recursive: true, force: true });

// ── The trainer's progress file (one JSON object a line) ────────────────────────────────────────────────────────

interface Progress {
  stage?: string; step: number; steps?: number; loss: { step: number; loss: number }[];
  samples: { step: number; index: number; file: string; model: "base" | "distilled"; steps: number; guidance: number; seed: number }[];
  checkpoints: { step: number; file: string; bytes: number }[];
  fail?: { type: string; message: string }; done?: string; checked?: boolean;
}
/** s000250-b0.jpg (on the Base), s000250-d0.jpg (on the distilled model), s000200-0.jpg (before 2026-12-28: distilled) */
const SAMPLE_FILE = /^s\d{6}-[bd]?\d\.jpg$/;
const CHECKPOINT_FILE = /^ckpt-s\d{6}\.safetensors$/;
export function readProgress(id: string): Progress {
  const p: Progress = { step: 0, loss: [], samples: [], checkpoints: [] };
  let text = "";
  try { text = readFileSync(join(dirOf(id), "progress.jsonl"), "utf8"); } catch { return p; }
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    let o: Record<string, unknown>;
    try { o = JSON.parse(line); } catch { continue; }   // a line still being written
    if (o.t === "stage" && typeof o.stage === "string") p.stage = o.stage;
    else if (o.t === "checked") p.checked = true;
    else if (o.t === "step" && typeof o.step === "number") {
      p.step = o.step; if (typeof o.steps === "number") p.steps = o.steps;
      if (typeof o.loss === "number" && Number.isFinite(o.loss)) p.loss.push({ step: o.step, loss: Math.round(o.loss * 10000) / 10000 });
    } else if (o.t === "sample" && typeof o.step === "number" && typeof o.file === "string" && SAMPLE_FILE.test(o.file)) {
      const model = o.model === "base" ? "base" : "distilled";
      p.samples.push({ step: o.step, index: Number(o.index) || 0, file: o.file, model, steps: Number(o.steps) || 4, guidance: Number(o.guidance) || 1, seed: Number(o.seed) || 0 });
    } else if (o.t === "checkpoint" && typeof o.step === "number" && typeof o.file === "string" && CHECKPOINT_FILE.test(o.file)) {
      p.checkpoints = p.checkpoints.filter((c) => c.step !== o.step);
      p.checkpoints.push({ step: o.step, file: o.file, bytes: Number(o.bytes) || 0 });
    }
    else if (o.t === "fail") p.fail = { type: String(o.type ?? "training_failed").slice(0, 40), message: String(o.message ?? "").slice(0, 300) };
    else if (o.t === "done" && typeof o.lora === "string") p.done = o.lora;
  }
  p.loss = p.loss.slice(-300);
  return p;
}

const publicParams = (p: Params, b: TrainBase | undefined): PublicParams => {
  const d = b?.defaults ?? TRAIN_BASES[0].defaults;
  return { rank: p.rank, learning_rate: p.learning_rate, resolution: p.resolution, sample_every: p.sample_every, checkpoint_every: p.checkpoint_every ?? p.sample_every ?? d.checkpoint_every,
    sample_steps: p.sample_steps ?? d.sample_steps, sample_guidance: p.sample_guidance ?? d.sample_guidance };
};

function toTraining(r: Row, c: LoraCaller | null): Training {
  const params = json<Params>(r.params, {} as Params);
  const subject = json<Subject>(r.subject, { type: "fictional" });
  const p = readProgress(r.id);
  const queued = r.status === "queued" ? (db.prepare("SELECT id FROM lora_trainings WHERE status = 'queued' ORDER BY created_at").all() as { id: string }[]).findIndex((x) => x.id === r.id) : -1;
  const step = Math.max(r.step, p.step);
  // progress: checking and captioning the first 5 %, training to 95 %, registering the rest
  const progress = r.status === "succeeded" ? 1 : r.status === "registering" ? 0.97 : r.status === "training" ? 0.05 + 0.9 * Math.min(1, step / Math.max(1, r.steps))
    : r.status === "checking" || r.status === "captioning" ? 0.02 : ENDED.includes(r.status) ? Math.min(1, step / Math.max(1, r.steps)) : 0;
  let eta: number | null = null;
  if (r.status === "training" && r.training_started_at && step > 5) eta = Math.round(((now() - r.training_started_at) / 1000 / step) * (r.steps - step));
  const prompts = params.sample_prompts ?? [];
  let lora: Lora | null = null;
  if (r.lora_id && c) lora = getLora(c, r.lora_id);
  const base = TRAIN_BASES.find((b) => b.id === r.base);
  const picked = json<Record<string, string>>(r.checkpoint_loras ?? "{}", {});
  const checkpoints = p.checkpoints.map((k) => ({ step: k.step, size_bytes: k.bytes, lora_id: picked[String(k.step)] ?? null, final: false }));
  if (r.lora_id && r.status === "succeeded") {
    const last = checkpoints.find((k) => k.step === step);
    if (last) { last.lora_id = r.lora_id; last.final = true; }
    else checkpoints.push({ step, size_bytes: lora?.size_bytes ?? 0, lora_id: r.lora_id, final: true });
  }
  checkpoints.sort((a, b) => a.step - b.step);
  return {
    id: r.id, object: "lora.training", name: r.name, base: r.base, family: base?.family ?? "", trigger: r.trigger_word, subject,
    status: r.status, queue_position: queued >= 0 ? queued : null, waiting_for: r.status === "queued" ? r.waiting_for : null,
    step, steps: r.steps, progress: Math.round(progress * 1000) / 1000, images: r.images,
    params: publicParams(params, base),
    captions: json(r.captions, { given: 0, auto: 0, trigger_only: 0 }), loss: p.loss,
    samples: p.samples.map((s) => ({ step: s.step, index: s.index, prompt: prompts[s.index] ?? "", model: s.model, steps: s.steps, guidance: s.guidance, seed: s.seed, url: `/v1/loras/trainings/${r.id}/samples/${s.file}` })),
    checkpoints, eta_s: eta, lora_id: r.lora_id, lora, error: r.error ? json(r.error, null) : null, created_at: r.created_at, started_at: r.started_at, ended_at: r.ended_at,
  };
}

// ── Who may train, and whose a training is ──────────────────────────────────────────────────────────────────────

const routeOpen = (t: Pick<Tenant, "allowed"> | null, name: string) => { const r = getRoute(name); return mayUse(t, name, r ? routeOptIn(r) : false); };
export function mayTrain(t: Pick<Tenant, "allowed"> | null, base?: TrainBase): boolean {
  return mayUse(t, TRAINING_ROUTE, false) && (!base || routeOpen(t, base.routes[0]));
}
const mine = (r: Row | undefined, c: LoraCaller): r is Row => !!r && (c.admin || r.owner === c.owner);

export const listTrainings = (c: LoraCaller): Training[] =>
  (db.prepare("SELECT * FROM lora_trainings ORDER BY created_at DESC LIMIT 200").all() as Row[]).filter((r) => mine(r, c)).map((r) => toTraining(r, c));
export function getTraining(c: LoraCaller, id: string): Training {
  const r = rowOf(id);
  if (!mine(r, c)) throw new MuxError(404, "training_not_found", `no training ${id} for this key`);
  return toTraining(r, c);
}
export function samplePath(c: LoraCaller, id: string, file: string): string {
  const r = rowOf(id);
  if (!mine(r, c) || !SAMPLE_FILE.test(file)) throw new MuxError(404, "training_not_found", "no such sample");
  const p = join(dirOf(id), "samples", file);
  if (!existsSync(p)) throw new MuxError(404, "training_not_found", "no such sample");
  return p;
}
/** On the Mac: are the weights here (internal disk or the cold-storage drive)? A base with none can be asked for and fails
 *  with trainer_unavailable; `weights` says so first. */
const where = (p: string) => (existsSync(p) ? "internal" : existsSync(join(settings().coldStorageDir, basename(p))) ? "external" : "missing");
export const bases = () => TRAIN_BASES.map(({ id, name, family, routes, licence, trainer, kind, defaults, seconds_per_step, model_path, serve }) => ({
  id, name, family, routes, kind, licence, trainer, defaults, seconds_per_step,
  serves_on: serve.model_id, weights: config.role === "gateway" ? null : { base: where(model_path()), serve: where(serve.path()) },
}));

// ── Pictures: the kind and size read from the bytes ─────────────────────────────────────────────────────────────

export function imageInfo(b: Buffer): { type: "png" | "jpeg" | "webp"; width: number; height: number } | null {
  if (b.length > 24 && b.readUInt32BE(0) === 0x89504e47 && b.toString("ascii", 12, 16) === "IHDR") return { type: "png", width: b.readUInt32BE(16), height: b.readUInt32BE(20) };
  if (b.length > 4 && b[0] === 0xff && b[1] === 0xd8) {
    let i = 2;
    while (i + 9 < b.length) {
      if (b[i] !== 0xff) { i++; continue; }
      const m = b[i + 1];
      if (m === 0xd8 || m === 0x01 || (m >= 0xd0 && m <= 0xd7)) { i += 2; continue; }
      const len = b.readUInt16BE(i + 2);
      if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc) return { type: "jpeg", height: b.readUInt16BE(i + 5), width: b.readUInt16BE(i + 7) };
      i += 2 + len;
    }
    return null;
  }
  if (b.length > 30 && b.toString("ascii", 0, 4) === "RIFF" && b.toString("ascii", 8, 12) === "WEBP") {
    const k = b.toString("ascii", 12, 16);
    if (k === "VP8 ") return { type: "webp", width: b.readUInt16LE(26) & 0x3fff, height: b.readUInt16LE(28) & 0x3fff };
    if (k === "VP8L") { const v = b.readUInt32LE(21); return { type: "webp", width: (v & 0x3fff) + 1, height: ((v >> 14) & 0x3fff) + 1 }; }
    if (k === "VP8X") return { type: "webp", width: 1 + b.readUIntLE(24, 3), height: 1 + b.readUIntLE(27, 3) };
  }
  return null;
}

// ── POST /v1/loras/trainings ────────────────────────────────────────────────────────────────────────────────────

const bad = (type: string, msg: string, status = 400) => new MuxError(status, type, msg);
function num(v: unknown, lo: number, hi: number, dflt: number, what: string, int = false): number {
  if (v === undefined || v === null) return dflt;
  const n = typeof v === "string" ? Number(v) : v;
  if (typeof n !== "number" || !Number.isFinite(n) || n < lo || n > hi || (int && !Number.isInteger(n))) throw bad("invalid_request", `${what} must be ${int ? "a whole number" : "a number"} from ${lo} to ${hi}`);
  return n;
}

export interface TrainingInput { tenant: Pick<Tenant, "id" | "allowed">; caller: LoraCaller; body: Record<string, unknown> }

export function createTraining({ tenant, caller, body }: TrainingInput): Training {
  const baseId = typeof body.base === "string" ? body.base.trim() : "";
  const base = TRAIN_BASES.find((b) => b.id === baseId);
  if (!base) throw bad("base_unsupported", `${baseId ? `${baseId} cannot be trained${NOT_YET[baseId] ? ` (${NOT_YET[baseId]})` : ""}` : "base is required"}; trainable: ${TRAIN_BASES.map((b) => b.id).join(", ")}`);
  if (!getRoute(base.routes[0])) throw bad("base_unsupported", `${base.id} trains LoRAs for the route ${base.routes[0]}, which this mux does not serve yet (./deploy/images.sh)`);
  if (!caller.admin && !mayTrain(tenant, base)) throw bad("route_not_allowed", `this key may not train LoRAs on ${base.id} (it needs ${TRAINING_ROUTE} and ${base.routes[0]})`, 403);

  const name = typeof body.name === "string" ? body.name.trim() : "";
  if (name.length < 1 || name.length > 80) throw bad("invalid_request", "name: 1–80 characters");
  const trigger = typeof body.trigger === "string" ? body.trigger.trim().replace(/\s+/g, " ") : "";
  if (trigger.length < 2 || trigger.length > 60 || /[\n\r,]/.test(trigger)) throw bad("invalid_request", "trigger: 2–60 characters, one line, no commas");

  // Subject: required. A real person only with the tenant's consent record
  let subject: Subject;
  const s = body.subject;
  if (s === "fictional" || s === "style" || s === "object") subject = { type: s };
  else if (s && typeof s === "object" && typeof (s as { consent_id?: unknown }).consent_id === "string" && /^[\w.:-]{1,128}$/.test((s as { consent_id: string }).consent_id)) subject = { type: "consent", consent_id: (s as { consent_id: string }).consent_id };
  else throw bad("consent_required", 'subject is required: "fictional" (an invented person), "style", "object", or {"consent_id": "…"} for a real person who consented');

  const images = body.images;
  if (!Array.isArray(images)) throw bad("invalid_request", "images: an array of {b64, caption?}");
  if (images.length < LIMITS.minImages) throw bad("too_few_images", `at least ${LIMITS.minImages} pictures (got ${images.length})`);
  if (images.length > LIMITS.maxImages) throw bad("too_many_images", `at most ${LIMITS.maxImages} pictures (got ${images.length})`);

  const steps = num(body.steps, 200, LIMITS.maxSteps, base.defaults.steps, "steps", true);
  const checkpointEvery = num(body.checkpoint_every, 50, 1000, base.defaults.checkpoint_every, "checkpoint_every", true);
  const params: Params = {
    rank: num(body.rank, 4, 64, base.defaults.rank, "rank", true),
    learning_rate: num(body.learning_rate, 1e-5, 1e-3, base.defaults.learning_rate, "learning_rate"),
    resolution: num(body.resolution, 512, 1536, base.defaults.resolution, "resolution", true),
    // samples by default at every checkpoint (their LoRA is that checkpoint's)
    sample_every: num(body.sample_every, 50, 1000, body.checkpoint_every !== undefined ? checkpointEvery : base.defaults.sample_every, "sample_every", true),
    checkpoint_every: checkpointEvery,
    // the Base's own samples: 50 steps at CFG 4 (BFL); a distilled base makes only its 4-step ones
    sample_steps: base.kind === "base" ? num(body.sample_steps, 10, 60, base.defaults.sample_steps, "sample_steps", true) : 4,
    sample_guidance: base.kind === "base" ? num(body.sample_guidance, 1, 10, base.defaults.sample_guidance, "sample_guidance") : 1,
    sample_prompts: [],
    default_scale: num(body.default_scale, 0, 2, 1, "default_scale"),
  };
  if (!RESOLUTIONS.includes(params.resolution)) throw bad("invalid_request", `resolution: ${RESOLUTIONS.join(", ")}`);
  const sp = body.sample_prompts;
  if (sp !== undefined && (!Array.isArray(sp) || sp.length > 4 || sp.some((p) => typeof p !== "string" || !p.trim() || p.length > 500))) throw bad("invalid_request", "sample_prompts: at most 4 strings of at most 500 characters");
  params.sample_prompts = (sp as string[] | undefined)?.map((p) => p.trim()) ?? (subject.type === "style"
    ? [`a quiet street at dusk, ${trigger}`, `a portrait of an old fisherman, ${trigger}`]
    : [`a photograph of ${trigger}, three-quarter portrait, soft window light`, `a full-length photograph of ${trigger} walking in a meadow at golden hour`]);
  const autoCaption = body.auto_caption === undefined ? true : body.auto_caption === true;

  // Decode and check every picture before anything is written; the captions with them
  const decoded: { data: Buffer; ext: string; caption: string | null }[] = [];
  for (const [i, im] of images.entries()) {
    const o = im as { b64?: unknown; caption?: unknown };
    if (!o || typeof o.b64 !== "string") throw bad("image_unreadable", `image ${i}: b64 is required`);
    const data = Buffer.from(o.b64.replace(/^data:[^,]*,/, ""), "base64");
    if (data.length > LIMITS.maxImageBytes) throw bad("image_unreadable", `image ${i}: over 10 MB`);
    const info = imageInfo(data);
    if (!info) throw bad("image_unreadable", `image ${i}: not a PNG, JPEG or WebP picture`);
    if (Math.min(info.width, info.height) < LIMITS.minSide) throw bad("image_unreadable", `image ${i}: ${info.width}×${info.height}, under ${LIMITS.minSide} px on its short side`);
    if (o.caption !== undefined && (typeof o.caption !== "string" || o.caption.length > 500)) throw bad("invalid_request", `image ${i}: caption is a string of at most 500 characters`);
    const caption = typeof o.caption === "string" && o.caption.trim() ? o.caption.trim().replace(/\s+/g, " ") : null;
    decoded.push({ data, ext: info.type === "jpeg" ? "jpg" : info.type, caption });
  }
  // The words: the library's refusals; a real person without consent is consent_required, not a quiet pass
  const texts = [name, trigger, ...params.sample_prompts, ...decoded.map((d) => d.caption ?? "")];
  try { screen(texts, {}, { allowAdult: false }); }
  catch (e) {
    if (e instanceof MuxError && e.type === "likeness") { if (subject.type !== "consent") throw bad("consent_required", "the name, trigger or captions name a real person: send subject {\"consent_id\": \"…\"} with the person's recorded consent"); }
    else throw e;
  }

  const queued = db.prepare("SELECT owner FROM lora_trainings WHERE status = 'queued'").all() as { owner: string }[];
  if (queued.length >= LIMITS.total) throw bad("queue_full", `${LIMITS.total} trainings are queued; try later`, 429);
  if (queued.filter((q) => q.owner === caller.owner).length >= LIMITS.perTenant) throw bad("queue_full", `this key has ${LIMITS.perTenant} trainings queued; wait for one`, 429);

  const id = `lt_${randomBytes(6).toString("hex")}`;
  const data = join(dirOf(id), "data");
  mkdirSync(data, { recursive: true });
  mkdirSync(join(dirOf(id), "samples"), { recursive: true });
  let given = 0;
  decoded.forEach((d, i) => {
    const stem = String(i).padStart(3, "0");
    writeFileSync(join(data, `${stem}.${d.ext}`), d.data);
    if (d.caption) { given++; writeFileSync(join(data, `${stem}.txt`), withTrigger(d.caption, trigger)); }
  });
  db.prepare(`INSERT INTO lora_trainings(id, owner, shown_as, tenant_id, name, base, trigger_word, subject, params, status, steps, images, captions, created_at, waiting_for)
    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)`).run(id, caller.owner, caller.shownAs, tenant.id, name, base.id, trigger, JSON.stringify(subject),
    JSON.stringify({ ...params, auto_caption: autoCaption }), steps, decoded.length, JSON.stringify({ given, auto: 0, trigger_only: 0 }), now(), "its turn");
  event("info", "lora-training", `${id} queued by ${caller.shownAs}: ${base.id}, ${decoded.length} pictures, ${steps} steps, subject ${subject.type}`);
  setImmediate(() => { void tick(); });
  return toTraining(rowOf(id)!, caller);
}
export const withTrigger = (caption: string, trigger: string) => (caption.toLowerCase().includes(trigger.toLowerCase()) ? caption : `${trigger}, ${caption}`);

export function cancelTraining(c: LoraCaller, id: string): Training {
  const r = rowOf(id);
  if (!mine(r, c)) throw new MuxError(404, "training_not_found", `no training ${id} for this key`);
  if (ENDED.includes(r.status)) throw new MuxError(409, "training_finished", `training ${id} is ${r.status}`);
  if (r.pid) { try { process.kill(-r.pid, "SIGTERM"); } catch { /* gone */ } }
  set(id, { status: "cancelled", ended_at: now(), waiting_for: null });
  cleanData(id);
  event("info", "lora-training", `${id} cancelled by ${c.shownAs}`);
  return toTraining(rowOf(id)!, c);
}

// ── Captions: mux's own vision model on this machine (never a cloud provider) ───────────────────────────────────

type Captioner = (image: Buffer, ext: string, trigger: string) => Promise<string | null>;
let captioner: Captioner = async (image, ext, trigger) => {
  const m = (getRoute("vision")?.candidates ?? []).map((id) => getModel(id)).find((x) => x?.enabled && !x.provider_id && x.kind === "chat");
  if (!m) return null;
  const up = await acquire(m, { priority: "background" });
  try {
    const r = await fetch(`${up.baseUrl}/chat/completions`, {
      method: "POST", headers: { "content-type": "application/json", ...up.headers }, signal: AbortSignal.timeout(120_000),
      body: JSON.stringify({ model: up.model, temperature: 0.2, max_tokens: 120, messages: [
        { role: "system", content: "You write one-line training captions for an image model. Describe framing (close-up, portrait, half-length, full-length), camera angle, pose, expression, clothing, setting and light, in under 30 words. Never describe the face's features or guess who it is; never name anyone. No full sentences needed." },
        { role: "user", content: [{ type: "image_url", image_url: { url: `data:image/${ext === "jpg" ? "jpeg" : ext};base64,${image.toString("base64")}` } }, { type: "text", text: "Caption this picture." }] },
      ] }),
    });
    if (!r.ok) return null;
    const j = (await r.json()) as { choices?: { message?: { content?: string } }[] };
    const text = (j.choices?.[0]?.message?.content ?? "").replace(/<think>[\s\S]*?<\/think>/g, "").replace(/\s+/g, " ").trim().slice(0, 400);
    return text ? withTrigger(text, trigger) : null;
  } catch { return null; } finally { release(m.id, "background"); }
};
export function setCaptioner(f: Captioner | null) { if (f) captioner = f; }

async function caption(r: Row): Promise<void> {
  const params = json<{ auto_caption?: boolean }>(r.params, {});
  const data = join(dirOf(r.id), "data");
  const pics = readdirSync(data).filter((f) => /^\d{3}\.(png|jpg|webp)$/.test(f)).sort();
  const counts = json(r.captions, { given: 0, auto: 0, trigger_only: 0 });
  for (const f of pics) {
    const stem = f.slice(0, 3);
    if (existsSync(join(data, `${stem}.txt`))) continue;
    if (rowOf(r.id)?.status !== "captioning") return;   // cancelled meanwhile
    let text: string | null = null;
    if (params.auto_caption !== false) text = await captioner(readFileSync(join(data, f)), f.split(".")[1], r.trigger_word);
    if (text) { try { screen([text], {}, { allowAdult: false }); } catch { text = null; } }   // a caption the library would refuse is not kept
    writeFileSync(join(data, `${stem}.txt`), text ?? r.trigger_word);
    if (text) counts.auto++; else counts.trigger_only++;
  }
  set(r.id, { captions: JSON.stringify(counts) });
}

// ── The trainer process ─────────────────────────────────────────────────────────────────────────────────────────

export type TrainerCommand = (job: { id: string; dir: string; configPath: string }) => { cmd: string; args: string[] };
let trainer: TrainerCommand = ({ dir, configPath }) => ({
  cmd: process.env.MUX_LORA_TRAIN_PYTHON ?? join(trainHome(), "venv", "bin", "python"),
  args: [join(ROOT, "server", "loras", "train_lora.py"), "--config", configPath, "--dir", dir, "--faces", process.env.MUX_LORA_TRAIN_FACES ?? join(trainHome(), "insightface")],
});
export function setTrainerCommand(f: TrainerCommand | null) { if (f) trainer = f; }
/** Cold storage (docs/cold-storage.md): a base's folders are known by its id (`PUT /storage/folders`), the served model's
 *  by its model id. Brings them in from the drive (a long move answers StorageWait), and marks them used, so an hour's
 *  training is never sent out under the trainer. */
const bringIn = async (w: { model_id: string }) => ensureInternal((getModel(w.model_id) ?? { id: w.model_id, backend: "external" }) as Model);
let gates = { gpuBusy: (): string | null => { const v = laneView(); const j = v.gpu ?? v.exclusive; return j ? `the gpu lane: deploy/${j.script} (job ${j.id})` : null; }, room: async (gb: number) => roomForTraining(gb), freeGb: () => freeMemoryGb(), bringIn };
export function setGates(g: Partial<typeof gates>) { gates = { ...gates, ...g }; }

function start(r: Row, base: TrainBase): void {
  const params = json<Params>(r.params, {} as Params);
  const dir = dirOf(r.id);
  // The trainer's own config (mflux-train's JSON, written by train_lora.py from this)
  const configPath = join(dir, "job.json");
  writeFileSync(configPath, JSON.stringify({
    id: r.id, base: base.id, kind: base.kind, mflux_model: base.mflux_model, model_path: base.model_path(), quantize: base.quantize,
    serve: { mflux_model: base.serve.mflux_model, model_path: base.serve.path(), steps: 4 },
    trigger: r.trigger_word, steps: r.steps, images: r.images,
    rank: params.rank, learning_rate: params.learning_rate, resolution: params.resolution, sample_prompts: params.sample_prompts,
    ...(({ sample_every, checkpoint_every, sample_steps, sample_guidance }) => ({ sample_every, checkpoint_every, sample_steps, sample_guidance }))(publicParams(params, base)),
    // every picture's faces are age-checked whatever the subject; a person subject also needs faces in half of them
    person: ["fictional", "consent"].includes(json<Subject>(r.subject, { type: "fictional" }).type),
    min_age: Number(process.env.MUX_LORA_MIN_AGE) || 21,
  }, null, 1));
  rmSync(join(dir, "progress.jsonl"), { force: true });
  const { cmd, args } = trainer({ id: r.id, dir, configPath });
  const logPath = join(dir, "trainer.log");
  // The trainer's output goes to its own log in the job's folder, never into mux's log
  const out = openSync(logPath, "a");
  let child;
  try {
    child = spawn(cmd, args, { cwd: dir, detached: true, stdio: ["ignore", out, out], env: { ...process.env, PYTHONUNBUFFERED: "1" } });
    child.on("error", () => { /* reported by the tick: no progress and no live pid */ });
    child.unref();
  } finally { closeSync(out); }
  set(r.id, { status: "checking", pid: child.pid ?? null });
  event("info", "lora-training", `${r.id} trainer started (pid ${child.pid ?? "none"})`);
}

const alive = (pid: number | null) => { if (!pid) return false; try { process.kill(pid, 0); return true; } catch (e) { return (e as NodeJS.ErrnoException).code === "EPERM"; } };

// ── The tick: follow the running one, start the next ────────────────────────────────────────────────────────────

let ticking = false;
export async function tick(): Promise<void> {
  if (ticking) return;
  ticking = true;
  try {
    // Sweep: folders of trainings that ended more than keepDays ago
    for (const r of db.prepare("SELECT id FROM lora_trainings WHERE ended_at IS NOT NULL AND ended_at < ?").all(now() - LIMITS.keepDays * 86_400_000) as { id: string }[]) {
      if (existsSync(dirOf(r.id))) rmSync(dirOf(r.id), { recursive: true, force: true });
    }
    const running = db.prepare(`SELECT * FROM lora_trainings WHERE status IN (${RUNNING.map(() => "?").join(",")}) ORDER BY started_at LIMIT 1`).get(...RUNNING) as Row | undefined;
    if (running) { await follow(running); return; }
    const next = db.prepare("SELECT * FROM lora_trainings WHERE status = 'queued' ORDER BY created_at LIMIT 1").get() as Row | undefined;
    if (!next) return;
    const base = TRAIN_BASES.find((b) => b.id === next.base);
    if (!base) { fail(next.id, "base_unsupported", `${next.base} is no longer trainable`); return; }
    const busy = gates.gpuBusy();
    if (busy) { set(next.id, { waiting_for: busy }); return; }
    try { await gates.bringIn(base); if (base.serve.model_id !== base.model_id) await gates.bringIn(base.serve); }
    catch (e) { if (e instanceof StorageWait) { set(next.id, { waiting_for: `the weights: ${e.message}`.slice(0, 300) }); return; } throw e; }
    if (!existsSync(base.model_path())) { fail(next.id, "trainer_unavailable", `the base weights are not on this Mac (${base.id}); the owner runs ./deploy/lora-training.sh --setup${base.kind === "base" ? "-base" : ""}`); return; }
    if (!existsSync(base.serve.path())) { fail(next.id, "trainer_unavailable", `the weights its samples are made with are not on this Mac (${base.serve.model_id}); the owner runs ./deploy/lora-training.sh --setup-base`); return; }
    const room = await gates.room(base.need_gb);
    if (!room.ok) { set(next.id, { waiting_for: `free memory: ${room.why}`.slice(0, 300) }); return; }
    set(next.id, { status: "captioning", started_at: now(), waiting_for: null });
    await caption(next);
    const r = rowOf(next.id)!;
    if (r.status !== "captioning") return;   // cancelled while captioning
    start(r, base);
  } catch (e) {
    event("error", "lora-training", `tick: ${(e as Error).message.slice(0, 300)}`);
  } finally { ticking = false; }
}

async function follow(r: Row): Promise<void> {
  if (r.status === "captioning") { if (!r.pid) { await caption(r); const x = rowOf(r.id)!; if (x.status === "captioning") start(x, TRAIN_BASES.find((b) => b.id === x.base)!); } return; }
  if (r.status === "registering") return;
  const base = TRAIN_BASES.find((b) => b.id === r.base);
  if (base) for (const w of [base, base.serve]) void gates.bringIn(w).catch(() => { /* in use: kept marked as used */ });
  const p = readProgress(r.id);
  if (p.stage === "training" && r.status === "checking") set(r.id, { status: "training", training_started_at: now() });
  if (p.step > r.step) set(r.id, { step: p.step });
  if (p.fail) { fail(r.id, p.fail.type, p.fail.message); return; }
  if (p.done) { await register(r, p.done); return; }
  if (!alive(r.pid)) fail(r.id, "lost", "the trainer ended without finishing (killed, or out of memory); see ~/.mux/lora-training/<id>/trainer.log on the Mac");
}

/** The library's fields for a LoRA of this training (the last one, or a checkpoint picked at `step`). */
function loraFields(r: Row, step: number | null) {
  const subject = json<Subject>(r.subject, { type: "fictional" });
  const params = json<Params>(r.params, {} as Params);
  const base = TRAIN_BASES.find((b) => b.id === r.base)!;
  const served = LORA_FAMILIES[base.family].name;
  return {
    name: step === null ? r.name : `${r.name} (step ${step})`.slice(0, 200), trigger_words: [r.trigger_word], default_scale: params.default_scale,
    kind: (subject.type === "style" ? "style" : subject.type === "object" ? "other" : "character") as "style" | "other" | "character",
    licence: `Trained on mux by ${r.shown_as} from its own pictures on ${base.name} (${base.licence}); used with ${served}${base.family === "flux2-9b" ? " (FLUX Non-Commercial License v2.1)" : " (Apache-2.0)"}`,
    credit: r.shown_as,
    notes: `mux training ${r.id}${step === null ? "" : `, checkpoint at step ${step} of ${r.steps}`}: ${base.id}, ${r.images} pictures, ${r.steps} steps, rank ${params.rank}, ${params.resolution} px; subject ${subject.type}${subject.type === "consent" ? ` (consent ${subject.consent_id})` : ""}`,
    source: `mux:training/${r.id}${step === null ? "" : `#step-${step}`}`,
  };
}
const ownerOf = (r: Row): LoraCaller => ({ owner: r.owner, shownAs: r.shown_as, tenant: null });

async function register(r: Row, file: string): Promise<void> {
  set(r.id, { status: "registering" });
  try {
    if (!file.startsWith(dirOf(r.id)) || !existsSync(file)) throw new Error("the trainer named a file outside its folder");
    const lora = addTrained(ownerOf(r), file, loraFields(r, null));
    set(r.id, { status: "succeeded", lora_id: lora.id, ended_at: now() });
    cleanData(r.id);
    event("info", "lora-training", `${r.id} succeeded: LoRA ${lora.id} for ${r.shown_as}`);
  } catch (e) {
    fail(r.id, "register_failed", (e as Error).message.slice(0, 300));
  }
}

/**
 * POST /v1/loras/trainings/{id}/checkpoints/{step}: a checkpoint into the library as the caller's own LoRA, to use on
 * the base's routes like the last one (`loras: [{id}]`). While it trains, after it ends, after a cancel: any checkpoint
 * still in the job's folder (kept LIMITS.keepDays days). Picking one twice gives the same LoRA (unless it was deleted).
 */
export function pickCheckpoint(c: LoraCaller, id: string, stepRaw: string, body: Record<string, unknown> = {}): { object: "lora.training.checkpoint"; training: string; step: number; lora_id: string; lora: Lora | null } {
  const r = rowOf(id);
  if (!mine(r, c)) throw new MuxError(404, "training_not_found", `no training ${id} for this key`);
  const step = Number(stepRaw);
  if (!Number.isInteger(step) || step < 1) throw new MuxError(400, "invalid_request", "step: a whole number of steps, one of the training's checkpoints");
  const picked = json<Record<string, string>>(r.checkpoint_loras ?? "{}", {});
  const have = (lid: string | null | undefined) => (lid && getLora(ownerOf(r), lid) ? lid : null);
  const known = have(picked[String(step)]) ?? (r.status === "succeeded" && step === r.steps ? have(r.lora_id) : null);
  if (known) return { object: "lora.training.checkpoint", training: r.id, step, lora_id: known, lora: getLora(c, known) };
  const k = readProgress(r.id).checkpoints.find((x) => x.step === step);
  const file = k ? join(dirOf(r.id), "out", k.file) : "";
  if (!k || !existsSync(file)) {
    const steps = readProgress(r.id).checkpoints.map((x) => x.step);
    throw new MuxError(404, "checkpoint_not_found", `no checkpoint at step ${step}${steps.length ? `; this training has ${steps.join(", ")}` : " (none kept yet)"}`);
  }
  // A copy goes into the library: the checkpoint stays, to pick again if its LoRA is deleted
  const copy = `${file}.pick`;
  copyFileSync(file, copy);
  const fields = loraFields(r, step);
  if (body.default_scale !== undefined) fields.default_scale = num(body.default_scale, 0, 2, 1, "default_scale");
  let lora: Lora;
  try { lora = addTrained(ownerOf(r), copy, fields); } finally { rmSync(copy, { force: true }); }
  picked[String(step)] = lora.id;
  set(r.id, { checkpoint_loras: JSON.stringify(picked) });
  event("info", "lora-training", `${r.id}: checkpoint ${step} picked as LoRA ${lora.id} by ${c.shownAs}`);
  return { object: "lora.training.checkpoint", training: r.id, step, lora_id: lora.id, lora: getLora(c, lora.id) };
}

let timer: NodeJS.Timeout | null = null;
/** On the Mac (role node): follow and start trainings every 3 s. */
export function startTrainingLoop() {
  if (timer || config.role === "gateway") return;
  mkdirSync(trainHome(), { recursive: true });
  timer = setInterval(() => { void tick(); }, 3000);
  timer.unref();
}
export const _test = { rowOf, dirOf };
