import { createReadStream } from "node:fs";
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../config.js";
import { loraCaller, LORA_ADULT_HEADER, LORA_TENANT_HEADER, mayUseAdultLoras } from "../loras.js";
import { bases, cancelTraining, createTraining, getTraining, LIMITS, listTrainings, mayTrain, pickCheckpoint, samplePath, TRAIN_BASES } from "../lora-training.js";
import { MuxError, toMuxError } from "../router/errors.js";
import { authenticate, type Tenant } from "../tenants.js";
import { loraNode } from "./loras.js";

/**
 * /v1/loras/trainings (docs/lora-training.md). On the Mac they act on the trainings (src/lora-training.ts); on a gateway
 * (Railway) every call goes on to the node as this gateway's tenant there, with `x-mux-lora-tenant` naming the caller,
 * the body streamed through as it arrives, and a sample picture passed back as bytes. The gateway checks first that
 * its caller may train (its own tenant list); the node checks its `gateway-…` tenant and keeps each caller apart.
 */

const bearer = (req: FastifyRequest) => {
  const h = req.headers;
  return (typeof h.authorization === "string" ? h.authorization.replace(/^Bearer\s+/i, "") : "") || (typeof h["x-api-key"] === "string" ? h["x-api-key"] : "");
};
const sendError = (reply: FastifyReply, e: unknown) => { const m = toMuxError(e); return reply.code(m.status === 499 ? 400 : m.status).send({ error: { message: m.message, type: m.type, code: m.status } }); };

async function readJson(req: FastifyRequest): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  let n = 0;
  for await (const ch of req.body as AsyncIterable<Buffer>) {
    n += ch.length;
    if (n > LIMITS.maxBody) throw new MuxError(413, "too_large", "a training body of at most 400 MB");
    chunks.push(ch);
  }
  try { const v = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"); if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error(); return v; }
  catch { throw new MuxError(400, "invalid_request", "the body is not a JSON object"); }
}

async function toNode(req: FastifyRequest, reply: FastifyReply, path: string, tenant: Tenant) {
  const node = loraNode();
  if (!node) throw new MuxError(503, "node_offline", "no mux node to train on");
  const headers: Record<string, string> = { authorization: `Bearer ${node.api_key ?? ""}`, [LORA_TENANT_HEADER]: tenant.id };
  if (mayUseAdultLoras(tenant)) headers[LORA_ADULT_HEADER] = "1";
  let body: BodyInit | undefined;
  if (req.method === "POST") {
    headers["content-type"] = String(req.headers["content-type"] ?? "application/json");
    if (req.headers["content-length"]) headers["content-length"] = String(req.headers["content-length"]);
    body = req.body as unknown as BodyInit;   // streamed on, never held here
  }
  let res: Response;
  try {
    res = await fetch(`${node.base_url}/v1/loras/trainings${path}`, { method: req.method, headers, body, duplex: "half", signal: AbortSignal.timeout(600_000) } as RequestInit);
  } catch (e) { throw new MuxError(502, "upstream_unreachable", `${node.name} did not answer: ${(e as Error).message}`); }
  const type = res.headers.get("content-type") ?? "application/json";
  reply.code(res.status).type(type);
  if (type.startsWith("image/")) return reply.send(Buffer.from(await res.arrayBuffer()));
  const text = await res.text();
  try { return reply.send(JSON.parse(text)); } catch { return reply.send(text); }
}

export function registerLoraTraining(app: FastifyInstance) {
  app.register(async (sub) => {
    sub.removeAllContentTypeParsers();
    sub.addContentTypeParser("*", (_req, payload, done) => done(null, payload));
    const gw = config.role === "gateway";
    const who = (req: FastifyRequest) => {
      const w = authenticate(bearer(req));
      if (!w) throw new MuxError(401, "invalid_api_key", "a mux API key is required (Authorization: Bearer mux-sk-… or x-api-key)");
      const h = req.headers[LORA_TENANT_HEADER];
      return { tenant: w.tenant, caller: loraCaller(w.tenant, typeof h === "string" ? h : null, null) };
    };
    // A gateway's tenant may train only when its own list lets it (the caller's list was checked on the gateway)
    const may = (t: Tenant) => { if (!mayTrain(t)) throw new MuxError(403, "route_not_allowed", "this key may not train LoRAs (it needs lora-training)"); };
    const id = (req: FastifyRequest) => encodeURIComponent((req.params as { id: string }).id);

    sub.get("/v1/loras/trainings/bases", async (req, reply) => {
      try { const w = who(req); may(w.tenant); return gw ? await toNode(req, reply, "/bases", w.tenant) : { object: "list", data: bases() }; } catch (e) { return sendError(reply, e); }
    });
    sub.get("/v1/loras/trainings", async (req, reply) => {
      try { const w = who(req); may(w.tenant); return gw ? await toNode(req, reply, "", w.tenant) : { object: "list", data: listTrainings(w.caller) }; } catch (e) { return sendError(reply, e); }
    });
    sub.post("/v1/loras/trainings", async (req, reply) => {
      try {
        const w = who(req); may(w.tenant);
        if (gw) return await toNode(req, reply, "", w.tenant);
        const body = await readJson(req);
        const base = TRAIN_BASES.find((b) => b.id === body.base);
        if (base && !mayTrain(w.tenant, base)) throw new MuxError(403, "route_not_allowed", `this key may not use ${base.routes[0]}, the route ${base.id} serves`);
        return reply.code(202).send(createTraining({ tenant: w.tenant, caller: w.caller, body }));
      } catch (e) { req.raw.resume(); return sendError(reply, e); }
    });
    sub.get("/v1/loras/trainings/:id", async (req, reply) => {
      try { const w = who(req); may(w.tenant); return gw ? await toNode(req, reply, `/${id(req)}`, w.tenant) : getTraining(w.caller, (req.params as { id: string }).id); } catch (e) { return sendError(reply, e); }
    });
    sub.post("/v1/loras/trainings/:id/cancel", async (req, reply) => {
      try {
        const w = who(req); may(w.tenant);
        if (gw) return await toNode(req, reply, `/${id(req)}/cancel`, w.tenant);
        req.raw.resume();
        return cancelTraining(w.caller, (req.params as { id: string }).id);
      } catch (e) { return sendError(reply, e); }
    });
    // A checkpoint into the library (POST, optional JSON body {default_scale}): the LoRA it gives is used like any
    sub.post("/v1/loras/trainings/:id/checkpoints/:step", async (req, reply) => {
      try {
        const w = who(req); may(w.tenant);
        const p = req.params as { id: string; step: string };
        if (gw) return await toNode(req, reply, `/${id(req)}/checkpoints/${encodeURIComponent(p.step)}`, w.tenant);
        let body: Record<string, unknown> = {};
        try { body = await readJson(req); } catch (e) { if ((e as MuxError).type === "too_large") throw e; body = {}; }
        return pickCheckpoint(w.caller, p.id, p.step, body);
      } catch (e) { req.raw.resume(); return sendError(reply, e); }
    });
    sub.get("/v1/loras/trainings/:id/samples/:file", async (req, reply) => {
      try {
        const w = who(req); may(w.tenant);
        const p = req.params as { id: string; file: string };
        if (gw) return await toNode(req, reply, `/${id(req)}/samples/${encodeURIComponent(p.file)}`, w.tenant);
        const file = samplePath(w.caller, p.id, p.file);   // before the reply's type is set: a refusal is JSON
        return reply.type("image/jpeg").header("cache-control", "private, max-age=3600").send(createReadStream(file));
      } catch (e) { return sendError(reply, e); }
    });
  });
}
