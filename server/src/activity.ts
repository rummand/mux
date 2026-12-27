import { AsyncLocalStorage } from "node:async_hooks";

/**
 * Who is using which model right now, so a tenant can be told that another tenant has it and it must wait (owner,
 * 2026-12-23: "colliding tenants need to know that another tenant is currently using mux, so it needs to wait").
 *
 * The tenant of a request is carried through its work (`asTenant`, set by the gateway's `begin`), so `acquire` and
 * `release` count it without every router passing it on. A tenant is only ever told how many others there are, never
 * who they are.
 */
export interface Wait {
  /** Why the caller has to wait: the model is coming in from the external drive, is on it (a request brings it in),
   *  the drive is not connected, its move in got stuck (storage_error, `message` says why), the model is loading, or
   *  another tenant has it, or it gave way to a video render (video_yield, back when the video ends). */
  reason: "moving_in" | "external" | "storage_offline" | "storage_error" | "loading" | "other_tenant" | "video_yield";
  model: string;
  retry_after_s?: number;
  /** GET this (with the same key) for the model's state while waiting. */
  status_url: string;
  progress?: number | null;
  others?: number;
  message?: string;
}

interface Store { tenant: string; asked?: string; wait?: Wait }
const current = new AsyncLocalStorage<Store>();

/** The rest of this request runs as `tenant` (the gateway's `begin`). */
export const asTenant = (tenant: string, asked?: string | null) => current.enterWith({ tenant, ...(asked ? { asked } : {}) });
export const currentTenant = (): string | undefined => current.getStore()?.tenant;

/** Why this request had to wait, kept for its error reply (the gateway puts it in the body as `error.wait`). */
export function noteWait(w: Wait) {
  const s = current.getStore();
  if (s && (!s.wait || s.wait.reason === "other_tenant")) s.wait = w;
}
/** Why this request waits, its status URL naming what the caller asked for (a route, or a model by name). */
export function currentWait(): Wait | undefined {
  const s = current.getStore();
  return s?.wait && (s.asked ? { ...s.wait, status_url: statusUrl(s.asked) } : s.wait);
}

export const statusUrl = (model: string) => `/v1/models/${encodeURIComponent(model)}/status`;

/** model id → tenant → requests in flight */
const inUse = new Map<string, Map<string, number>>();

export function enterModel(model: string, tenant = currentTenant() ?? "mux") {
  const m = inUse.get(model) ?? new Map<string, number>();
  m.set(tenant, (m.get(tenant) ?? 0) + 1);
  inUse.set(model, m);
}

export function leaveModel(model: string, tenant = currentTenant()) {
  const m = inUse.get(model);
  if (!m) return;
  // A release outside any request (a job's or a session's end, out of its context) does not know its tenant: one is
  // taken off whoever has the most. A tenant releasing more than it holds (a double release) changes nothing.
  const who = tenant ?? (m.has("mux") ? "mux" : [...m.entries()].sort((a, b) => b[1] - a[1])[0]?.[0]);
  if (!who || !m.has(who)) return;
  const n = m.get(who)! - 1;
  if (n > 0) m.set(who, n); else m.delete(who);
  if (!m.size) inUse.delete(model);
}

/** Requests in flight on a model: the tenant's own and everyone else's (as a count). */
export function usage(model: string, tenant?: string): { yours: number; others: number } {
  const m = inUse.get(model);
  if (!m) return { yours: 0, others: 0 };
  let yours = 0, others = 0;
  for (const [t, n] of m) { if (t === tenant) yours += n; else others += n; }
  return { yours, others };
}

/** Every model with something in flight, and how many tenants on each (the admin's view). */
export const inUseNow = () => Object.fromEntries([...inUse].map(([id, m]) => [id, { tenants: m.size, requests: [...m.values()].reduce((a, b) => a + b, 0) }]));

export const resetActivityForTests = () => inUse.clear();
