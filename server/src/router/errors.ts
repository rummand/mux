import { ModelUnavailable } from "../runtime/manager.js";
import { LimitError } from "./limits.js";
import { RouteError } from "./select.js";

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
export const later = (a: number | undefined, b: number | undefined) => (a && b ? Math.max(a, b) : a ?? b);

export function toMuxError(e: unknown): MuxError {
  if (e instanceof MuxError) return e;
  if (e instanceof LimitError) return new MuxError(429, e.type, e.message, e.retryAfterS);
  if (e instanceof ModelUnavailable) return new MuxError(e.status, e.type, e.message, e.retryAfterS);
  if (e instanceof RouteError) return new MuxError(e.status, e.type, e.message);
  if (e instanceof Error && e.name === "AbortError") return new MuxError(499, "client_closed", "the caller went away");
  return new MuxError(500, "internal_error", e instanceof Error ? e.message : String(e));
}
