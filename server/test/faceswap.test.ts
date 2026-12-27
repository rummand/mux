import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-faceswap-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";

const SRC = Buffer.from("the source face picture").toString("base64");
const TGT = Buffer.from("the target picture").toString("base64");
const OUT = Buffer.from("the swapped picture").toString("base64");

// A swap server like server/faceswap/faceswap_server.py: the same contract
async function fakeSwapServer() {
  const bodies: Record<string, unknown>[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const path = (req.url ?? "").split("?")[0];
    if (req.method === "GET") return send(200, { data: [{ id: "faceswap", loaded: true }] });
    const b = JSON.parse(Buffer.concat(chunks).toString() || "{}") as Record<string, unknown>;
    bodies.push(b);
    if (path !== "/v1/faces/swap") return send(404, { error: { type: "not_found", message: path } });
    if (b.target === SRC) return send(422, { error: { type: "no_face", message: "no face in target" } });
    send(200, { image: OUT, faces_found: 1, swapped: 1, model: b.swap_model ?? "hyperswap_1a", restore: b.restore ?? 0, timing: { total_ms: 5 } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { bodies, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("face swap: opt-in only (+face-swap); the swapper travels as swap_model; the server's error types come through; images never logged", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { db } = await import("../src/db.js");
  const up = await fakeSwapServer();
  upsertModel({ id: "faceswap", backend: "external", kind: "faceswap", base_url: up.url, upstream_model: "faceswap", caps: { quality: 8, speed: 8, optIn: true } });
  upsertRoute({ name: "face-swap", kind: "faceswap", strategy: "priority", candidates: ["faceswap"] });
  upsertTenant({ id: "thread-s", name: "Thread test", allowed: ["+face-swap"] });
  upsertTenant({ id: "everything-s", name: "Everything but opt-ins" });
  const thread = { authorization: `Bearer ${createKey("thread-s", "t").key}` };
  const everything = { authorization: `Bearer ${createKey("everything-s", "e").key}` };
  const app = Fastify();
  registerGateway(app);
  try {
    const r = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: thread, payload: { source: SRC, target: TGT, model: "hyperswap_1c", restore: 0.3 } });
    assert.equal(r.statusCode, 200, r.body);
    assert.equal(r.headers["x-mux-route"], "face-swap");
    const j = JSON.parse(r.body);
    assert.equal(j.image, OUT);
    assert.equal(j.model, "hyperswap_1c");
    assert.equal(up.bodies[0].swap_model, "hyperswap_1c");
    assert.equal(up.bodies[0].model, "faceswap", "the upstream gets its own model id; the swapper is swap_model");

    const plain = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: thread, payload: { source: SRC, target: TGT } });
    assert.equal(plain.statusCode, 200, plain.body);
    assert.equal(up.bodies[1].swap_model, undefined);

    // From a gateway in front: model is this machine's model id, the swapper already in swap_model
    const fwd = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: thread, payload: { source: SRC, target: TGT, model: "faceswap", swap_model: "inswapper" } });
    assert.equal(fwd.statusCode, 200, fwd.body);
    assert.equal(up.bodies[2].swap_model, "inswapper");

    const bad = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: thread, payload: { source: SRC, target: TGT, model: "nope" } });
    assert.equal(bad.statusCode, 400);
    assert.equal(JSON.parse(bad.body).error.type, "invalid_request");

    const noFace = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: thread, payload: { source: SRC, target: SRC } });
    assert.equal(noFace.statusCode, 422, noFace.body);
    assert.equal(JSON.parse(noFace.body).error.type, "no_face");

    const denied = await app.inject({ method: "POST", url: "/v1/faces/swap", headers: everything, payload: { source: SRC, target: TGT } });
    assert.equal(denied.statusCode, 403, "a tenant allowed everything still needs +face-swap named");

    const logged = JSON.stringify(db.prepare("SELECT * FROM requests WHERE endpoint = 'faces.swap'").all());
    assert.ok(logged.length > 2, "the requests are counted");
    assert.ok(!logged.includes(SRC) && !logged.includes(TGT) && !logged.includes(OUT), "images are never logged");
  } finally {
    up.close();
    await app.close();
  }
});
