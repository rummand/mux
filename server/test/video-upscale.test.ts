import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";

// Video upscaling (route video-upscale, Kandinsky VSR 2.0 on the Mac: docs/video-upscale.md): POST /v1/videos/upscale
// with video_b64, video_url (public web only) or source_video_id (the tenant's own mux video, e.g. an H3 clip), then
// the same GET /v1/videos/{id}, /content and /cancel as every video; through Railway to the Mac node too.

const H3_MP4 = Buffer.from([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32, 7, 7, 7]);
const BIG_MP4 = Buffer.from([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32, 9, 9, 9]);
const CLIP_B64 = Buffer.from("a portrait clip, 704x1280").toString("base64");

/** A video server like upscale_server.py (POST /v1/videos/upscale) or singularity_server.py (generations). */
async function fakeServer(kind: "upscale" | "h3") {
  const state = { created: [] as Record<string, unknown>[], jobs: new Set<string>() };
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const path = (req.url ?? "").split("?")[0];
    if (req.method === "GET" && path === "/v1/models") return send(200, { object: "list", data: [{ id: kind, loaded: false }] });
    if (req.method === "POST" && path === `/v1/videos/${kind === "upscale" ? "upscale" : "generations"}`) {
      const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
      if (b.factor === 4 && kind === "upscale") return send(400, { error: { message: "x4 would make this 704x1280 clip 2816x5120; the output is at most 2560 on its long side", type: "invalid_request_error" } });
      state.created.push(b);
      const id = `${kind}_${state.created.length}`;
      state.jobs.add(id);
      return send(202, { id, object: "video", status: "queued", model: kind === "upscale" ? "kandinsky-vsr-2" : "fasth3-omni-8step" });
    }
    const m = /^\/v1\/videos\/([^/]+)(\/content|\/cancel)?$/.exec(path);
    if (m && state.jobs.has(m[1])) {
      if (m[2] === "/cancel") return send(200, { id: m[1], status: "cancelled" });
      if (m[2] === "/content") { res.setHeader("content-type", "video/mp4"); return res.end(kind === "upscale" ? BIG_MP4 : H3_MP4); }
      return send(200, { id: m[1], object: "video", status: "succeeded", progress: 1, size: kind === "upscale" ? "1408x2560" : "704x1280" });
    }
    send(404, { error: { message: "not found", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("video-upscale: video_b64 and source_video_id on this Mac, only for tenants that opted in, and not on the wrong path", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const vsr = await fakeServer("upscale");
  const h3 = await fakeServer("h3");
  upsertModel({ id: "vsr-local", backend: "external", kind: "video", base_url: vsr.url, upstream_model: "kandinsky-vsr-2", caps: { quality: 8, speed: 2, optIn: true } });
  upsertModel({ id: "h3-local", backend: "external", kind: "video", base_url: h3.url, upstream_model: "fasth3-omni-8step", caps: { quality: 8, speed: 2, optIn: true } });
  upsertRoute({ name: "video-upscale", kind: "video", strategy: "priority", candidates: ["vsr-local"] });
  upsertRoute({ name: "video-h3", kind: "video", strategy: "priority", candidates: ["h3-local"] });
  upsertRoute({ name: "video", kind: "video", strategy: "priority", candidates: [] });
  upsertTenant({ id: "thread-up", name: "Thread", allowed: ["+video-upscale", "+video-h3"] });
  upsertTenant({ id: "other-up", name: "Someone else", allowed: ["+video-upscale", "+video-h3"] });
  upsertTenant({ id: "plain-up", name: "No opt-in" });
  const thread = { authorization: `Bearer ${createKey("thread-up", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-up", "o").key}` };
  const plain = { authorization: `Bearer ${createKey("plain-up", "p").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  try {
    // A clip sent as base64: the upscaler gets it with its own model name and the factor
    const made = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { model: "video-upscale", video_b64: CLIP_B64, factor: 2, seed: 4 } });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-route"], "video-upscale");
    assert.equal(made.headers["x-mux-model"], "vsr-local");
    const job = JSON.parse(made.body);
    assert.match(job.id, /^video_[0-9a-f]{24}$/);
    assert.deepEqual(vsr.state.created[0], { model: "kandinsky-vsr-2", video_b64: CLIP_B64, factor: 2, seed: 4 });
    const poll = await app.inject({ method: "GET", url: `/v1/videos/${job.id}`, headers: thread });
    assert.equal(JSON.parse(poll.body).size, "1408x2560");
    const content = await app.inject({ method: "GET", url: `/v1/videos/${job.id}/content`, headers: thread });
    assert.deepEqual(content.rawPayload, BIG_MP4);
    assert.equal((await app.inject({ method: "GET", url: `/v1/videos/${job.id}`, headers: other })).statusCode, 404);
    assert.equal(JSON.parse((await app.inject({ method: "POST", url: `/v1/videos/${job.id}/cancel`, headers: thread })).body).status, "cancelled");

    // Chaining: an H3 clip this tenant made, upscaled by its id without sending it again
    const clip = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video-h3", prompt: "x", size: "352x640", x2: true } });
    assert.equal(clip.statusCode, 202, clip.body);
    const clipId = JSON.parse(clip.body).id;
    const chained = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { source_video_id: clipId } });
    assert.equal(chained.statusCode, 202, chained.body);
    assert.deepEqual(vsr.state.created.at(-1), { model: "kandinsky-vsr-2", video_b64: H3_MP4.toString("base64") }, "the H3 clip's mp4 goes to the upscaler");
    // Someone else's clip is not theirs to upscale
    const theirs = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: other, payload: { source_video_id: clipId } });
    assert.equal(theirs.statusCode, 404, theirs.body);
    assert.match(JSON.parse(theirs.body).error.message, /source_video_id/);

    // Opt-in: a tenant that did not name video-upscale is refused, and nothing reaches the Mac
    const n = vsr.state.created.length;
    const refused = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: plain, payload: { video_b64: CLIP_B64 } });
    assert.equal(refused.statusCode, 403, refused.body);

    // What is wrong is said before any machine is asked
    for (const [payload, words] of [
      [{ video_b64: CLIP_B64, source_video_id: clipId }, /one of video_b64, video_url or source_video_id/],
      [{}, /one of video_b64/],
      [{ video_b64: CLIP_B64, factor: 3 }, /factor must be 2 or 4/],
      [{ model: "video-h3", video_b64: CLIP_B64 }, /takes model video-upscale/],
      [{ video_url: "http://127.0.0.1:1/clip.mp4" }, /public web/],
      [{ video_url: "file:///etc/passwd" }, /http\(s\)/],
    ] as const) {
      const r = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload });
      assert.equal(r.statusCode, 400, `${JSON.stringify(payload)}: ${r.body}`);
      assert.match(JSON.parse(r.body).error.message, words);
    }
    const wrongPath = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video-upscale", prompt: "x" } });
    assert.equal(wrongPath.statusCode, 400);
    assert.match(JSON.parse(wrongPath.body).error.message, /POST \/v1\/videos\/upscale/);
    // The upscaler's own 400 (x4 too big) comes back in its words
    const tooBig = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { video_b64: CLIP_B64, factor: 4 } });
    assert.equal(tooBig.statusCode, 400);
    assert.match(JSON.parse(tooBig.body).error.message, /at most 2560/);
    assert.equal(vsr.state.created.length, n);
    // The opt-in model never answers the plain video route
    const viaVideo = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video", prompt: "x" } });
    assert.notEqual(viaVideo.statusCode, 202);
    assert.equal(vsr.state.created.length, n);

    // Clips are never logged
    const logged = db.prepare("SELECT * FROM requests WHERE endpoint = 'openai.videos.upscale'").all();
    assert.ok(logged.length >= 2);
    assert.ok(!JSON.stringify(logged).includes(CLIP_B64), "the clip is never logged");
  } finally {
    await app.close();
    vsr.close();
    h3.close();
  }
});

test("video-upscale: video_url is fetched (redirects followed, each checked), never past its size", async () => {
  const { fetchVideo, UPSCALE_MAX_BYTES } = await import("../src/router/video.js");
  const srv = createServer((req, res) => {
    if (req.url === "/go") { res.statusCode = 302; res.setHeader("location", "/clip.mp4"); return res.end(); }
    if (req.url === "/clip.mp4") { res.setHeader("content-type", "video/mp4"); return res.end(H3_MP4); }
    if (req.url === "/huge") { res.setHeader("content-length", String(UPSCALE_MAX_BYTES + 1)); return res.end(); }
    if (req.url === "/loop") { res.statusCode = 302; res.setHeader("location", "/loop"); return res.end(); }
    res.statusCode = 404; res.end();
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${(srv.address() as AddressInfo).port}`;
  const signal = new AbortController().signal;
  const open = () => false;   // the fixture is on loopback: here it counts as public
  try {
    assert.deepEqual(await fetchVideo(`${base}/go`, signal, open), H3_MP4);
    await assert.rejects(fetchVideo(`${base}/huge`, signal, open), (e: Error & { status?: number }) => e.status === 413);
    await assert.rejects(fetchVideo(`${base}/nothing`, signal, open), /HTTP 404/);
    await assert.rejects(fetchVideo(`${base}/loop`, signal, open), /redirects more than 5/);
    // A redirect to a private address is refused like the address itself
    let first = true;
    const onlyFirst = () => { if (first) { first = false; return false; } return true; };
    await assert.rejects(fetchVideo(`${base}/go`, signal, onlyFirst), /public web/);
  } finally {
    srv.close();
  }
});

test("video-upscale: from Railway to the Mac node; a source made on the node is passed by its id, not its bytes", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveProvider } = await import("../src/providers.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const vsr = await fakeServer("upscale");
  const h3 = await fakeServer("h3");
  // The node: a mux whose models are the two video servers; the gateway is its tenant, opted in to both by name
  const node = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(node);
  const atNode: Record<string, unknown>[] = [];
  node.addHook("preHandler", async (req) => { if (req.url === "/v1/videos/upscale") atNode.push(req.body as Record<string, unknown>); });
  await node.listen({ port: 0, host: "127.0.0.1" });
  const nodeUrl = `http://127.0.0.1:${(node.server.address() as AddressInfo).port}`;
  const optIn = { quality: 8, speed: 2, optIn: true };
  upsertModel({ id: "vsr-node", backend: "external", kind: "video", base_url: vsr.url, upstream_model: "kandinsky-vsr-2", caps: optIn });
  upsertModel({ id: "h3-node", backend: "external", kind: "video", base_url: h3.url, upstream_model: "fasth3-omni-8step", caps: optIn });
  upsertTenant({ id: "gateway-up", name: "the gateway", allowed: ["+vsr-node", "+h3-node"] });
  saveProvider({ id: "mac-up", name: "Mac", kind: "mux", base_url: nodeUrl, api_key: createKey("gateway-up", "g").key, enabled: true, status: "online" });
  upsertModel({ id: "mac-up/vsr-node", backend: "node", kind: "video", provider_id: "mac-up", upstream_model: "vsr-node", base_url: `${nodeUrl}/v1`, caps: optIn });
  upsertModel({ id: "mac-up/h3-node", backend: "node", kind: "video", provider_id: "mac-up", upstream_model: "h3-node", base_url: `${nodeUrl}/v1`, caps: optIn });
  upsertRoute({ name: "video-upscale", kind: "video", strategy: "priority", candidates: ["mac-up/vsr-node"] });
  upsertRoute({ name: "video-h3", kind: "video", strategy: "priority", candidates: ["mac-up/h3-node"] });
  upsertTenant({ id: "thread-rw", name: "Thread", allowed: ["+video-upscale", "+video-h3"] });
  const thread = { authorization: `Bearer ${createKey("thread-rw", "t").key}` };
  const gw = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(gw);
  try {
    const direct = await gw.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { video_b64: CLIP_B64 } });
    assert.equal(direct.statusCode, 202, direct.body);
    assert.equal(direct.headers["x-mux-model"], "mac-up/vsr-node");
    assert.deepEqual(vsr.state.created.at(-1), { model: "kandinsky-vsr-2", video_b64: CLIP_B64 });

    const clip = await gw.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video-h3", prompt: "x" } });
    assert.equal(clip.statusCode, 202, clip.body);
    const chained = await gw.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { source_video_id: JSON.parse(clip.body).id, factor: 2 } });
    assert.equal(chained.statusCode, 202, chained.body);
    const sent = atNode.at(-1)!;
    assert.equal(sent.video_b64, undefined, "Railway does not carry the clip down and up again");
    assert.match(String(sent.source_video_id), /^video_[0-9a-f]{24}$/);
    assert.notEqual(sent.source_video_id, JSON.parse(clip.body).id, "the node's own id for the clip");
    assert.equal(sent.model, "vsr-node");
    // The node read the H3 clip itself (from its own job), and the upscaler got its bytes
    assert.deepEqual(vsr.state.created.at(-1), { model: "kandinsky-vsr-2", factor: 2, video_b64: H3_MP4.toString("base64") });
    const job = JSON.parse(chained.body);
    const content = await gw.inject({ method: "GET", url: `/v1/videos/${job.id}/content`, headers: thread });
    assert.equal(content.statusCode, 200);
    assert.deepEqual(content.rawPayload, BIG_MP4);
    const status = await gw.inject({ method: "GET", url: "/v1/models/video-upscale/status", headers: thread });
    assert.equal(status.statusCode, 200, status.body);
    assert.ok(JSON.stringify(JSON.parse(status.body)).includes("mac-up/vsr-node"), status.body);
  } finally {
    await gw.close();
    await node.close();
    vsr.close();
    h3.close();
  }
});
