import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// LoRAs through the Railway gateway (MUX_ROLE=gateway, src/api/loras.ts): it has no library, so /v1/loras goes on to the
// node as this gateway's tenant there with x-mux-lora-tenant naming the caller, an upload is streamed on, the list is
// narrowed to the caller's allowed routes, and the `loras` field rides on to the node's model by id; a node's
// lora_family_mismatch tries the route's next model, and loras_applied comes back as the node said it.
process.env.MUX_ROLE = "gateway";

test("gateway: /v1/loras and the loras field pass through to the node", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const seen: { method: string; path: string; headers: IncomingMessage["headers"]; body: string }[] = [];
  const node = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const body = Buffer.concat(chunks).toString("latin1");
    seen.push({ method: req.method ?? "", path: req.url ?? "", headers: req.headers, body });
    res.setHeader("content-type", "application/json");
    const send = (status: number, j?: unknown) => { res.statusCode = status; res.end(j === undefined ? undefined : JSON.stringify(j)); };
    if (req.headers.authorization !== "Bearer node-key") return send(401, { error: { type: "invalid_api_key", message: "no" } });
    if (req.url === "/v1/loras" && req.method === "GET") return send(200, { object: "list", data: [
      { id: "lora_img", family: "flux2", routes: ["image", "image-edit"], owner_tenant: req.headers["x-mux-lora-tenant"] },
      { id: "ltx-camera-dolly-in", family: "ltx2", routes: ["video-hq"], owner_tenant: null },
    ] });
    if (req.url === "/v1/loras/ltx-camera-dolly-in" && req.method === "GET") return send(200, { id: "ltx-camera-dolly-in", routes: ["video-hq"] });
    if (req.url === "/v1/loras" && req.method === "POST") return send(201, { id: "lora_up", family: "flux2", size_bytes: chunks.reduce((a, c) => a + c.length, 0) });
    if (req.url === "/v1/loras/lora_img" && req.method === "DELETE") return send(204);
    if (req.url?.startsWith("/v1/images/generations")) {
      const b = JSON.parse(body) as { model: string; loras: { id: string; scale: number }[] };
      if (b.model === "flux3-image-klein-q8") return send(400, { error: { type: "lora_family_mismatch", message: "lora_img is a FLUX.2 [klein] 4B LoRA" } });
      return send(200, { created: 1, data: [{ b64_json: "cG5n" }], loras_applied: b.loras.map((l) => ({ ...l, sha256: "ab" })) });
    }
    return send(404, { error: { type: "not_found", message: req.url } });
  });
  await new Promise<void>((r) => node.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(node.address() as AddressInfo).port}`;
  saveProvider({ id: "mac-studio", name: "Mac Studio", kind: "mux", base_url: base, api_key: "node-key", enabled: true, status: "online" });
  for (const id of ["flux2-klein-4b", "flux3-image-klein-q8"]) upsertModel({ id: `mac-studio/${id}`, backend: "node", kind: "image", provider_id: "mac-studio", upstream_model: id, base_url: `${base}/v1` });
  upsertModel({ id: "cloud-image", backend: "external", kind: "image", base_url: "https://example.invalid/v1", upstream_model: "gpt-image" });
  upsertRoute({ name: "image", kind: "image", strategy: "priority", candidates: ["mac-studio/flux2-klein-4b"] });
  upsertRoute({ name: "image-edit-hq", kind: "image", strategy: "priority", candidates: ["mac-studio/flux3-image-klein-q8", "mac-studio/flux2-klein-4b"] });
  upsertRoute({ name: "image-cloud", kind: "image", strategy: "priority", candidates: ["cloud-image"] });
  upsertRoute({ name: "video-hq", kind: "video", strategy: "priority", candidates: [] });
  upsertTenant({ id: "thread", name: "Thread", allowed: ["image", "image-edit-hq", "image-cloud"] });
  const T = { authorization: `Bearer ${createKey("thread", "t").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerLoras(app);
  try {
    // the list: from the node, as thread, narrowed to thread's routes (no video-hq here)
    const list = await app.inject({ method: "GET", url: "/v1/loras", headers: T });
    assert.equal(list.statusCode, 200, list.body);
    assert.deepEqual(list.json().data.map((l: { id: string }) => l.id), ["lora_img"]);
    assert.equal(seen.at(-1)!.headers["x-mux-lora-tenant"], "thread");
    assert.equal((await app.inject({ method: "GET", url: "/v1/loras/ltx-camera-dolly-in", headers: T })).statusCode, 404);
    // a caller cannot speak for another tenant: the gateway writes the header itself
    await app.inject({ method: "GET", url: "/v1/loras", headers: { ...T, "x-mux-lora-tenant": "blip" } });
    assert.equal(seen.at(-1)!.headers["x-mux-lora-tenant"], "thread");
    // an upload goes on as it came (multipart, every byte)
    const file = Buffer.alloc(300_000, 7);
    const b = "gwb";
    const payload = Buffer.concat([Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="x.safetensors"\r\n\r\n`), file, Buffer.from(`\r\n--${b}--\r\n`)]);
    const up = await app.inject({ method: "POST", url: "/v1/loras", headers: { ...T, "content-type": `multipart/form-data; boundary=${b}` }, payload });
    assert.equal(up.statusCode, 201, up.body);
    assert.equal(up.json().size_bytes, payload.length);
    assert.match(String(seen.at(-1)!.headers["content-type"]), /^multipart\/form-data; boundary=gwb/);
    assert.equal((await app.inject({ method: "DELETE", url: "/v1/loras/lora_img", headers: T })).statusCode, 204);
    assert.equal(seen.at(-1)!.headers["x-mux-lora-tenant"], "thread");

    // the field: on to the node by id, with the caller named; loras_applied back as the node said
    const gen = await app.inject({ method: "POST", url: "/v1/images/generations", headers: T, payload: { model: "image", prompt: "x", loras: [{ id: "lora_img", scale: 0.5 }] } });
    assert.equal(gen.statusCode, 200, gen.body);
    assert.deepEqual(gen.json().loras_applied, [{ id: "lora_img", scale: 0.5, sha256: "ab" }]);
    const sent = seen.at(-1)!;
    assert.deepEqual(JSON.parse(sent.body).loras, [{ id: "lora_img", scale: 0.5 }]);
    assert.equal(sent.headers["x-mux-lora-tenant"], "thread");
    // the route's first model says "wrong family": the next one on the route is tried, not a failure
    const hq = await app.inject({ method: "POST", url: "/v1/images/generations", headers: T, payload: { model: "image-edit-hq", prompt: "x", loras: [{ id: "lora_img", scale: 1 }] } });
    assert.equal(hq.statusCode, 200, hq.body);
    assert.equal(JSON.parse(seen.at(-1)!.body).model, "flux2-klein-4b");
    // a route with no model that takes LoRAs: lora_family_mismatch at once, never silently dropped
    const cloud = await app.inject({ method: "POST", url: "/v1/images/generations", headers: T, payload: { model: "image-cloud", prompt: "x", loras: [{ id: "lora_img" }] } });
    assert.equal(cloud.statusCode, 400);
    assert.equal(cloud.json().error.type, "lora_family_mismatch");
    // the limits are checked here too, before the node is asked
    const n = seen.length;
    const four = await app.inject({ method: "POST", url: "/v1/images/generations", headers: T, payload: { model: "image", prompt: "x", loras: [1, 2, 3, 4].map(() => ({ id: "lora_img" })) } });
    assert.equal(four.statusCode, 400);
    assert.equal(seen.length, n);
  } finally {
    await app.close();
    node.close();
  }
});
