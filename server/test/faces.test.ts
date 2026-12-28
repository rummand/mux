import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-faces-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";

const REF = Buffer.from("a picture of the reference face").toString("base64");
const CAND = Buffer.from("a picture of a training candidate").toString("base64");

// A faces server like server/faces/faces_server.py, the same contract, but careless: it also sends an embedding and a
// picture back, which mux must never pass on.
async function fakeFacesServer() {
  const state = { bodies: [] as Record<string, unknown>[], paths: [] as string[], auth: [] as string[] };
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    state.auth.push(req.headers.authorization ?? "");
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const path = (req.url ?? "").split("?")[0];
    if (req.method === "GET" && (path === "/v1/models" || path === "/health")) return send(200, { object: "list", data: [{ id: "faces-test", route: "faces", loaded: true }] });
    const b = JSON.parse(Buffer.concat(chunks).toString() || "{}") as Record<string, unknown>;
    state.bodies.push(b);
    state.paths.push(path);
    if (path === "/v1/faces/compare") {
      if ((b.reference as string[])[0] === "bm8=") return send(422, { error: { message: "no face was found in any reference picture", type: "no_reference_face" } });
      return send(200, {
        object: "faces.compare", model: "faces-test", min_face_px: b.min_face_px ?? 40, embedding: [0.1, 0.2], models: { score: "arcface-r50-webface600k", adaface: "adaface-ir101-webface12m", features: "1k3d68", landmarks: "x" },
        reference: { images: 1, used: 1, consistency: null, adaface_consistency: null, features: { turned: false, ratios: [1.7] }, under_age_suspected: false, mean_embedding: [0.3], faces: [{ faces_found: 1, best_face_box: [1, 2, 3, 4], face_px: 300, est_age: 30, age_confidence: "high", under_age_suspected: false, score: 1, adaface: 1, yaw: 0.01, turned: false, landmarks: [[1, 2]], quality: { det_score: 0.9, blur: 400, sharp: true }, embedding: [0.5] }] },
        candidates: (b.candidates as string[]).map((_, i) => i === 1
          ? { index: i, faces_found: 1, score: 0.31, adaface: 0.4, features: { yaw: 0.3, turned: true, comparable: false, diff_pct: { face_width: 9 } }, best_face_box: [5, 6, 70, 80], face_px: 64, est_age: 19.5, age_confidence: "medium", under_age_suspected: true, quality: { det_score: 0.8, blur: 120, sharp: true }, normed_embedding: [0.9], crop_b64: CAND }
          : { index: i, faces_found: 2, score: 0.52, adaface: 0.58, features: { yaw: 0.02, turned: false, comparable: true, landmarks: [[1, 2]], diff_pct: { face_width: 2.1, jaw_width: -1, face_length: 0, nose_length: 3.3, nose_width: -4, mouth_width: 1, lip_thickness: 12.5, eye_size: -2, eye_opening: -30, brow_height: 5, brow_arch: 0.4, ratio_face_width: 1.7 } },
              best_face_box: [10, 20, 210, 260], face_px: 200, est_age: 31.2, age_confidence: "high", under_age_suspected: false, quality: { det_score: 0.91, blur: 500, sharp: true }, embedding: [0.7], name: "someone" }),
        stats: { images: 1 + (b.candidates as string[]).length, faces: 3, ms: 120, ms_per_face: 40 },
      });
    }
    if (path === "/v1/faces/analyze") {
      return send(200, { object: "faces.analyze", model: "faces-test", min_face_px: 40, images: (b.images as string[]).map((_, i) => ({ index: i, faces_found: 1, faces: [{ box: [1, 1, 99, 99], face_px: 98, est_age: 40, age_confidence: "medium", under_age_suspected: false, quality: { det_score: 0.9, blur: 80, sharp: true }, embedding: [1] }] })), stats: { images: 1, faces: 1, ms: 30, ms_per_face: 30 } });
    }
    send(404, { error: { message: "not found", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

async function setupLocal(id: string, url: string) {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  upsertModel({ id, backend: "external", kind: "faces", base_url: url, upstream_model: "faces-test", caps: { quality: 6, speed: 7, optIn: true } });
  upsertRoute({ name: "faces", kind: "faces", strategy: "priority", candidates: [id] });
}

const keysIn = (o: unknown): string[] => (o && typeof o === "object" ? Object.entries(o).flatMap(([k, v]) => [k, ...keysIn(v)]) : []);

test("faces: opt-in only; compare and analyze as Thread calls them; no embedding, picture or extra field comes back; nothing logged", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const up = await fakeFacesServer();
  await setupLocal("faces-local", up.url);
  upsertTenant({ id: "thread-f", name: "Thread test", allowed: ["+faces"] });
  upsertTenant({ id: "everything-f", name: "Everything but opt-ins" });
  upsertTenant({ id: "chat-only-f", name: "Chat only", allowed: ["agent"] });
  const thread = { authorization: `Bearer ${createKey("thread-f", "t").key}` };
  const everything = { authorization: `Bearer ${createKey("everything-f", "e").key}` };
  const chatOnly = { authorization: `Bearer ${createKey("chat-only-f", "c").key}` };
  const app = Fastify();
  registerGateway(app);
  try {
    const c = await app.inject({ method: "POST", url: "/v1/faces/compare", headers: thread, payload: { reference: [REF], candidates: [CAND, `data:image/jpeg;base64,${CAND}`], min_face_px: 48, metadata: { note: "dropped" } } });
    assert.equal(c.statusCode, 200, c.body);
    assert.equal(c.headers["x-mux-route"], "faces");
    assert.equal(c.headers["x-mux-model"], "faces-local");
    const j = JSON.parse(c.body);
    assert.equal(j.object, "faces.compare");
    assert.equal(j.candidates.length, 2);
    assert.deepEqual(j.candidates[0], {
      index: 0, faces_found: 2, score: 0.52, adaface: 0.58,
      features: { yaw: 0.02, turned: false, comparable: true, diff_pct: { face_width: 2.1, jaw_width: -1, face_length: 0, nose_length: 3.3, nose_width: -4, mouth_width: 1, lip_thickness: 12.5, eye_size: -2, eye_opening: -30, brow_height: 5, brow_arch: 0.4 } },
      best_face_box: [10, 20, 210, 260], face_px: 200, est_age: 31.2, age_confidence: "high", under_age_suspected: false, quality: { det_score: 0.91, blur: 500, sharp: true },
    });
    assert.equal(j.candidates[1].under_age_suspected, true);
    // a turned head: its differences are not passed on even if a server sent some
    assert.deepEqual(j.candidates[1].features, { yaw: 0.3, turned: true, comparable: false, diff_pct: null });
    assert.equal(j.reference.faces[0].score, 1);
    assert.equal(j.reference.faces[0].adaface, 1);
    assert.deepEqual(j.reference.features, { turned: false });
    assert.deepEqual(j.models, { score: "arcface-r50-webface600k", adaface: "adaface-ir101-webface12m", features: "1k3d68" });
    const keys = keysIn(j);
    for (const k of ["embedding", "normed_embedding", "mean_embedding", "crop_b64", "name", "landmarks", "ratios", "ratio_face_width"]) assert.ok(!keys.includes(k), `${k} never leaves mux`);
    assert.ok(!c.body.includes(CAND), "no picture comes back");
    // Only the pictures and min_face_px went on, a data: prefix taken off; the model by its upstream name
    const sent = up.state.bodies.at(-1)!;
    assert.deepEqual(Object.keys(sent).sort(), ["candidates", "min_face_px", "model", "reference"]);
    assert.deepEqual(sent.candidates, [CAND, CAND]);
    assert.equal(sent.model, "faces-test");
    assert.equal(up.state.paths.at(-1), "/v1/faces/compare");

    const a = await app.inject({ method: "POST", url: "/v1/faces/analyze", headers: thread, payload: { image: CAND } });
    assert.equal(a.statusCode, 200, a.body);
    const aj = JSON.parse(a.body);
    assert.equal(aj.images[0].faces[0].est_age, 40);
    assert.ok(!keysIn(aj).includes("embedding"));
    assert.deepEqual(up.state.bodies.at(-1)!.images, [CAND]);

    // Opt-in: a tenant allowed everything still may not, nor one restricted to chat; no key at all is 401
    const ev = await app.inject({ method: "POST", url: "/v1/faces/compare", headers: everything, payload: { reference: [REF], candidates: [CAND] } });
    assert.equal(ev.statusCode, 403, ev.body);
    assert.equal(JSON.parse(ev.body).error.type, "faces_not_enabled");
    assert.equal((await app.inject({ method: "POST", url: "/v1/faces/analyze", headers: chatOnly, payload: { image: CAND } })).statusCode, 403);
    assert.equal((await app.inject({ method: "POST", url: "/v1/faces/compare", payload: { reference: [REF], candidates: [CAND] } })).statusCode, 401);
    // /v1/models lists the route only to the tenant that opted in
    const listed = (h: Record<string, string>) => app.inject({ method: "GET", url: "/v1/models", headers: h }).then((r) => (JSON.parse(r.body).data as { id: string }[]).map((m) => m.id));
    assert.ok((await listed(thread)).includes("faces"));
    assert.ok(!(await listed(everything)).includes("faces"));

    // Checked here before any machine is asked
    const n = up.state.bodies.length;
    for (const bad of [{ candidates: [CAND] }, { reference: [REF, REF, REF, REF], candidates: [CAND] }, { reference: [REF], candidates: Array(65).fill(CAND) }, { reference: [REF], candidates: [42] }, { reference: [REF], candidates: [CAND], min_face_px: 2 }, { images: [] }]) {
      const url = "images" in bad ? "/v1/faces/analyze" : "/v1/faces/compare";
      const r = await app.inject({ method: "POST", url, headers: thread, payload: bad });
      assert.equal(r.statusCode, 400, `${JSON.stringify(bad).slice(0, 80)}: ${r.body}`);
    }
    assert.equal(up.state.bodies.length, n, "nothing bad was sent on");
    // The server's own refusal keeps its type
    const noFace = await app.inject({ method: "POST", url: "/v1/faces/compare", headers: thread, payload: { reference: ["bm8="], candidates: [CAND] } });
    assert.equal(noFace.statusCode, 422, noFace.body);
    assert.equal(JSON.parse(noFace.body).error.type, "no_reference_face");

    // Nothing of the pictures is kept in the request log
    const logged = db.prepare("SELECT * FROM requests WHERE endpoint LIKE 'faces.%'").all() as Record<string, unknown>[];
    assert.ok(logged.length >= 3, `${logged.length} logged`);
    assert.ok(!JSON.stringify(logged).includes(REF) && !JSON.stringify(logged).includes(CAND), "pictures are never logged");
    for (const row of logged) for (const k of ["body_req", "body_res", "response", "request_body", "response_body"]) assert.ok(!String(row[k] ?? "").includes("0.52"), `scores are never logged (${k})`);
  } finally {
    await app.close();
    up.close();
  }
});

test("faces: without the route the caller hears faces_unavailable (Thread's cue for its fallback)", async () => {
  const Fastify = (await import("fastify")).default;
  const { registerGateway } = await import("../src/api/gateway.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { upsertRoute } = await import("../src/models.js");
  upsertTenant({ id: "thread-none-f", name: "T", allowed: ["+faces"] });
  const h = { authorization: `Bearer ${createKey("thread-none-f", "t").key}` };
  const app = Fastify();
  registerGateway(app);
  try {
    upsertRoute({ name: "faces", kind: "faces", strategy: "priority", candidates: [] });
    const r = await app.inject({ method: "POST", url: "/v1/faces/compare", headers: h, payload: { reference: [REF], candidates: [CAND] } });
    assert.equal(r.statusCode, 503, r.body);
    assert.equal(JSON.parse(r.body).error.type, "faces_unavailable");
  } finally {
    await app.close();
  }
});

test("faces: from the Railway gateway to the Mac node and its faces server, with the gateway's key", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const up = await fakeFacesServer();
  const node = Fastify();
  registerGateway(node);
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  upsertModel({ id: "fnode", backend: "external", kind: "faces", base_url: up.url, upstream_model: "faces-test", caps: { optIn: true } });
  upsertTenant({ id: "gateway-on-node-f", name: "the gateway", allowed: ["+fnode"] });
  saveProvider({ id: "mac-f", name: "Mac test", kind: "mux", base_url: nodeUrl, api_key: createKey("gateway-on-node-f", "g").key, enabled: true, status: "online" });
  upsertModel({ id: "mac-f/fnode", backend: "node", kind: "faces", provider_id: "mac-f", upstream_model: "fnode", base_url: `${nodeUrl}/v1`, caps: { optIn: true } });
  upsertTenant({ id: "thread-gw-f", name: "Thread", allowed: ["+faces"] });
  const thread = { authorization: `Bearer ${createKey("thread-gw-f", "t").key}` };
  const gw = Fastify();
  registerGateway(gw);
  try {
    upsertRoute({ name: "faces", kind: "faces", strategy: "priority", candidates: ["mac-f/fnode"] });
    const r = await gw.inject({ method: "POST", url: "/v1/faces/compare", headers: thread, payload: { reference: [REF], candidates: [CAND] } });
    assert.equal(r.statusCode, 200, r.body);
    assert.equal(r.headers["x-mux-model"], "mac-f/fnode");
    assert.equal(JSON.parse(r.body).candidates[0].score, 0.52);
    assert.ok(!keysIn(JSON.parse(r.body)).includes("embedding"));
    assert.ok(!up.state.auth.includes(thread.authorization), "the node is asked with the gateway's key, never the caller's");
  } finally {
    await gw.close();
    await node.close();
    up.close();
  }
});
