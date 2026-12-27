import { randomBytes, timingSafeEqual } from "node:crypto";
import { createWriteStream, mkdirSync, rmSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../config.js";
import {
  ADMIN_CALLER, addFromUrl, installBuiltins, addUpload, deleteLora, getLora, listLoras, loraCaller, loraDir, LORA_TENANT_HEADER, LORA_ADULT_HEADER, mayUseAdultLoras, MAX_LORA_BYTES, patchLora,
  type AddFields, type Lora, type LoraCaller,
} from "../loras.js";
import { getRoute, routeOptIn } from "../models.js";
import { listProviders, type Provider } from "../providers.js";
import { MuxError, toMuxError } from "../router/errors.js";
import { authenticate, mayUse, type Tenant } from "../tenants.js";

/**
 * /v1/loras (a tenant's key) and /api/admin/loras (the admin token): the LoRA library (src/loras.ts, docs/loras.md).
 * On the Mac they act on the library; on a gateway (Railway) every call goes on to the node that runs the models, as
 * this gateway's tenant there, with `x-mux-lora-tenant` naming the caller so the node keeps each tenant's LoRAs apart,
 * and an upload is streamed through (never held whole). The admin's calls go to the node's admin API.
 */

const bearer = (req: FastifyRequest) => {
  const h = req.headers;
  return (typeof h.authorization === "string" ? h.authorization.replace(/^Bearer\s+/i, "") : "") || (typeof h["x-api-key"] === "string" ? h["x-api-key"] : "");
};
const sendError = (reply: FastifyReply, e: unknown) => { const m = toMuxError(e); return reply.code(m.status === 499 ? 400 : m.status).send({ error: { message: m.message, type: m.type, code: m.status } }); };
const tokenOk = (a: string, b: string) => { const x = Buffer.from(a); const y = Buffer.from(b); return x.length === y.length && timingSafeEqual(x, y); };

/** The node a gateway sends LoRA calls to: MUX_LORA_NODE (a provider id or name), else the first mux node online. */
export function loraNode(): Provider | null {
  const want = process.env.MUX_LORA_NODE;
  const nodes = listProviders().filter((p) => p.kind === "mux" && p.enabled && (want ? p.id === want || p.name === want : true));
  return nodes.find((p) => p.status === "online") ?? nodes[0] ?? null;
}

// ── Uploads: multipart/form-data read as a stream, the `file` part straight to disk ─────────────────────────────

export interface Upload { fields: Record<string, string>; file?: { path: string; size: number; sha256: string; filename: string } }

/** Read a multipart body without holding it: text fields (≤ 64 KB each), and one `file` part written to `dir`. */
export async function readMultipart(body: AsyncIterable<Buffer>, contentType: string, dir: string): Promise<Upload> {
  const b = /boundary=(?:"([^"]+)"|([^;]+))/i.exec(contentType);
  if (!b) throw new MuxError(400, "invalid_request", "multipart without a boundary");
  const delim = Buffer.from(`\r\n--${b[1] ?? b[2]}`);
  const out: Upload = { fields: {} };
  let buf = Buffer.from("\r\n");   // so the first boundary looks like every other
  let state: "pre" | "head" | "body" | "end" = "pre";
  let part: { name: string; filename?: string; chunks?: Buffer[]; size: number; ws?: ReturnType<typeof createWriteStream>; hash?: ReturnType<typeof createHash>; path?: string } | null = null;
  const write = async (data: Buffer) => {
    if (!part || !data.length) return;
    part.size += data.length;
    if (part.ws) {
      if (part.size > MAX_LORA_BYTES) throw new MuxError(400, "too_large", "the file is over 2.5 GB");
      part.hash!.update(data);
      if (!part.ws.write(data)) await new Promise<void>((r) => part!.ws!.once("drain", () => r()));
    } else {
      if (part.size > 64 * 1024) throw new MuxError(400, "invalid_request", `field ${part.name} is too long`);
      part.chunks!.push(data);
    }
  };
  const close = async () => {
    if (!part) return;
    if (part.ws) {
      await new Promise<void>((res, rej) => part!.ws!.end((e?: Error | null) => (e ? rej(e) : res())));
      out.file = { path: part.path!, size: part.size, sha256: part.hash!.digest("hex"), filename: part.filename ?? "upload.safetensors" };
    } else out.fields[part.name] = Buffer.concat(part.chunks!).toString("utf8");
    part = null;
  };
  try {
    for await (const chunk of body) {
      buf = Buffer.concat([buf, chunk]);
      for (;;) {
        if (state === "pre" || state === "body") {
          const i = buf.indexOf(delim);
          if (i < 0) {
            const keep = Math.max(0, buf.length - delim.length);
            if (state === "body") await write(buf.subarray(0, keep));
            buf = buf.subarray(keep);
            break;
          }
          if (state === "body") { await write(buf.subarray(0, i)); await close(); }
          if (buf.length < i + delim.length + 2) break;
          const after = buf.subarray(i + delim.length, i + delim.length + 2).toString();
          buf = buf.subarray(i + delim.length + 2);
          state = after === "--" ? "end" : "head";
          continue;
        }
        if (state === "head") {
          const j = buf.indexOf("\r\n\r\n");
          if (j < 0) { if (buf.length > 16 * 1024) throw new MuxError(400, "invalid_request", "a part's headers are too long"); break; }
          const head = buf.subarray(0, j).toString("utf8");
          buf = buf.subarray(j + 4);
          const disp = /content-disposition:[^\r\n]*/i.exec(head)?.[0] ?? "";
          const name = /\bname="([^"]*)"/i.exec(disp)?.[1] ?? "";
          const filename = /\bfilename="([^"]*)"/i.exec(disp)?.[1];
          if (filename !== undefined && name === "file") {
            if (out.file) throw new MuxError(400, "invalid_request", "one file per upload");
            mkdirSync(dir, { recursive: true });
            const path = join(dir, `upload-${randomBytes(8).toString("hex")}.part`);
            part = { name, filename: filename.split(/[\\/]/).pop(), size: 0, ws: createWriteStream(path), hash: createHash("sha256"), path };
          } else part = { name, size: 0, chunks: [] };
          state = "body";
          continue;
        }
        break;   // end: the epilogue is ignored
      }
    }
    if (state !== "end") throw new MuxError(400, "invalid_request", "the multipart body ended early");
    return out;
  } catch (e) {
    const p = part as { ws?: { destroy(): void }; path?: string } | null;
    p?.ws?.destroy();
    if (p?.path) rmSync(p.path, { force: true });
    if (out.file) rmSync(out.file.path, { force: true });
    throw e;
  }
}

function fieldsOf(raw: Record<string, unknown>): AddFields {
  const s = (k: string) => (typeof raw[k] === "string" ? (raw[k] as string) : undefined);
  return {
    name: s("name"), notes: s("notes"), licence: s("licence") ?? s("license"), credit: s("credit"), kind: s("kind"), file: s("file"), revision: s("revision"), sha256: s("sha256"), id: s("id"),
    trigger_words: Array.isArray(raw.trigger_words) ? (raw.trigger_words as string[]) : s("trigger_words"),
    default_scale: typeof raw.default_scale === "number" ? raw.default_scale : s("default_scale"),
    tenants: Array.isArray(raw.tenants) ? (raw.tenants as string[]) : undefined,
    adult: raw.adult === true || raw.adult === "true",   // counts only from the admin (loras.ts baseRow)
  };
}

/** POST: JSON {url, …} or multipart with `file` (and the same fields). */
async function add(req: FastifyRequest, c: LoraCaller): Promise<{ code: number; body: unknown }> {
  const type = String(req.headers["content-type"] ?? "");
  if (/^multipart\/form-data/i.test(type)) {
    const up = await readMultipart(req.body as AsyncIterable<Buffer>, type, join(loraDir(), "tmp"));
    if (!up.file) {
      if (up.fields.url) return { code: 202, body: await addFromUrl(c, up.fields.url, fieldsOf(up.fields)) };
      throw new MuxError(400, "invalid_request", "an upload needs the `file` field (a .safetensors file)");
    }
    return { code: 201, body: addUpload(c, up.file.path, up.file.size, up.file.sha256, up.file.filename, fieldsOf(up.fields)) };
  }
  let raw: Record<string, unknown> = {};
  if (req.body && typeof (req.body as AsyncIterable<Buffer>)[Symbol.asyncIterator] === "function") {
    const chunks: Buffer[] = [];
    let n = 0;
    for await (const ch of req.body as AsyncIterable<Buffer>) { n += ch.length; if (n > 1024 * 1024) throw new MuxError(400, "invalid_request", "a JSON body of at most 1 MB; upload files as multipart"); chunks.push(ch); }
    try { raw = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"); } catch { throw new MuxError(400, "invalid_request", "the body is not JSON"); }
  } else raw = (req.body ?? {}) as Record<string, unknown>;
  if (typeof raw.url !== "string" || !raw.url) throw new MuxError(400, "invalid_request", "url (huggingface.co or civitai.com) is required, or upload the file as multipart `file`");
  return { code: 202, body: await addFromUrl(c, raw.url, fieldsOf(raw)) };
}

// ── On a gateway: everything goes on to the node ────────────────────────────────────────────────────────────────

/** A LoRA's routes this gateway's tenant may use: the node filters by the gateway's own tenant, this by the caller's. */
const openTo = (t: Pick<Tenant, "allowed">, l: Pick<Lora, "routes">) => l.routes.some((n) => { const r = getRoute(n); return mayUse(t, n, r ? routeOptIn(r) : false); });

async function toNode(req: FastifyRequest, reply: FastifyReply, path: string, as: { tenant?: Tenant; admin?: boolean }) {
  const node = loraNode();
  if (!node) throw new MuxError(503, "node_offline", "no mux node to keep LoRAs on");
  const headers: Record<string, string> = {};
  if (as.admin) headers.authorization = `Bearer ${node.admin_token ?? ""}`;
  else {
    headers.authorization = `Bearer ${node.api_key ?? ""}`; headers[LORA_TENANT_HEADER] = as.tenant!.id;
    if (mayUseAdultLoras(as.tenant)) headers[LORA_ADULT_HEADER] = "1";   // this caller opted in to adult LoRAs
  }
  const ct = req.headers["content-type"];
  let body: BodyInit | undefined;
  if (req.method === "POST" || req.method === "PATCH") {
    headers["content-type"] = String(ct ?? "application/json");
    // The upload is passed on as it arrives (a stream), never held here
    body = req.body && typeof (req.body as AsyncIterable<Buffer>)[Symbol.asyncIterator] === "function"
      ? (req.body as unknown as BodyInit) : JSON.stringify(req.body ?? {});
    if (req.headers["content-length"]) headers["content-length"] = String(req.headers["content-length"]);
  }
  let res: Response;
  try {
    res = await fetch(`${node.base_url}${as.admin ? "/api/admin" : "/v1"}/loras${path}`, { method: req.method, headers, body, duplex: "half", signal: AbortSignal.timeout(3_600_000) } as RequestInit);
  } catch (e) {
    throw new MuxError(502, "upstream_unreachable", `${node.name} did not answer: ${(e as Error).message}`);
  }
  const text = await res.text();
  let j: unknown = null;
  try { j = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
  if (res.ok && as.tenant && req.method === "GET" && j) {
    if (path === "") j = { ...(j as object), data: ((j as { data: Lora[] }).data ?? []).filter((l) => openTo(as.tenant!, l)) };
    else if (!openTo(as.tenant, j as Lora)) throw new MuxError(404, "lora_not_found", "no such LoRA for this key");
  }
  reply.code(res.status);
  return res.status === 204 ? reply.send() : reply.type(res.headers.get("content-type") ?? "application/json").send(j ?? text);
}

const streamParser = (sub: FastifyInstance) => {
  // Bodies arrive as streams: an upload of up to 2.5 GB is written to disk (or passed on) as it comes
  sub.removeAllContentTypeParsers();
  sub.addContentTypeParser("*", (_req, payload, done) => done(null, payload));
};

export function registerLoras(app: FastifyInstance) {
  // Tenants: their key
  app.register(async (sub) => {
    streamParser(sub);
    const who = (req: FastifyRequest) => {
      const w = authenticate(bearer(req));
      if (!w) throw new MuxError(401, "invalid_api_key", "a mux API key is required (Authorization: Bearer mux-sk-… or x-api-key)");
      const h = req.headers[LORA_TENANT_HEADER];
      const a = req.headers[LORA_ADULT_HEADER];
      return { tenant: w.tenant, caller: loraCaller(w.tenant, typeof h === "string" ? h : null, typeof a === "string" ? a : null) };
    };
    const gw = config.role === "gateway";
    sub.get("/v1/loras", async (req, reply) => {
      try { const w = who(req); return gw ? await toNode(req, reply, "", w) : { object: "list", data: listLoras(w.caller) }; } catch (e) { return sendError(reply, e); }
    });
    sub.get("/v1/loras/:id", async (req, reply) => {
      try {
        const w = who(req); const id = (req.params as { id: string }).id;
        if (gw) return await toNode(req, reply, `/${encodeURIComponent(id)}`, w);
        const l = getLora(w.caller, id);
        if (!l) throw new MuxError(404, "lora_not_found", `no LoRA ${id} for this key`);
        return l;
      } catch (e) { return sendError(reply, e); }
    });
    sub.post("/v1/loras", async (req, reply) => {
      try {
        const w = who(req);
        if (gw) return await toNode(req, reply, "", w);
        const out = await add(req, w.caller);
        return reply.code(out.code).send(out.body);
      } catch (e) { req.raw.resume(); return sendError(reply, e); }
    });
    sub.delete("/v1/loras/:id", async (req, reply) => {
      try {
        const w = who(req); const id = (req.params as { id: string }).id;
        if (gw) return await toNode(req, reply, `/${encodeURIComponent(id)}`, w);
        deleteLora(w.caller, id);
        return reply.code(204).send();
      } catch (e) { return sendError(reply, e); }
    });
  });
  // The admin: every LoRA, shared ones added and given to tenants
  app.register(async (sub) => {
    streamParser(sub);
    sub.addHook("onRequest", async (req, reply) => {
      if (!tokenOk(bearer(req), config.adminToken)) return reply.code(401).send({ error: "admin token required" });
    });
    const gw = config.role === "gateway";
    const id = (req: FastifyRequest) => (req.params as { id: string }).id;
    sub.get("/api/admin/loras", async (req, reply) => {
      try { return gw ? await toNode(req, reply, "", { admin: true }) : { object: "list", data: listLoras(ADMIN_CALLER) }; } catch (e) { return sendError(reply, e); }
    });
    sub.post("/api/admin/loras", async (req, reply) => {
      try {
        if (gw) return await toNode(req, reply, "", { admin: true });
        const out = await add(req, ADMIN_CALLER);
        return reply.code(out.code).send(out.body);
      } catch (e) { req.raw.resume(); return sendError(reply, e); }
    });
    // The built-in LoRAs (loras.ts BUILTIN_LORAS): fetched, pinned and hash-checked; 202 while they come. One selector,
    // `?set=` or a JSON body {"set"}: ltx-camera (default; "camera" too), wan-adult, hunyuan-adult, ltx-adult, klein-adult. Civitai's
    // key is never sent here: mux reads ~/.mux/civitai.env on each use (civitaiToken)
    sub.post("/api/admin/loras/builtins", async (req, reply) => {
      try {
        let set = (req.query as { set?: string }).set;
        if (gw) return await toNode(req, reply, `/builtins${set ? `?set=${encodeURIComponent(set)}` : ""}`, { admin: true });
        if (!set && req.body && typeof (req.body as AsyncIterable<Buffer>)[Symbol.asyncIterator] === "function") {
          const chunks: Buffer[] = [];
          for await (const ch of req.body as AsyncIterable<Buffer>) chunks.push(ch);
          try { set = (JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}") as { set?: string }).set; } catch { throw new MuxError(400, "invalid_request", "the body is not JSON"); }
        }
        return reply.code(202).send({ data: await installBuiltins((!set || set === "camera" ? "ltx-camera" : set) as never) });
      } catch (e) { return sendError(reply, e); }
    });
    sub.patch("/api/admin/loras/:id", async (req, reply) => {
      try {
        if (gw) return await toNode(req, reply, `/${encodeURIComponent(id(req))}`, { admin: true });
        const chunks: Buffer[] = [];
        for await (const ch of req.body as AsyncIterable<Buffer>) chunks.push(ch);
        return patchLora(id(req), JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"));
      } catch (e) { return sendError(reply, e instanceof SyntaxError ? new MuxError(400, "invalid_request", "the body is not JSON") : e); }
    });
    sub.delete("/api/admin/loras/:id", async (req, reply) => {
      try {
        if (gw) return await toNode(req, reply, `/${encodeURIComponent(id(req))}`, { admin: true });
        deleteLora(ADMIN_CALLER, id(req));
        return reply.code(204).send();
      } catch (e) { return sendError(reply, e); }
    });
  });
}
