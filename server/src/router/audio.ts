import { execFile } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Kind, Model } from "../models.js";
import { acquire, ModelUnavailable, release } from "../runtime/manager.js";
import { later, MuxError, retryAfterOf } from "./errors.js";
import { recordFailure, recordSuccess } from "./health.js";
import type { Ctx } from "./metering.js";
import { decide } from "./select.js";
import { noteHeaders } from "../quota.js";
import { loraCaller, loraErrorOf, LORA_TENANT_HEADER, parseLoraField, planLoras, type LoraPlan } from "../loras.js";

/**
 * Speech in and out, OpenAI's audio API: /v1/audio/transcriptions (multipart, passed through as it came) and
 * /v1/audio/speech (JSON → audio). The models are OpenAI-compatible servers on a machine — whisper.cpp's
 * whisper-server and server/tts/piper_server.py — or another mux, which gets the model it is to use as ?model=.
 * Like chat, a failure before anything is answered falls through to the next model on the route.
 */
export type AudioKind = "transcription" | "speech";

/**
 * A plain field of a multipart form, read from the raw body without parsing the file: OpenAI's clients name the
 * transcription model there (`model=whisper-1`), not in the address. Only the first 64 KB are looked at, where the
 * fields before the file are; undefined when it is not there.
 */
export function formField(body: Buffer, contentType: string, name: string): string | undefined {
  const boundary = /boundary=(?:"([^"]+)"|([^;\s]+))/i.exec(contentType);
  if (!boundary) return undefined;
  const sep = `--${boundary[1] ?? boundary[2]}`;
  /* The whole body, not its first 64 KB (2026-12-11): Record sends the sound first and the model after it, so a 30 s
     WAV part's model was never read and every Record part went to the default route (whisper-turbo), not edda-duo. */
  for (const part of body.toString("latin1").split(sep)) {
    const end = part.indexOf("\r\n\r\n");
    if (end < 0) continue;
    const head = part.slice(0, end);
    if (!new RegExp(`content-disposition:[^\\r\\n]*\\bname="${name}"`, "i").test(head) || /filename=/i.test(head)) continue;
    return Buffer.from(part.slice(end + 4).replace(/\r\n$/, ""), "latin1").toString("utf8").trim() || undefined;
  }
  return undefined;
}

/**
 * The upload's audio as 16 kHz mono WAV, when it came as something else (a browser's webm/opus) and this machine has
 * ffmpeg: whisper converts on its own, but the speech service behind whisper-turbo and roest-v3 reads WAV only, so a
 * dictation fell through to models that could not read it (2026-12-04, the IDE: 503). The form is rebuilt with the
 * file part replaced; anything unexpected (no file part, ffmpeg missing or failing) leaves the body as it came.
 *
 * MP4/M4A (Record's iPhone parts) is never converted (2026-12-11, Record: every meeting since 5 Dec was written over
 * silence): the speech service reads it as it always has, and ffmpeg cannot read an M4A from a pipe when its index sits
 * at the end, as the iPhone writes it: it answered a 78-byte WAV header with no sound, exit 0, and that went on. Other
 * formats are converted from a file, not a pipe, and a result under half a second of sound is not used.
 */
const FFMPEG = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].find((p) => existsSync(p));
/** 16 kHz mono 16-bit: 32,000 bytes a second, plus the 44-byte header. */
const HALF_SECOND = 44 + 16_000;
export const isMp4 = (audio: Buffer) => audio.length >= 12 && audio.subarray(4, 8).toString("latin1") === "ftyp";
export async function asWav(body: Buffer, contentType: string): Promise<Buffer> {
  const boundary = /boundary=(?:"([^"]+)"|([^;\s]+))/i.exec(contentType);
  if (!boundary || !FFMPEG) return body;
  const sep = `--${boundary[1] ?? boundary[2]}`;
  const text = body.toString("latin1");
  const head = /\r\nContent-Disposition: form-data; name="file"[^\r\n]*\r\n(?:[^\r\n]+\r\n)*\r\n/i.exec(`\r\n${text}`);
  if (!head) return body;
  const start = head.index - 2 + head[0].length;
  const end = text.indexOf(`\r\n${sep}`, start);
  if (start < 0 || end < 0) return body;
  const audio = body.subarray(start, end);
  if (audio.subarray(0, 4).toString("latin1") === "RIFF" || isMp4(audio)) return body;
  const dir = mkdtempSync(join(tmpdir(), "mux-wav-"));
  const input = join(dir, "in");
  writeFileSync(input, audio);
  const wav = await new Promise<Buffer | null>((done) => {
    execFile(FFMPEG, ["-loglevel", "error", "-i", input, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"], { encoding: "buffer", maxBuffer: 256 * 1024 * 1024, timeout: 60_000 }, (e, out) => done(e || !out || out.length < HALF_SECOND ? null : out));
  });
  rmSync(dir, { recursive: true, force: true });
  if (!wav) return body;
  const partStart = Math.max(0, head.index - 2);
  const newHead = Buffer.from(`${text.slice(partStart, start).replace(/filename="[^"]*"/i, 'filename="audio.wav"').replace(/Content-Type:[^\r\n]*/i, "Content-Type: audio/wav")}`, "latin1");
  return Buffer.concat([body.subarray(0, partStart), newHead, wav, body.subarray(end)]);
}

/** The multipart body with a form field set (the `model` an upstream knows its model by); added when missing. */
export function setFormField(body: Buffer, contentType: string, name: string, value: string): Buffer {
  const boundary = /boundary=(?:"([^"]+)"|([^;\s]+))/i.exec(contentType);
  if (!boundary) return body;
  const sep = `--${boundary[1] ?? boundary[2]}`;
  const text = body.toString("latin1"); // one byte, one char: the audio passes through unchanged
  const head = new RegExp(`${sep.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\r\nContent-Disposition: form-data; name="${name}"\r\n(?:[^\r\n]+\r\n)*\r\n`, "i");
  const m = head.exec(text);
  const v = Buffer.from(value, "utf8").toString("latin1");
  if (m) {
    const start = m.index + m[0].length;
    const end = text.indexOf(`\r\n${sep}`, start);
    if (end > start) return Buffer.from(text.slice(0, start) + v + text.slice(end), "latin1");
  }
  const close = text.lastIndexOf(`${sep}--`);
  if (close < 0) return body;
  return Buffer.from(`${text.slice(0, close)}${sep}\r\nContent-Disposition: form-data; name="${name}"\r\n\r\n${v}\r\n${text.slice(close)}`, "latin1");
}

export function runAudio(ctx: Ctx, kind: AudioKind, requested: string | undefined, body: Buffer, contentType: string, signal: AbortSignal): Promise<Response> {
  return passThrough(ctx, kind, kind === "transcription" ? "audio/transcriptions" : "audio/speech", kind === "speech", requested, body, contentType, signal);
}

/** OpenAI's image API: /v1/images/generations (JSON) and /v1/images/edits (multipart, the images passed on untouched). */
export type ImageOp = "generations" | "edits";
export function runImage(ctx: Ctx, op: ImageOp, requested: string | undefined, body: Buffer, contentType: string, signal: AbortSignal): Promise<Response> {
  return passThrough(ctx, "image", `images/${op}`, op === "generations", requested, body, contentType, signal);
}

/** Measure's depth (POST /v1/depth, JSON): one photo in, metric depth out, on the route `depth` (server/measure). */
export function runDepth(ctx: Ctx, requested: string | undefined, body: Buffer, signal: AbortSignal): Promise<Response> {
  return passThrough(ctx, "depth", "depth", true, requested, body, "application/json", signal);
}

/**
 * A face swap on a still (POST /v1/faces/swap, JSON): a source face and a target picture as base64 in, the target with
 * the face swapped out, on the opt-in route `face-swap` (kind `faceswap`, server/faceswap/faceswap_server.py on the Mac).
 * The images are never logged (docs/faceswap.md).
 */
export function runFaceSwap(ctx: Ctx, requested: string | undefined, body: Buffer, signal: AbortSignal): Promise<Response> {
  return passThrough(ctx, "faceswap", "faces/swap", true, requested, body, "application/json", signal);
}

/**
 * A document to PDF (POST /v1/convert, JSON): the file as base64 in, the PDF as base64 out, on the route `convert`
 * (kind `document`, server/convert/convert_server.mjs on the Mac). Checked and gated in router/convert.ts first.
 */
export function runDocument(ctx: Ctx, requested: string | undefined, body: Buffer, signal: AbortSignal): Promise<Response> {
  return passThrough(ctx, "document", "convert", true, requested, body, "application/json", signal);
}

/** The voices a speech model says it has (`caps.voices`, set by the admin API); null when it does not say. */
export function voicesOf(m: Pick<Model, "caps">): string[] | null {
  const v = (m.caps as { voices?: unknown }).voices;
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : null;
}

/**
 * A voice asked for by name (`voice` in /v1/audio/speech): the route's models that have it go first, and a model that
 * lists its voices without this one is left out (Piper has only its Danish voice, Kokoro its English one; asking
 * Piper for Kokoro's voice failed and counted against it, putting Danish speech in cooldown). When no model lists the
 * voice, the route's order is kept as it was.
 */
export function byVoice<T extends Pick<Model, "caps">>(candidates: T[], voice: unknown): T[] {
  if (typeof voice !== "string" || !voice.trim()) return candidates;
  const has = candidates.filter((m) => voicesOf(m)?.includes(voice));
  if (!has.length) return candidates;
  return [...has, ...candidates.filter((m) => !has.includes(m) && voicesOf(m) === null)];
}

/**
 * A request an upstream answers as it came — audio or images — on the route's models in turn: the body goes on with
 * the upstream's own model name in it (a JSON field, or the multipart form's `model`), and the answer comes back as is.
 */
/** An upstream's {"error": {"type", "message"}} body, or null. */
function errorOf(text: string): { type: string; message: string } | null {
  try {
    const e = (JSON.parse(text) as { error?: { type?: unknown; message?: unknown } }).error;
    return e && typeof e.type === "string" ? { type: e.type.slice(0, 60), message: String(e.message ?? "").slice(0, 300) } : null;
  } catch { return null; }
}

export async function passThrough(ctx: Ctx, kind: Kind, path: string, isJson: boolean, requested: string | undefined, body: Buffer, contentType: string, signal: AbortSignal): Promise<Response> {
  const d = decide(ctx.tenant, requested, kind, null);
  ctx.experiment = d.experiment ?? null;
  ctx.route = d.route?.name ?? null;
  ctx.reason = d.reason;
  ctx.requested = requested;
  let candidates = d.candidates;
  if (kind === "speech" && isJson) {
    let voice: unknown;
    try { voice = (JSON.parse(body.toString("utf8") || "{}") as { voice?: unknown }).voice; } catch { voice = undefined; }
    candidates = byVoice(d.candidates, voice);
    if (candidates !== d.candidates) ctx.reason = `${d.reason}; voice ${String(voice).slice(0, 60)} → ${candidates.map((m) => m.id).join(", ") || "none"}`;
  }
  let last = "";
  let retry: number | undefined;
  if (kind === "transcription" && !isJson) body = await asWav(body, contentType);
  // LoRAs (images only; loras.ts): the route's models narrowed to the LoRAs' family, the field rewritten per upstream
  let plan: LoraPlan<Model> | null = null;
  if (kind === "image") {
    let field: unknown;
    if (isJson) { try { field = (JSON.parse(body.toString("utf8") || "{}") as { loras?: unknown }).loras; } catch { field = undefined; } }
    else field = formField(body, contentType, "loras");
    const uses = parseLoraField(field);
    if (uses?.length) {
      let prompt: unknown;
      if (isJson) { try { prompt = (JSON.parse(body.toString("utf8") || "{}") as { prompt?: unknown }).prompt; } catch { prompt = undefined; } }
      else prompt = formField(body, contentType, "prompt");
      plan = await planLoras(loraCaller(ctx.tenant, ctx.loraOnBehalf), uses, candidates, d.route?.name ?? requested, prompt);
      // An adult LoRA on an edit: the input picture must be an AI-made one of no real person, or every real person in it
      // consented (the caller's word, as video-wan's first_frame_source; docs/adult-loras.md). Never an undress of a photo.
      if (plan.adult && /edits/.test(path)) {
        const src = isJson ? (JSON.parse(body.toString("utf8") || "{}") as { image_source?: unknown }).image_source : formField(body, contentType, "image_source");
        if (src !== "generated" && src !== "consented") throw new MuxError(400, "refused_content", 'image_source is needed with an adult LoRA on an edit: "generated" (an AI-made picture of no real person) or "consented" (every real person in it gave recorded consent)');
      }
      candidates = plan.candidates;
      ctx.reason = `${ctx.reason ?? d.reason}; loras ${uses.map((u) => u.id).join(", ")}`;
    }
  }
  try {
  let mismatch = "";
  for (const [i, m] of (ctx.noFallback ? candidates.slice(0, 1) : candidates).entries()) {
    if (i > 0) ctx.fallbacks = i;
    let up;
    try { up = await acquire(m); } catch (e) {
      // This machine resting (presence) or short of memory is not the model failing: no cooldown for it
      if (!(e instanceof ModelUnavailable && (e.type === "node_resting" || e.type === "memory_busy"))) recordFailure(m.id);
      retry = later(retry, retryAfterOf(e));
      last = `${m.id}: ${(e as Error).message}`;
      continue;
    }
    ctx.modelId = m.id;
    const tu = performance.now();
    try {
      const loras = plan ? plan.forUpstream(m) : undefined;
      let payload = isJson ? Buffer.from(JSON.stringify({ ...JSON.parse(body.toString("utf8") || "{}"), model: up.model, ...(plan ? { loras } : {}) })) : setFormField(body, contentType, "model", up.model);
      if (plan && !isJson) payload = setFormField(payload, contentType, "loras", JSON.stringify(loras));
      const headers: Record<string, string> = { ...up.headers, "content-type": contentType };
      if (plan && m.backend === "node") headers[LORA_TENANT_HEADER] = ctx.tenant.id;
      const res = await fetch(`${up.baseUrl}/${path}?model=${encodeURIComponent(up.model)}`, {
        method: "POST", headers, body: new Uint8Array(payload), signal,
      });
      ctx.upstreamMs = (ctx.upstreamMs ?? 0) + (performance.now() - tu);
      noteHeaders(m.id, res.status, res.headers);
      if (res.ok) { recordSuccess(m.id, null, null); return res; }
      const text = (await res.text()).slice(0, 500);
      // A LoRA the node cannot use: its type kept; a family mismatch on one of the gateway's nodes tries the next model
      const le = plan ? loraErrorOf(text) : null;
      if (le?.type === "lora_family_mismatch" && plan?.gateway) { mismatch = le.message; last = `${m.id}: ${le.message}`; continue; }
      if (le) throw new MuxError(res.status, le.type, le.message);
      // The request itself is wrong: another model would say the same. Not a 404: that is this model (or the engine
      // behind it) missing where it was registered, and the next one on the route may well be there.
      if (res.status < 500 && res.status !== 429 && res.status !== 404) {
        // The face swap server's own error type (no_face, too_large, invalid_request) is the caller's to act on
        if (kind === "faceswap") { const fe = errorOf(text); if (fe) throw new MuxError(res.status, fe.type, fe.message); }
        throw new MuxError(res.status, "upstream_error", text);
      }
      retry = later(retry, retryAfterOf(null, res));
      recordFailure(m.id);
      last = `${m.id}: HTTP ${res.status} ${text.slice(0, 200)}`;
    } catch (e) {
      if (e instanceof MuxError || signal.aborted) throw e;
      recordFailure(m.id);
      last = `${m.id}: ${(e as Error).message}`;
    } finally {
      release(m.id);
    }
  }
  if (mismatch) throw new MuxError(400, "lora_family_mismatch", mismatch);
  throw new MuxError(503, "all_models_failed", last || `no ${kind} model could take the request`, retry);
  } finally {
    plan?.release();
  }
}
