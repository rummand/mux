import { settings } from "../db.js";
import { getModel, getRoute, listModels, listRoutes, type Model } from "../models.js";
import { isLoaded } from "../runtime/manager.js";
import { MuxError } from "../router/errors.js";
import type { Tenant } from "../tenants.js";

/**
 * Which voice models this mux has, and why one cannot answer (owner, 2026-12-05: "secure that MUX have all these
 * models installed … and we also get some valuable feedback from the MUX when these models are not able to answer").
 *
 * GET /v1/realtime/models lists them, and session.created carries the same list as `models`, so Bloom's orb can offer
 * the choice and show the reason beside a model that is not ready. Each entry:
 *
 *   {id, kind: cascade|duplex|realtime, installed, running, ready, why, hint, measured}
 *
 * `installed` is what mux has registered (the model or route, enabled); `running` is its server answering now (the
 * wrapper's port, probed with a short timeout); `ready` is both, and nothing measured against it. `why` is set whenever
 * ready is false, from what is known: the probe, mux's own records, and the last measurement on the Mac (written here
 * from the docs, or replaced by settings.realtimeMeasured when a measure command saves a newer one). `hint` names what
 * to do: the fallback ("cascade"), or the Mac command that brings the model back. Nothing here claims a model works on
 * the Mac unless it was measured there.
 */

export type VoiceKind = "cascade" | "duplex" | "realtime";
export interface Measured { date: string; what: string; speaks: boolean }
export interface VoiceModel {
  id: string; kind: VoiceKind; display_name: string;
  installed: boolean; running: boolean; ready: boolean;
  why: string | null; hint: string | null; measured: Measured | null;
  /** cascade entries: the LLM a session.start {llm} names (a chat route or model); null for the plain cascade. */
  llm?: string | null;
  /** duplex entries: the wrapper's own word on its model (loaded now; memory it needs free to load). */
  loaded?: boolean | null; need_gb?: number | null;
  /** the cascade: which hearing a session gets now ("sidecar" when the hear sidecar answers, else "energy"). */
  hearing?: "sidecar" | "energy";
}

/** The duplex models mux knows how to install, with what was measured on the Mac (docs/haru.md, docs/minicpm-o.md). */
export const DUPLEX: Record<string, { display: string; label: string; port: number; deploy: string; measured: Measured }> = {
  "haru-4b": {
    display: "Haru-4B (full duplex, MLX)", label: "com.mux.haru", port: 8327, deploy: "./deploy/haru.sh",
    measured: {
      date: "2026-11-27", speaks: false,
      what: "Haru failed the forced-text trial on 27 Nov: WER 0.36–1.38 (pass ≤ 0.25); it talks, but not the words Bloom's LLM writes, and it has no tools",
    },
  },
  "minicpm-o-4.5": {
    display: "MiniCPM-o 4.5 (full duplex, llama.cpp-omni)", label: "com.mux.minicpm-o", port: 8322, deploy: "./deploy/minicpm-o.sh",
    measured: {
      date: "2026-11-27", speaks: false,
      what: "MiniCPM-o spoke no audio on 27 Nov: real time (~120 ms per 1 s chunk), but it chose LISTEN 488 of 494 steps and its 6 SPEAK steps made no sound",
    },
  },
};
const CASCADE_MEASURED: Measured = {
  date: "2026-11-27", speaks: true,
  what: "5 English turns: end of speech → first audio p50 827–904 ms on the Mac, 1250 ms through Railway; barge-in 373–470 ms",
};

/** The fallback named in every hint: the cascade works (measured above). */
export const FALLBACK = "cascade";

export const ERROR_CODES = ["model_not_installed", "model_not_running", "model_unreachable", "model_timeout", "model_silent", "llm_unavailable", "tools_unsupported", "face_unsupported"] as const;
export type VoiceCode = (typeof ERROR_CODES)[number];

/** A failure that a session reports as {type:"error", code, model, why, hint}. `legacy` is the code it had before. */
export class VoiceError extends MuxError {
  constructor(public code: VoiceCode, public model: string, public why: string, public hint: string, public legacy?: string, status = 503) {
    super(status, legacy ?? code, why);
  }
}

export const measuredOf = (id: string): Measured | null => settings().realtimeMeasured?.[id] ?? DUPLEX[id]?.measured ?? (id === FALLBACK ? CASCADE_MEASURED : null);
const deployHint = (id: string) => (DUPLEX[id] ? `on the Mac: ${DUPLEX[id].deploy}; meanwhile use "${FALLBACK}"` : `use "${FALLBACK}"`);

/** The hint for a code, when the caller gave none: what to do, and the fallback. */
export function hintFor(code: string, model: string): string {
  switch (code) {
    case "model_not_installed": return `install it ${deployHint(model)}`;
    case "model_not_running": return DUPLEX[model] ? `start it on the Mac: ${DUPLEX[model].deploy} (the healer restarts ${DUPLEX[model].label} by itself); meanwhile use "${FALLBACK}"` : `use "${FALLBACK}"`;
    case "model_unreachable": return `try again shortly; meanwhile use "${FALLBACK}"`;
    case "model_timeout": return `the first session loads the model (up to 3 min); try again, or use "${FALLBACK}"`;
    case "model_silent": return `this model heard you but did not answer; use "${FALLBACK}"`;
    case "llm_unavailable": return `name another chat route as llm (e.g. "interactive"), or leave llm out for the tenant's default`;
    case "tools_unsupported": return `the session goes on without tools; for tools use "${FALLBACK}"`;
    case "face_unsupported": return `the session goes on with voice alone; for the face use "${FALLBACK}"`;
    case "face_unavailable": case "face_error": return "the session goes on with voice alone";
    case "speech_failed": case "transcription_failed": case "response_failed": return "the session is still open: say it again";
    case "engine_error": return `the session is still open; if it goes on, use "${FALLBACK}"`;
    case "not_supported": case "text_unsupported": return `a duplex model answers by itself from audio; for Bloom's own answers use "${FALLBACK}"`;
    case "unknown_call": return "send tool.result with the call_id of a tool.call that is waiting";
    default: return model === FALLBACK ? "see docs/realtime.md" : `use "${FALLBACK}"`;
  }
}

/** Sort a connection failure into a code: a closed port is "not running"; a timeout; anything else unreachable. */
export function classify(model: string, e: unknown): VoiceError {
  if (e instanceof VoiceError) return e;
  const msg = e instanceof Error ? e.message : String(e);
  const type = (e as { type?: string })?.type ?? "";
  const code: VoiceCode =
    type === "model_disabled" || /ECONNREFUSED|connect ECONNREFUSED|not running/i.test(msg) ? "model_not_running"
      : /timed? ?out|did not get ready|ETIMEDOUT|TimeoutError/i.test(msg) ? "model_timeout"
        : "model_unreachable";
  const why = code === "model_not_running" && /ECONNREFUSED/.test(msg)
    ? `${model}'s server is not running (${DUPLEX[model] ? `${DUPLEX[model].label} on :${DUPLEX[model].port}` : "its port"} refused the connection)`
    : `${model}: ${msg}`;
  return new VoiceError(code, model, why, hintFor(code, model), "engine_unavailable");
}

const allowed = (t: Tenant | null, name: string) => !t || !t.allowed.length || t.allowed.includes(name);

/** GET {base}/models of a duplex wrapper with a short timeout: whether it answers, and what it says of its model. */
export async function probeWrapper(base: string, timeoutMs = 1000): Promise<{ ok: boolean; loaded: boolean | null; needGb: number | null; error?: string }> {
  try {
    const r = await fetch(`${base.replace(/\/$/, "")}/models`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!r.ok) return { ok: false, loaded: null, needGb: null, error: `answered ${r.status}` };
    const j = (await r.json()) as { data?: { loaded?: boolean; need_gb?: number }[] };
    const d = j.data?.[0] ?? {};
    return { ok: true, loaded: d.loaded ?? null, needGb: d.need_gb ?? null };
  } catch (e) {
    const err = e as Error & { cause?: { code?: string } };
    const why = err.name === "TimeoutError" ? `no answer within ${timeoutMs} ms` : err.cause?.code === "ECONNREFUSED" ? "nothing listens on its port" : err.message;
    return { ok: false, loaded: null, needGb: null, error: why };
  }
}

/** The hear sidecar's /health (from its ws:// address). */
async function probeHear(url: string, timeoutMs: number): Promise<boolean> {
  if (!url) return false;
  try {
    const u = new URL(url.replace(/^ws/, "http"));
    const r = await fetch(`${u.origin}/health`, { signal: AbortSignal.timeout(timeoutMs) });
    return r.ok;
  } catch { return false; }
}

const enabledCandidates = (route: string, kind?: string) => (getRoute(route)?.candidates ?? []).map((id) => getModel(id)).filter((m): m is Model => !!m && m.enabled && (!kind || m.kind === kind));

async function duplexEntry(id: string, tenant: Tenant | null, timeoutMs: number): Promise<VoiceModel> {
  const known = DUPLEX[id];
  const m = getModel(id);
  const measured = measuredOf(id);
  const base: VoiceModel = { id, kind: "duplex", display_name: m?.display_name ?? known?.display ?? id, installed: false, running: false, ready: false, why: null, hint: null, measured, loaded: null, need_gb: null };
  if (!m || m.kind !== "realtime") return { ...base, why: `${id} is not installed on this mux`, hint: hintFor("model_not_installed", id) };
  if (!m.enabled) return { ...base, why: `${id} is installed but disabled in mux${known ? " (deploy/speed.sh stopped the duplex trials on 27 Nov)" : ""}`, hint: hintFor("model_not_installed", id) };
  const probe = m.base_url ? await probeWrapper(m.base_url, timeoutMs) : { ok: false, loaded: null, needGb: null, error: "no base_url" };
  const out: VoiceModel = { ...base, installed: true, running: probe.ok, loaded: probe.loaded, need_gb: probe.needGb };
  if (!probe.ok) return { ...out, why: `${id}'s server${known ? ` (${known.label} on :${known.port})` : ""} is not running: ${probe.error}`, hint: hintFor("model_not_running", id) };
  if (!allowed(tenant, id)) return { ...out, why: `this key's tenant may not use ${id}`, hint: `add ${id} to the tenant's allowed list, or use "${FALLBACK}"` };
  if (measured && !measured.speaks) return { ...out, why: measured.what, hint: `it runs and you may try it, but use "${FALLBACK}" for Bloom; measure again on the Mac: node deploy/duplex-speaks.mjs --model ${id} --save` };
  return { ...out, ready: true };
}

/**
 * Every voice model, for a tenant (null: as the admin sees them). Probes run at once, each within `timeoutMs`; the
 * whole list costs at most about that.
 */
export async function listVoices(tenant: Tenant | null, timeoutMs = 1000): Promise<VoiceModel[]> {
  const s = settings();
  const hearOk = probeHear(s.realtimeHearUrl, timeoutMs);
  const speak = enabledCandidates("speak");
  const transcribe = enabledCandidates("transcribe");
  const hearing = (await hearOk) ? "sidecar" as const : "energy" as const;
  const missing = [!speak.length && "speak (deploy/speech-en.sh)", hearing === "energy" && !transcribe.length && "transcribe (deploy/audio.sh)"].filter(Boolean);
  const cascadeReady = !missing.length;
  const cascade: VoiceModel = {
    id: FALLBACK, kind: "cascade", display_name: "Cascade (hearing → words → Bloom's LLM → Kokoro)", llm: null, hearing,
    installed: !!speak.length, running: cascadeReady, ready: cascadeReady,
    why: cascadeReady ? null : `the cascade has no model on ${missing.join(" and ")}`,
    hint: cascadeReady ? (hearing === "energy" ? "the hear sidecar is down: turns are decided by the energy VAD (700 ms) until it is back (./deploy/realtime.sh)" : null) : "on the Mac: ./deploy/speech-en.sh and ./deploy/audio.sh",
    measured: measuredOf(FALLBACK),
  };

  const duplexIds = [...new Set([...Object.keys(DUPLEX), ...listModels().filter((m) => m.kind === "realtime").map((m) => m.id)])];
  const duplex = await Promise.all(duplexIds.map((id) => duplexEntry(id, tenant, timeoutMs)));

  // The route `realtime`: the first ready duplex model among its candidates
  const rt = getRoute("realtime");
  const cands = (rt?.candidates ?? []).map((id) => duplex.find((d) => d.id === id)).filter((d): d is VoiceModel => !!d);
  const first = cands.find((d) => d.ready);
  const route: VoiceModel = {
    id: "realtime", kind: "realtime", display_name: "The realtime route (the first ready duplex model)",
    installed: !!cands.some((d) => d.installed), running: cands.some((d) => d.running), ready: !!first,
    why: first ? null : !rt || !rt.candidates.length ? "the route realtime has no duplex model" : `none of its models is ready: ${cands.map((d) => `${d.id}: ${d.why}`).join("; ")}`,
    hint: first ? `answers with ${first.id}` : `use "${FALLBACK}"`, measured: first?.measured ?? null,
  };

  // The chat models a cascade session may name as its LLM: chat routes, and chat models on our own machines (a voice
  // turn's inner calls stay inside the border "own": no cloud model answers them)
  const chat: VoiceModel[] = [];
  const local = (m: Model) => m.enabled && m.kind === "chat" && (m.backend === "llamacpp" || m.backend === "mlx" || m.backend === "node");
  for (const r of listRoutes().filter((x) => x.kind === "chat" && allowed(tenant, x.name))) {
    const ms = r.candidates.map((id) => getModel(id)).filter((m): m is Model => !!m && local(m));
    const ready = cascadeReady && ms.length > 0;
    chat.push({
      id: r.name, kind: "cascade", display_name: `Cascade with ${r.name}`, llm: r.name, installed: ms.length > 0, running: ms.some((m) => m.backend === "node" || isLoaded(m.id)), ready,
      why: ready ? null : !ms.length ? `the chat route ${r.name} has no model on our own machines (voice stays on them)` : cascade.why,
      hint: ready ? (ms.some((m) => m.backend === "node" || isLoaded(m.id)) ? null : "loads on first use (a cold start)") : `use "${FALLBACK}" with another llm`, measured: null,
    });
  }
  for (const m of listModels().filter((x) => local(x) && allowed(tenant, x.id))) {
    const hot = m.backend === "node" || isLoaded(m.id);
    chat.push({
      id: m.id, kind: "cascade", display_name: `Cascade with ${m.display_name}`, llm: m.id, installed: true, running: hot, ready: cascadeReady,
      why: cascadeReady ? null : cascade.why, hint: cascadeReady ? (hot ? null : "loads on first use (a cold start)") : cascade.hint, measured: null,
    });
  }
  return [cascade, ...duplex, route, ...chat];
}

/** The list, kept for a few seconds: a session.start should not wait on the probes each time. */
let cached: { at: number; key: string; list: Promise<VoiceModel[]> } | null = null;
export function voicesCached(tenant: Tenant | null, ttlMs = 5000): Promise<VoiceModel[]> {
  const key = tenant?.id ?? "";
  if (cached && cached.key === key && Date.now() - cached.at < ttlMs) return cached.list;
  const list = listVoices(tenant).catch(() => [] as VoiceModel[]);
  cached = { at: Date.now(), key, list };
  return list;
}
export const forgetVoices = () => { cached = null; };
