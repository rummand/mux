import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../config.js";
import { getModel, getRoute, isOptIn, listModels, listRoutes, routeOptIn, type Model, type Route } from "../models.js";
import { getProvider } from "../providers.js";
import { runtimeOf } from "../runtime/manager.js";
import { yieldedFor } from "../runtime/videoYield.js";
import { storageState } from "../storage.js";
import { usage, type Wait, statusUrl } from "../activity.js";
import { authenticate, mayUse, type Tenant } from "../tenants.js";

/**
 * What a tenant's app polls while it waits (owner, 2026-12-23: "We need to expose something for the tenant app, so it
 * can see the status of the swap; also colliding tenants need to know that another tenant is currently using mux, so
 * it needs to wait"). Docs: docs/cold-storage.md.
 *
 *   GET /v1/models/{route or model}/status   one route (with each of its models) or one model
 *   GET /v1/status[?kind=video]               every route and model this key may use
 *
 * A model's status: where its weights are (`storage`: internal, moving_in with progress and ETA, external on the drive,
 * unavailable when the drive is not connected), whether it is loaded (`runtime`), how many requests are in flight on it
 * (`usage`: the caller's own and everyone else's, never who), and `ready` with `wait` saying why not and when to ask
 * again. On a gateway (Railway) a node's model is asked of the node, and the counts are this gateway's tenants'.
 */

interface ModelStatus {
  id: string; kind: string; ready: boolean;
  storage: Record<string, unknown> & { state: string };
  runtime: Record<string, unknown> & { state: string };
  usage: { yours: number; others: number };
  wait: Omit<Wait, "status_url" | "model"> | null;
}

const may = (t: Tenant, name: string, optIn: boolean) => mayUse(t, name, optIn);

/** Routes the tenant may use that have this model as a candidate: its status may be read through them. */
const viaRoute = (t: Tenant, id: string) => listRoutes().some((r) => r.candidates.includes(id) && may(t, r.name, routeOptIn(r)));

async function fromNode(m: Model): Promise<Partial<ModelStatus> | null> {
  const p = m.provider_id ? getProvider(m.provider_id) : undefined;
  if (!p || p.kind !== "mux" || !p.base_url) return null;
  try {
    const r = await fetch(`${p.base_url.replace(/\/$/, "")}/v1/models/${encodeURIComponent(m.upstream_model || m.id)}/status`, {
      headers: p.api_key ? { authorization: `Bearer ${p.api_key}` } : {}, signal: AbortSignal.timeout(4000),
    });
    if (!r.ok) return null;
    return (await r.json()) as Partial<ModelStatus>;
  } catch { return null; }
}

export async function modelStatus(m: Model, tenant: string): Promise<ModelStatus> {
  const here = usage(m.id, tenant);
  let storage: ModelStatus["storage"], runtime: ModelStatus["runtime"], others = here.others;
  if (m.backend === "node") {
    const n = await fromNode(m);
    storage = n?.storage ?? { state: "unknown" };
    runtime = n?.runtime ?? { state: getProvider(m.provider_id ?? "")?.status === "online" ? "unknown" : "offline" };
    // The node counts every one of this gateway's tenants as one ("yours" there): ours are split out here
    const nodeAll = (n?.usage?.yours ?? 0) + (n?.usage?.others ?? 0);
    const oursAll = here.yours + here.others;
    others = here.others + Math.max(0, nodeAll - oursAll);
  } else {
    storage = storageState(m);
    runtime = await runtimeOf(m);
  }
  const u = { yours: here.yours, others };
  // Another tenant makes this caller wait when nothing is left for it: a llama-server's slots all taken, a model
  // server's one job running (or a node's, as it says); a cloud API takes everyone
  let busyByOthers = false;
  if (others > 0 && runtime.state !== "remote") {
    busyByOthers = typeof runtime.slots === "number" ? Number(runtime.inflight ?? 0) >= runtime.slots : runtime.busy !== false;
  }
  let wait: ModelStatus["wait"] = null;
  const eta = typeof storage.eta_s === "number" ? Math.max(1, Math.min(600, storage.eta_s)) : undefined;
  if (storage.state === "unavailable") wait = { reason: "storage_offline" };
  else if (storage.state === "stuck") wait = { reason: "storage_error", message: String(storage.error ?? "") };
  else if (storage.state === "moving_in") wait = { reason: "moving_in", progress: (storage.progress as number) ?? null, ...(eta ? { retry_after_s: eta } : {}) };
  else if (storage.state === "external") wait = { reason: "external", ...(eta ? { retry_after_s: eta } : {}) };
  else if (config.role !== "gateway" && yieldedFor(m.id)) wait = { reason: "video_yield", message: `gave way to a video on ${yieldedFor(m.id)}; it loads again when the video ends`, retry_after_s: 60 };
  else if (busyByOthers) wait = { reason: "other_tenant", others, retry_after_s: 5 };
  else if (runtime.state === "loading") wait = { reason: "loading", retry_after_s: 5 };
  else if (runtime.state === "offline") wait = { reason: "storage_offline" };
  return { id: m.id, kind: m.kind, ready: !wait, storage, runtime, usage: u, wait };
}

async function routeStatus(r: Route, t: Tenant) {
  const ms = r.candidates.map((id) => getModel(id)).filter((m): m is Model => !!m && (m.enabled || (config.role !== "gateway" && !!yieldedFor(m.id))));
  const models = await Promise.all(ms.map((m) => modelStatus(m, t.id)));
  // A route is ready when one of its models is: the router falls back to it while another comes in or is busy
  const first = models.find((x) => x.ready);
  return { id: r.name, object: "route.status", kind: r.kind, ready: !!first, serves_now: first?.id ?? null, wait: first ? null : models[0]?.wait ?? null, models };
}

function who(req: FastifyRequest, reply: FastifyReply): Tenant | null {
  const w = authenticate(typeof req.headers.authorization === "string" ? req.headers.authorization.replace(/^Bearer\s+/i, "") : (req.headers["x-api-key"] as string | undefined) ?? "");
  if (!w) { void reply.code(401).send({ error: { message: "a mux API key is required", type: "invalid_api_key", code: 401 } }); return null; }
  return w.tenant;
}

export function registerStatus(app: FastifyInstance) {
  app.get("/v1/models/:name/status", async (req, reply) => {
    const t = who(req, reply);
    if (!t) return reply;
    const asked = decodeURIComponent((req.params as { name: string }).name).trim();
    const name = (t.aliases[asked] ?? asked).replace(/^mux\//, "");
    const r = getRoute(name);
    if (r && may(t, r.name, routeOptIn(r))) return routeStatus(r, t);
    const m = getModel(name) ?? listModels().find((x) => x.upstream_model === name && x.provider_id && (may(t, x.id, isOptIn(x)) || viaRoute(t, x.id)));
    if (m && m.enabled && (may(t, m.id, isOptIn(m)) || viaRoute(t, m.id))) return { object: "model.status", ...(await modelStatus(m, t.id)) };
    return reply.code(404).send({ error: { message: `no route or model ${asked} for this key`, type: "not_found", code: 404 } });
  });

  app.get("/v1/status", async (req, reply) => {
    const t = who(req, reply);
    if (!t) return reply;
    const kind = (req.query as { kind?: string }).kind;
    const routes = listRoutes().filter((r) => (!kind || r.kind === kind) && may(t, r.name, routeOptIn(r)));
    const seen = new Set(routes.flatMap((r) => r.candidates));
    const models = listModels().filter((m) => m.enabled && (!kind || m.kind === kind) && !seen.has(m.id) && may(t, m.id, isOptIn(m)));
    return {
      object: "status", node: config.name,
      routes: await Promise.all(routes.map((r) => routeStatus(r, t))),
      models: await Promise.all(models.map(async (m) => ({ object: "model.status", ...(await modelStatus(m, t.id)) }))),
      status_url: statusUrl("{name}"),
    };
  });
}
