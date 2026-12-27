import { ModelUnavailable } from "../runtime/manager.js";
import { LimitError } from "./limits.js";
import { RouteError } from "./select.js";
import type { Ctx } from "./metering.js";

/** Every error a caller sees: an HTTP status, a machine-readable type, and a sentence. */
export class MuxError extends Error {
  constructor(public status: number, public type: string, message: string, public retryAfterS?: number) { super(message); }
}

/**
 * When to ask again, in seconds, from a failure: the memory governor's refusal (ModelUnavailable.retryAfterS) or an
 * upstream's 503/429 Retry-After header (a node's mux, a model server). The longest of several wins.
 */
export function retryAfterOf(e: unknown, res?: Response): number | undefined {
  const fromHeader = res ? Number(res.headers.get("retry-after")) : NaN;
  if (Number.isFinite(fromHeader) && fromHeader > 0) return Math.min(3600, Math.ceil(fromHeader));
  return e instanceof ModelUnavailable && e.retryAfterS ? e.retryAfterS : undefined;
}
/**
 * A candidate this request could not use (refused for memory, busy, failing), kept for the caller when another model
 * answers instead (owner, 2026-12-27: "always say it"): the first one counts. `reason` is "<type>: <sentence>", ASCII, one
 * line, at most 300 characters, so it can travel as a header (x-mux-fallback-reason) and in a job's JSON.
 */
export function noteFallback(ctx: Pick<Ctx, "fallbackFrom" | "fallbackReason">, modelId: string, e: unknown, type?: string) {
  if (ctx.fallbackFrom) return;
  const t = type ?? (e instanceof ModelUnavailable || e instanceof MuxError ? e.type : "failed");
  const msg = e instanceof Error ? e.message : String(e ?? "");
  ctx.fallbackFrom = modelId;
  ctx.fallbackReason = `${t}: ${msg}`.replace(/[\r\n]+/g, " ").replace(/[^\x20-\x7e]/g, "?").slice(0, 300);
}
/** The fallback fields of a job's JSON (fallback_from, fallback_reason), when there was one. */
export const fallbackFields = (f: { fallbackFrom?: string | null; fallbackReason?: string | null }) =>
  f.fallbackFrom ? { fallback_from: f.fallbackFrom, fallback_reason: f.fallbackReason ?? "" } : {};

export const later = (a: number | undefined, b: number | undefined) => (a && b ? Math.max(a, b) : a ?? b);

export function toMuxError(e: unknown): MuxError {
  if (e instanceof MuxError) return e;
  if (e instanceof LimitError) return new MuxError(429, e.type, e.message, e.retryAfterS);
  if (e instanceof ModelUnavailable) return new MuxError(e.status, e.type, e.message, e.retryAfterS);
  if (e instanceof RouteError) return new MuxError(e.status, e.type, e.message);
  if (e instanceof Error && e.name === "AbortError") return new MuxError(499, "client_closed", "the caller went away");
  return new MuxError(500, "internal_error", e instanceof Error ? e.message : String(e));
}
