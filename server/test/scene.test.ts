import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-scene-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";

const GLB = Buffer.from("glTF\x02\x00\x00\x00 kestrel-4417 red brick tower").toString("base64");
const CAMS = [{ id: "front", pos: [0, 1.6, 8], quat: [0, 0, 0, 1], focalMm: 35, sensorMm: [36, 24] }, { id: "side", pos: [8, 1.6, 0], quat: [0, 0.7071, 0, 0.7071], focalMm: 50, sensorMm: [36, 24] }];
const ASK = { glb_b64: GLB, cameras: CAMS, size: "1600x900", sky: { preset: "golden" }, dress: { ground: "grass", vegetation: 0.3, look: "kestrel-4417" }, quality: "draft", passes: ["colour", "depth"] };
const STATS = { seconds: 18.6, peak_gb: 6.2, samples: 32 };
const PICS: Record<string, Buffer> = { "colour:front": Buffer.from("\x89PNG colour front"), "colour:side": Buffer.from("\x89PNG colour side"), "depth:front": Buffer.from("\x89PNG depth16 front"), "depth:side": Buffer.from("\x89PNG depth16 side") };

const CLIP = Buffer.from("\x00\x00\x00\x18ftypisom grey performer");
const TAKE = { take: { fps: 24, seconds: 5, tracks: { jawOpen: [[0, 0], [2.5, 1, "easeOut"], [5, 0]], "head.yaw": [[0, 0], [5, 20]] } }, size: "768x1344", framing: "face", quality: "draft" };

// A scene server like server/scene/scene_server.py, with the same contract and jobs it numbers itself.
async function fakeSceneServer() {
  const state = { loaded: false, created: [] as Record<string, unknown>[], jobs: new Map<string, string>(), auth: [] as string[], busy: false, asked: [] as string[], need: null as number | null };
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    state.auth.push(req.headers.authorization ?? "");
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const [path, query] = (req.url ?? "").split("?");
    state.asked.push(req.url ?? "");
    if (req.method === "GET" && path === "/v1/models") return send(200, { object: "list", data: [{ id: "blender-test", route: "scene-render", loaded: state.loaded, need_gb: state.need ?? (state.loaded ? 0 : 8) }] });
    if (req.method === "POST" && path === "/v1/scenes/renders") {
      const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
      if (b.size === "1x1") return send(400, { error: { message: "size must be 64 to 4096 pixels a side", type: "invalid_request_error" } });
      if (state.busy) return send(429, { error: { message: "the Mac is busy: it has 3 GB of memory free and a scene render needs about 8 GB", type: "busy" } });
      state.created.push(b);
      const id = `up_${state.created.length}`;
      state.jobs.set(id, "queued");
      return send(202, { id, object: "scene.render", status: "queued", model: "scene-render" });
    }
    if (req.method === "POST" && path === "/v1/scenes/performances") {
      const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
      if ((b.take as Record<string, unknown>).tracks && "smile" in ((b.take as Record<string, unknown>).tracks as object)) return send(400, { error: { message: "take.tracks.smile is not a control", type: "invalid_request_error" } });
      if (state.busy) return send(429, { error: { message: "the Mac is busy: it has 3 GB of memory free and a performance render needs about 6 GB", type: "busy" } });
      state.created.push(b);
      const id = `perf_up_${state.created.length}`;
      state.jobs.set(id, "queued");
      return send(202, { id, object: "scene.performance", status: "queued", model: "scene-render" });
    }
    if (path.startsWith("/v1/scenes/motions")) {
      if (req.method === "GET" && path === "/v1/scenes/motions") return send(200, { object: "list", data: [{ id: "cmu-137_38", title: "Sexy Lady Walk", source: { kind: "cmu" }, q: new URLSearchParams(query ?? "").get("q") }] });
      if (req.method === "POST" && path === "/v1/scenes/motions/youtube-search") {
        const b = JSON.parse(Buffer.concat(chunks).toString() || "{}") as Record<string, unknown>;
        if (!b.q) return send(400, { error: { message: "q is required: words to search YouTube for, at most 200 characters", type: "invalid_request_error" } });
        return send(200, { object: "list", data: [{ id: "abcdefghij0", title: `${b.q} 0`, url: "https://www.youtube.com/watch?v=abcdefghij0" }] });
      }
      if (req.method === "POST" && path === "/v1/scenes/motions/learn") {
        const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
        if (b.end === 99) return send(400, { error: { message: "end - start must be at most 30 seconds", type: "invalid_request_error" } });
        state.created.push(b);
        const id = `motion_up_${state.created.length}`;
        state.jobs.set(id, "queued");
        return send(202, { id, object: "scene.motion_learn", status: "queued" });
      }
      const lm = /^\/v1\/scenes\/motions\/learn\/([^/]+)(?:\/(cancel))?$/.exec(path);
      if (lm && state.jobs.has(lm[1])) {
        if (lm[2]) { state.jobs.set(lm[1], "cancelled"); return send(200, { id: lm[1], status: "cancelled" }); }
        return send(200, { id: lm[1], object: "scene.motion_learn", status: "succeeded", progress: 1, stats: { motion_id: "learned-00112233aabbccdd", found: 118, of: 120 } });
      }
      const cm = /^\/v1\/scenes\/motions\/([^/]+)$/.exec(path);
      if (req.method === "GET" && cm && cm[1] === "cmu-137_38") return send(200, { format: "mux.motion/1", id: cm[1], fps: Number(new URLSearchParams(query ?? "").get("fps") ?? 24), frames: 2 });
      if (cm) return send(404, { error: { message: `no such motion: ${cm[1]}`, type: "not_found" } });
    }
    if (path.startsWith("/v1/scenes/bodies")) {
      if (req.method === "POST" && (path === "/v1/scenes/bodies/fit" || path === "/v1/scenes/bodies")) {
        const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
        const fit = path.endsWith("/fit");
        if (fit && (b.images_b64 as string[]).some((s) => s === "bad")) return send(400, { error: { message: "images_b64[0]: JPEG, PNG or WebP", type: "invalid_request_error" } });
        if (!fit && (b.targets as Record<string, unknown> | undefined)?.tail != null) return send(400, { error: { message: "unknown target tail", type: "invalid_request_error" } });
        state.created.push(b);
        const id = `${fit ? "bodyfit" : "body"}_up_${state.created.length}`;
        state.jobs.set(id, "queued");
        return send(202, { id, object: fit ? "scene.body_fit" : "scene.body", status: "queued", model: "scene-render" });
      }
      const bm = /^\/v1\/scenes\/bodies\/(?:(fit)\/)?([^/]+)(?:\/(glb|overlay|cancel))?$/.exec(path);
      if (bm && state.jobs.has(bm[2])) {
        if (bm[3] === "cancel") { state.jobs.set(bm[2], "cancelled"); return send(200, { id: bm[2], status: "cancelled" }); }
        if (bm[3] === "glb") { res.statusCode = 200; res.setHeader("content-type", "model/gltf-binary"); return res.end(Buffer.from("glTF body")); }
        if (bm[3] === "overlay") { res.statusCode = 200; res.setHeader("content-type", "image/jpeg"); return res.end(Buffer.from(`\xff\xd8 ${query}`)); }
        return send(200, bm[1] ? { id: bm[2], object: "scene.body_fit", status: "succeeded", progress: 1, result: { macros: { gender: 0.003 }, thread: { sex: 0.003 }, targets: { upperLegLength: 0.03 }, age_years: 26.3, measurements: { height_cm: 175.9 }, photos: [], overlays: [] } }
          : { id: bm[2], object: "scene.body", status: "succeeded", progress: 1, result: { morphs: ["dial:sex"], measurements: { height_cm: 165.9 }, bones: ["Root"], bytes: 9 } });
      }
      return send(404, { error: { message: "no such body job", type: "not_found" } });
    }
    const pm = /^\/v1\/scenes\/performances\/([^/]+)(?:\/(video|cancel))?$/.exec(path);
    if (pm && state.jobs.has(pm[1])) {
      if (pm[2] === "cancel") { state.jobs.set(pm[1], "cancelled"); return send(200, { id: pm[1], status: "cancelled" }); }
      if (pm[2] === "video") { res.statusCode = 200; res.setHeader("content-type", "video/mp4"); return res.end(CLIP); }
      state.jobs.set(pm[1], "succeeded");
      return send(200, { id: pm[1], object: "scene.performance", status: "succeeded", progress: 1, model: "scene-render", stats: { seconds: 61.2, peak_gb: 3.1, frames: 120 } });
    }
    const m = /^\/v1\/scenes\/renders\/([^/]+)(?:\/(colour|depth|cancel))?$/.exec(path);
    if (m && state.jobs.has(m[1])) {
      if (m[2] === "cancel") { state.jobs.set(m[1], "cancelled"); return send(200, { id: m[1], status: "cancelled" }); }
      if (m[2]) {
        const cam = new URLSearchParams(query ?? "").get("camera");
        if (!cam) return send(400, { error: { message: "camera=<id> names one of the render's cameras: front, side", type: "invalid_request_error" } });
        const pic = PICS[`${m[2]}:${cam}`];
        if (!pic) return send(404, { error: { message: "camera=<id> names one of the render's cameras: front, side", type: "not_found" } });
        res.statusCode = 200; res.setHeader("content-type", "image/png"); return res.end(pic);
      }
      state.jobs.set(m[1], "succeeded");
      return send(200, { id: m[1], object: "scene.render", status: "succeeded", progress: 1, model: "scene-render", cameras: ["front", "side"], stats: STATS });
    }
    send(404, { error: { message: "no such scene render (or it expired: renders are kept 1 hour)", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

async function setupLocal(id: string, url: string, sizeBytes = 0) {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  upsertModel({ id, backend: "external", kind: "scene-render", base_url: url, upstream_model: "blender-test", size_bytes: sizeBytes });
  upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: [id] });
}

test("scene-render: create, poll, each camera's colour and depth, and cancel through the gateway, as Thread does; only the tenant's own jobs", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const up = await fakeSceneServer();
  await setupLocal("s1", up.url);
  upsertTenant({ id: "thread-s", name: "Thread test", allowed: ["scene-render"] });
  upsertTenant({ id: "other-s", name: "Someone else" });
  upsertTenant({ id: "chat-only-s", name: "Chat only", allowed: ["agent"] });
  const thread = { authorization: `Bearer ${createKey("thread-s", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-s", "o").key}` };
  const chatOnly = { authorization: `Bearer ${createKey("chat-only-s", "c").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  try {
    const made = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: ASK });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-route"], "scene-render");
    assert.equal(made.headers["x-mux-model"], "s1");
    const job = JSON.parse(made.body);
    assert.match(job.id, /^scene_[0-9a-f]{24}$/);
    assert.equal(job.status, "queued");
    assert.equal(job.model, "scene-render", "the contract's model name");
    const sent = up.state.created[0];
    assert.equal(sent.model, "blender-test");
    assert.equal(sent.glb_b64, GLB, "the set goes on untouched");
    assert.deepEqual(sent.cameras, CAMS);
    assert.deepEqual(sent.dress, ASK.dress);

    const poll = await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}`, headers: thread });
    assert.equal(poll.statusCode, 200, poll.body);
    const p = JSON.parse(poll.body);
    assert.equal(p.id, job.id);
    assert.equal(p.status, "succeeded");
    assert.deepEqual(p.stats, STATS);
    for (const [key, body] of Object.entries(PICS)) {
      const [pass, cam] = key.split(":");
      const r = await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/${pass}?camera=${cam}`, headers: thread });
      assert.equal(r.statusCode, 200, `${key}: ${r.body}`);
      assert.equal(r.headers["content-type"], "image/png");
      assert.ok(r.rawPayload.equals(body), `${key} comes through byte for byte`);
    }
    assert.ok(up.state.asked.includes("/v1/scenes/renders/up_1/depth?camera=side"), "the camera goes on as asked");
    // The scene server's own answers come back as they were: no camera named, a camera it does not have
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/colour`, headers: thread })).statusCode, 400);
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/colour?camera=top`, headers: thread })).statusCode, 404);
    const cancel = await app.inject({ method: "POST", url: `/v1/scenes/renders/${job.id}/cancel`, headers: thread });
    assert.deepEqual(JSON.parse(cancel.body), { id: job.id, status: "cancelled" });

    // Someone else's key, no key, an id that never was, a pass that is not one
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}`, headers: other })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/depth?camera=front`, headers: other })).statusCode, 404);
    assert.equal((await app.inject({ method: "POST", url: `/v1/scenes/renders/${job.id}/cancel`, headers: other })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}` })).statusCode, 401);
    assert.equal((await app.inject({ method: "GET", url: "/v1/scenes/renders/scene_nope", headers: thread })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/normals?camera=front`, headers: thread })).statusCode, 404);
    assert.equal((await app.inject({ method: "POST", url: "/v1/scenes/renders", payload: ASK })).statusCode, 401);
    assert.equal((await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: chatOnly, payload: ASK })).statusCode, 403);

    // Bad input: 400 before any machine is asked, or the server's own 400 with its words
    const n = up.state.created.length;
    for (const bad of [{ cameras: CAMS }, { ...ASK, glb_b64: "" }, { ...ASK, cameras: [] }, { ...ASK, cameras: "front" }]) {
      const r = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: bad });
      assert.equal(r.statusCode, 400, r.body);
    }
    const badSize = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: { ...ASK, size: "1x1" } });
    assert.equal(badSize.statusCode, 400);
    assert.equal(JSON.parse(badSize.body).error.message, "size must be 64 to 4096 pixels a side");
    assert.equal(up.state.created.length, n);

    // The model by its own name reaches the same server
    const named = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: { ...ASK, model: "scene-render" } });
    assert.equal(named.statusCode, 202, named.body);

    // Nothing of the set or its words is kept in the request log; polls and pictures are not metered
    const logged = db.prepare("SELECT * FROM requests WHERE endpoint LIKE 'scene%'").all() as Record<string, unknown>[];
    assert.ok(logged.length >= 2, `${logged.length} logged`);
    assert.ok(!JSON.stringify(logged).includes("kestrel"), "the set's words are never logged");
    assert.ok(!JSON.stringify(logged).includes(GLB), "the GLB is never logged");
    assert.equal((db.prepare("SELECT COUNT(*) AS n FROM requests WHERE endpoint LIKE '%scene%' AND endpoint <> 'scene.render'").get() as { n: number }).n, 0);
  } finally {
    await app.close();
    up.close();
  }
});

test("scene-render: busy on the Mac (its memory, its queue) is 503 all_models_failed in words, with no cooldown; short of memory it is never asked", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { inCooldown } = await import("../src/router/health.js");
  const up = await fakeSceneServer();
  await setupLocal("sbusy", up.url);
  upsertTenant({ id: "busy-s", name: "Busy" });
  const h = { authorization: `Bearer ${createKey("busy-s", "b").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  try {
    up.state.busy = true;
    const r = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: ASK });
    assert.equal(r.statusCode, 503, r.body);
    const e = JSON.parse(r.body).error;
    assert.equal(e.type, "all_models_failed");
    assert.match(e.message, /no scene can be rendered now: the Mac is busy: it has 3 GB of memory free/);
    assert.equal(inCooldown("sbusy"), false, "busy is not failing");
    up.state.busy = false;
    assert.equal((await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: ASK })).statusCode, 202);

    // roomForService: a render that needs more than the Mac can free (its own need_gb) is refused before it is asked
    await setupLocal("smem", up.url, 8 * 1024 ** 3);
    up.state.need = 1e9;
    const before = up.state.created.length;
    const m = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: ASK });
    assert.equal(m.statusCode, 503, m.body);
    assert.match(JSON.parse(m.body).error.message, /is busy: not enough memory for smem: it needs about .* GB plus .* GB kept free, .* GB is free/);
    assert.equal(up.state.created.length, before, "the scene server was not asked");
    assert.equal(inCooldown("smem"), false);
  } finally {
    await app.close();
    up.close();
  }
});

test("scene-render: without the route the gateway says what to run; a 150 MB set fits the body limit", async () => {
  const Fastify = (await import("fastify")).default;
  const { registerGateway } = await import("../src/api/gateway.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { db } = await import("../src/db.js");
  const { upsertRoute } = await import("../src/models.js");
  upsertTenant({ id: "big-s", name: "Big" });
  const h = { authorization: `Bearer ${createKey("big-s", "b").key}`, "content-type": "application/json" };
  const app = Fastify({ bodyLimit: 1024 * 1024 });
  registerGateway(app);
  try {
    db.prepare("DELETE FROM routes WHERE name = 'scene-render'").run();
    const none = await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: ASK });
    assert.equal(none.statusCode, 503, none.body);
    assert.match(none.body, /deploy\/scene-render\.sh/);
    const big = Buffer.from(JSON.stringify({ ...ASK, glb_b64: "A".repeat(200 * 1024 * 1024) }));
    assert.notEqual((await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: big })).statusCode, 413, "a 150 MB GLB (200 MB of base64) is within the limit");
    assert.equal((await app.inject({ method: "POST", url: "/v1/scenes/renders", headers: h, payload: Buffer.alloc(210 * 1024 * 1024 + 1, 0x20) })).statusCode, 413);
  } finally {
    upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: [] });
    await app.close();
  }
});

test("scene-render: from the Railway gateway to the Mac node and on to its scene server, each with its own id", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { inCooldown } = await import("../src/router/health.js");
  const up = await fakeSceneServer();
  const node = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(node);
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  upsertModel({ id: "snode", backend: "external", kind: "scene-render", base_url: up.url, upstream_model: "blender-test" });
  upsertTenant({ id: "gateway-on-node-s", name: "the gateway" });
  const gwKey = createKey("gateway-on-node-s", "g").key;
  saveProvider({ id: "mac-s", name: "Mac test", kind: "mux", base_url: nodeUrl, api_key: gwKey, enabled: true, status: "online" });
  upsertModel({ id: "mac-s/snode", backend: "node", kind: "scene-render", provider_id: "mac-s", upstream_model: "snode", base_url: `${nodeUrl}/v1` });
  upsertTenant({ id: "thread-gw-s", name: "Thread" });
  const thread = { authorization: `Bearer ${createKey("thread-gw-s", "t").key}` };
  const gw = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(gw);
  try {
    upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: ["mac-s/snode", "snode"] });
    const made = await gw.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: ASK });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-model"], "mac-s/snode");
    const job = JSON.parse(made.body);
    assert.equal(job.model, "scene-render");
    assert.equal(up.state.created.at(-1)!.model, "blender-test");
    const poll = await gw.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}`, headers: thread });
    assert.equal(poll.statusCode, 200, poll.body);
    assert.equal(JSON.parse(poll.body).id, job.id);
    assert.deepEqual(JSON.parse(poll.body).stats, STATS);
    const depth = await gw.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}/depth?camera=side`, headers: thread });
    assert.equal(depth.statusCode, 200, depth.body);
    assert.ok(depth.rawPayload.equals(PICS["depth:side"]));
    const cancel = await gw.inject({ method: "POST", url: `/v1/scenes/renders/${job.id}/cancel`, headers: thread });
    assert.equal(JSON.parse(cancel.body).status, "cancelled");
    assert.ok(!up.state.auth.includes(thread.authorization), "the node is asked with the gateway's key, never the caller's");

    up.state.busy = true;
    const busy = await gw.inject({ method: "POST", url: "/v1/scenes/renders", headers: thread, payload: ASK });
    assert.equal(busy.statusCode, 503, busy.body);
    assert.equal(JSON.parse(busy.body).error.type, "all_models_failed");
    assert.match(JSON.parse(busy.body).error.message, /the Mac is busy/);
    assert.equal(inCooldown("mac-s/snode"), false);
    up.state.busy = false;
  } finally {
    await gw.close();
    await node.close();
    up.close();
  }
});

test("performances: create, poll, the clip and cancel, from the Railway gateway through the Mac node to the scene server; only the tenant's own", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const up = await fakeSceneServer();
  const node = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(node);
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  upsertModel({ id: "pnode", backend: "external", kind: "scene-render", base_url: up.url, upstream_model: "blender-test" });
  upsertTenant({ id: "gateway-on-node-p", name: "the gateway" });
  saveProvider({ id: "mac-p", name: "Mac test", kind: "mux", base_url: nodeUrl, api_key: createKey("gateway-on-node-p", "g").key, enabled: true, status: "online" });
  upsertModel({ id: "mac-p/pnode", backend: "node", kind: "scene-render", provider_id: "mac-p", upstream_model: "pnode", base_url: `${nodeUrl}/v1` });
  upsertTenant({ id: "thread-p", name: "Thread", allowed: ["scene-render"] });
  upsertTenant({ id: "other-p", name: "Someone else" });
  upsertTenant({ id: "chat-only-p", name: "Chat only", allowed: ["agent"] });
  const thread = { authorization: `Bearer ${createKey("thread-p", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-p", "o").key}` };
  const chatOnly = { authorization: `Bearer ${createKey("chat-only-p", "c").key}` };
  const gw = Fastify({ bodyLimit: 1024 * 1024 });
  registerGateway(gw);
  try {
    upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: ["mac-p/pnode"] });
    const made = await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: thread, payload: TAKE });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-route"], "scene-render");
    assert.equal(made.headers["x-mux-model"], "mac-p/pnode");
    const job = JSON.parse(made.body);
    assert.match(job.id, /^perf_[0-9a-f]{24}$/);
    assert.equal(job.model, "scene-render");
    const sent = up.state.created.at(-1)!;
    assert.deepEqual(sent.take, TAKE.take, "the take goes on untouched");
    assert.equal(sent.framing, "face");
    assert.equal(sent.model, "blender-test");
    // a full-body acting take: face tracks, a body motion and a body shape together, passed on untouched
    const ACT = { take: { ...TAKE.take, body: { motion: "cmu-142_18", rate: 1.25, on_spot: false }, body_shape: { macros: { gender: 0, height: 0.62 }, targets: { lowerLegLength: -0.08 } } }, size: "1344x768", framing: "full-body", quality: "final" };
    const act = await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: thread, payload: ACT });
    assert.equal(act.statusCode, 202, act.body);
    assert.deepEqual(up.state.created.at(-1)!.take, ACT.take);
    assert.equal(up.state.created.at(-1)!.framing, "full-body");

    const poll = await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}`, headers: thread });
    assert.equal(poll.statusCode, 200, poll.body);
    assert.equal(JSON.parse(poll.body).id, job.id);
    assert.equal(JSON.parse(poll.body).stats.frames, 120);
    const clip = await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}/video`, headers: thread });
    assert.equal(clip.statusCode, 200, clip.body);
    assert.equal(clip.headers["content-type"], "video/mp4");
    assert.ok(clip.rawPayload.equals(CLIP), "the clip comes through byte for byte");
    const cancel = await gw.inject({ method: "POST", url: `/v1/scenes/performances/${job.id}/cancel`, headers: thread });
    assert.deepEqual(JSON.parse(cancel.body), { id: job.id, status: "cancelled" });

    // only the tenant's own; a performance id is not a scene render's, nor the other way round
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}/video`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/renders/${job.id}`, headers: thread })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}` })).statusCode, 401);
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: chatOnly, payload: TAKE })).statusCode, 403);

    // bad input: 400 before the Mac is asked, or the scene server's own 400 in its words
    const n = up.state.created.length;
    for (const bad of [{}, { take: [] }, { take: { fps: 24 } }, { take: { fps: 24, seconds: 30 } }]) {
      const r = await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: thread, payload: bad });
      assert.equal(r.statusCode, 400, r.body);
    }
    assert.equal(up.state.created.length, n);
    const smile = await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: thread, payload: { take: { ...TAKE.take, tracks: { smile: [[0, 1]] } } } });
    assert.equal(smile.statusCode, 400);
    assert.equal(JSON.parse(smile.body).error.message, "take.tracks.smile is not a control");
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: { ...thread, "content-type": "application/json" }, payload: Buffer.alloc(8 * 1024 * 1024 + 1, 0x20) })).statusCode, 413);

    up.state.busy = true;
    const busy = await gw.inject({ method: "POST", url: "/v1/scenes/performances", headers: thread, payload: TAKE });
    assert.equal(busy.statusCode, 503, busy.body);
    assert.match(JSON.parse(busy.body).error.message, /no performance can be rendered now: the Mac is busy/);
    up.state.busy = false;

    const logged = db.prepare("SELECT * FROM requests WHERE endpoint = 'scene.performance'").all() as Record<string, unknown>[];
    assert.ok(logged.length >= 1);
    assert.ok(!JSON.stringify(logged).includes("jawOpen"), "the take is never logged");
  } finally {
    await gw.close();
    await node.close();
    up.close();
  }
});

test("motions: the library, YouTube's search and learning a motion, from the Railway gateway through the Mac node; only the tenant's own jobs", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const up = await fakeSceneServer();
  const node = Fastify({ bodyLimit: 80 * 1024 * 1024 });
  registerGateway(node);
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  upsertModel({ id: "mnode", backend: "external", kind: "scene-render", base_url: up.url, upstream_model: "blender-test" });
  upsertTenant({ id: "gateway-on-node-m", name: "the gateway" });
  saveProvider({ id: "mac-m", name: "Mac test", kind: "mux", base_url: nodeUrl, api_key: createKey("gateway-on-node-m", "g").key, enabled: true, status: "online" });
  upsertModel({ id: "mac-m/mnode", backend: "node", kind: "scene-render", provider_id: "mac-m", upstream_model: "mnode", base_url: `${nodeUrl}/v1` });
  upsertTenant({ id: "thread-m", name: "Thread", allowed: ["scene-render"] });
  upsertTenant({ id: "other-m", name: "Someone else" });
  upsertTenant({ id: "chat-only-m", name: "Chat only", allowed: ["agent"] });
  const thread = { authorization: `Bearer ${createKey("thread-m", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-m", "o").key}` };
  const chatOnly = { authorization: `Bearer ${createKey("chat-only-m", "c").key}` };
  const gw = Fastify({ bodyLimit: 1024 * 1024 });
  registerGateway(gw);
  try {
    upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: ["mac-m/mnode"] });
    const found = await gw.inject({ method: "GET", url: "/v1/scenes/motions?q=catwalk&limit=5&evil=1", headers: thread });
    assert.equal(found.statusCode, 200, found.body);
    assert.equal(JSON.parse(found.body).data[0].id, "cmu-137_38");
    assert.equal(JSON.parse(found.body).data[0].q, "catwalk");
    assert.ok(up.state.asked.includes("/v1/scenes/motions?q=catwalk&limit=5&model=blender-test"), "only the contract's query goes on");
    const clip = await gw.inject({ method: "GET", url: "/v1/scenes/motions/cmu-137_38?walk=1&seconds=5&fps=30", headers: thread });
    assert.equal(clip.statusCode, 200, clip.body);
    assert.deepEqual(JSON.parse(clip.body), { format: "mux.motion/1", id: "cmu-137_38", fps: 30, frames: 2 });
    assert.equal((await gw.inject({ method: "GET", url: "/v1/scenes/motions/cmu-1_01", headers: thread })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: "/v1/scenes/motions/..%2Fetc", headers: thread })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: "/v1/scenes/motions?q=walk" })).statusCode, 401);
    assert.equal((await gw.inject({ method: "GET", url: "/v1/scenes/motions?q=walk", headers: chatOnly })).statusCode, 403);

    const yt = await gw.inject({ method: "POST", url: "/v1/scenes/motions/youtube-search", headers: thread, payload: { q: "runway walk" } });
    assert.equal(yt.statusCode, 200, yt.body);
    assert.equal(JSON.parse(yt.body).data[0].title, "runway walk 0");
    const noQ = await gw.inject({ method: "POST", url: "/v1/scenes/motions/youtube-search", headers: thread, payload: {} });
    assert.equal(noQ.statusCode, 400);
    assert.match(JSON.parse(noQ.body).error.message, /^q is required/);

    const video = Buffer.from("\x00\x00\x00\x18ftypisom a walk").toString("base64");
    const made = await gw.inject({ method: "POST", url: "/v1/scenes/motions/learn", headers: thread, payload: { video_b64: video, name: "My walk" } });
    assert.equal(made.statusCode, 202, made.body);
    const job = JSON.parse(made.body);
    assert.match(job.id, /^motion_[0-9a-f]{24}$/);
    assert.equal(up.state.created.at(-1)!.video_b64, video, "the video goes on untouched");
    const poll = await gw.inject({ method: "GET", url: `/v1/scenes/motions/learn/${job.id}`, headers: thread });
    assert.equal(poll.statusCode, 200, poll.body);
    assert.equal(JSON.parse(poll.body).id, job.id);
    assert.equal(JSON.parse(poll.body).stats.motion_id, "learned-00112233aabbccdd");
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/motions/learn/${job.id}`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/performances/${job.id}`, headers: thread })).statusCode, 404);
    const cancel = await gw.inject({ method: "POST", url: `/v1/scenes/motions/learn/${job.id}/cancel`, headers: thread });
    assert.deepEqual(JSON.parse(cancel.body), { id: job.id, status: "cancelled" });

    const n = up.state.created.length;
    for (const bad of [{}, { video_b64: video, youtube_url: "https://youtu.be/dQw4w9WgXcQ" }, { youtube_url: "https://youtu.be/dQw4w9WgXcQ" }]) {
      const r = await gw.inject({ method: "POST", url: "/v1/scenes/motions/learn", headers: thread, payload: bad });
      assert.equal(r.statusCode, 400, r.body);
    }
    assert.equal(up.state.created.length, n, "bad input never reaches the Mac");
    const long = await gw.inject({ method: "POST", url: "/v1/scenes/motions/learn", headers: thread, payload: { youtube_url: "https://youtu.be/dQw4w9WgXcQ", start: 0, end: 99 } });
    assert.equal(long.statusCode, 400);
    assert.equal(JSON.parse(long.body).error.message, "end - start must be at most 30 seconds");
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/motions/learn", headers: { ...thread, "content-type": "application/json" }, payload: Buffer.alloc(70 * 1024 * 1024 + 1, 0x20) })).statusCode, 413);

    const logged = db.prepare("SELECT * FROM requests WHERE endpoint LIKE 'scene.motion%'").all() as Record<string, unknown>[];
    assert.ok(logged.length >= 4);
    assert.ok(!JSON.stringify(logged).includes(video), "the video is never logged");
  } finally {
    await gw.close();
    await node.close();
    up.close();
  }
});

test("bodies: a fit to photos and a shaped body GLB, from the Railway gateway through the Mac node; adults only, only the tenant's own jobs, photos never logged", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const up = await fakeSceneServer();
  const node = Fastify({ bodyLimit: 80 * 1024 * 1024 });
  registerGateway(node);
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  upsertModel({ id: "bnode", backend: "external", kind: "scene-render", base_url: up.url, upstream_model: "blender-test" });
  upsertTenant({ id: "gateway-on-node-b", name: "the gateway" });
  saveProvider({ id: "mac-b", name: "Mac test", kind: "mux", base_url: nodeUrl, api_key: createKey("gateway-on-node-b", "g").key, enabled: true, status: "online" });
  upsertModel({ id: "mac-b/bnode", backend: "node", kind: "scene-render", provider_id: "mac-b", upstream_model: "bnode", base_url: `${nodeUrl}/v1` });
  upsertTenant({ id: "thread-b", name: "Thread", allowed: ["scene-render"] });
  upsertTenant({ id: "other-b", name: "Someone else", allowed: ["scene-render"] });
  upsertTenant({ id: "chat-only-b", name: "Chat only", allowed: ["agent"] });
  const thread = { authorization: `Bearer ${createKey("thread-b", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-b", "o").key}` };
  const chatOnly = { authorization: `Bearer ${createKey("chat-only-b", "c").key}` };
  const gw = Fastify({ bodyLimit: 1024 * 1024 });
  registerGateway(gw);
  try {
    upsertRoute({ name: "scene-render", kind: "scene-render", strategy: "priority", candidates: ["mac-b/bnode"] });
    const photo = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.from(" lark-8812 face "), Buffer.alloc(2048)]).toString("base64");
    const ask = { images_b64: [photo, photo], hints: { height_cm: 176, age_years: 25 }, overlays: true };
    const made = await gw.inject({ method: "POST", url: "/v1/scenes/bodies/fit", headers: thread, payload: ask });
    assert.equal(made.statusCode, 202, made.body);
    const fit = JSON.parse(made.body);
    assert.match(fit.id, /^bodyfit_[0-9a-f]{24}$/);
    assert.equal(fit.object, "scene.body_fit");
    assert.deepEqual(up.state.created.at(-1)!.images_b64, [photo, photo], "the photos go on untouched");
    assert.equal(up.state.created.at(-1)!.model, "blender-test");
    const poll = await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${fit.id}`, headers: thread });
    assert.equal(poll.statusCode, 200, poll.body);
    assert.equal(JSON.parse(poll.body).id, fit.id);
    assert.equal(JSON.parse(poll.body).result.thread.sex, 0.003);
    const ov = await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${fit.id}/overlay?photo=1&view=side&x=../../etc`, headers: thread });
    assert.equal(ov.statusCode, 200, ov.body);
    assert.equal(ov.headers["content-type"], "image/jpeg");
    assert.ok(up.state.asked.some((u) => /\/overlay\?photo=1&view=side$/.test(u)), "only photo and view go on");
    for (const h of [other, chatOnly]) assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${fit.id}`, headers: h })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${fit.id}/overlay`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "POST", url: `/v1/scenes/bodies/fit/${fit.id}/cancel`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/${fit.id}`, headers: thread })).statusCode, 404, "a fit is not a body");
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${fit.id}` })).statusCode, 401);
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/bodies/fit", headers: chatOnly, payload: ask })).statusCode, 403);

    const built = await gw.inject({ method: "POST", url: "/v1/scenes/bodies", headers: thread, payload: { macros: { sex: 0.003, age: 0.51, european: 1 }, targets: { upperLegLength: 0.03 } } });
    assert.equal(built.statusCode, 202, built.body);
    const body = JSON.parse(built.body);
    assert.match(body.id, /^body_[0-9a-f]{24}$/);
    assert.deepEqual(up.state.created.at(-1)!.targets, { upperLegLength: 0.03 });
    const st = await gw.inject({ method: "GET", url: `/v1/scenes/bodies/${body.id}`, headers: thread });
    assert.equal(JSON.parse(st.body).result.morphs[0], "dial:sex");
    const glb = await gw.inject({ method: "GET", url: `/v1/scenes/bodies/${body.id}/glb`, headers: thread });
    assert.equal(glb.statusCode, 200);
    assert.equal(glb.headers["content-type"], "model/gltf-binary");
    assert.equal(glb.body, "glTF body");
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/${body.id}/glb`, headers: other })).statusCode, 404);
    assert.equal((await gw.inject({ method: "GET", url: `/v1/scenes/bodies/fit/${body.id}`, headers: thread })).statusCode, 404, "a body is not a fit");
    const cancel = await gw.inject({ method: "POST", url: `/v1/scenes/bodies/${body.id}/cancel`, headers: thread });
    assert.deepEqual(JSON.parse(cancel.body), { id: body.id, status: "cancelled" });

    const n = up.state.created.length;
    for (const [url, payload] of [["/v1/scenes/bodies/fit", { images_b64: [photo], hints: { age_years: 17 } }], ["/v1/scenes/bodies/fit", { images_b64: [photo], hints: { macros: { age: 0.2 } } }],
      ["/v1/scenes/bodies", { macros: { age: 0.3 } }]] as const) {
      const r = await gw.inject({ method: "POST", url, headers: thread, payload });
      assert.equal(r.statusCode, 422, r.body);
      assert.equal(JSON.parse(r.body).error.type, "age_floor");
    }
    for (const bad of [{}, { images_b64: [] }, { images_b64: [photo, photo, photo, photo, photo] }, { images_b64: [1] }]) {
      assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/bodies/fit", headers: thread, payload: bad })).statusCode, 400);
    }
    assert.equal(up.state.created.length, n, "refused input never reaches the Mac");
    const badPhoto = await gw.inject({ method: "POST", url: "/v1/scenes/bodies/fit", headers: thread, payload: { images_b64: ["bad"] } });
    assert.equal(badPhoto.statusCode, 400);
    assert.equal(JSON.parse(badPhoto.body).error.message, "images_b64[0]: JPEG, PNG or WebP", "the Mac's reason comes back");
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/bodies", headers: thread, payload: { targets: { tail: 1 } } })).statusCode, 400);
    assert.equal((await gw.inject({ method: "POST", url: "/v1/scenes/bodies", headers: { ...thread, "content-type": "application/json" }, payload: Buffer.alloc(64 * 1024 + 1, 0x20) })).statusCode, 413);

    const logged = db.prepare("SELECT * FROM requests WHERE endpoint LIKE 'scene.body%'").all() as Record<string, unknown>[];
    assert.ok(logged.length >= 6);
    assert.ok(!JSON.stringify(logged).includes(photo.slice(8, 60)) && !JSON.stringify(logged).includes("lark"), "nothing of a photo is logged");
  } finally {
    await gw.close();
    await node.close();
    up.close();
  }
});
