import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";

// Frame interpolation (route video-interpolate, RIFE 4.25 on the Mac: docs/video-interpolate.md): POST
// /v1/videos/interpolate with video_b64, video_url or source_video_id (the tenant's own mux video, e.g. a Wan clip), fps
// or factor, then the same GET /v1/videos/{id}, /content and /cancel as every video. Opt-in; the label stays on.

const WAN_MP4 = Buffer.from([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32, 1, 6, 1, 6]);
const SMOOTH_MP4 = Buffer.from([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32, 6, 0, 6, 0]);
const CLIP_B64 = Buffer.from("a 16 fps clip").toString("base64");

/** A video server like interpolate_server.py (POST /v1/videos/interpolate) or wan_server.py (generations). */
async function fakeServer(kind: "interpolate" | "wan") {
  const state = { created: [] as Record<string, unknown>[], jobs: new Set<string>() };
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const path = (req.url ?? "").split("?")[0];
    if (req.method === "GET" && path === "/v1/models") return send(200, { object: "list", data: [{ id: kind, loaded: false }] });
    if (req.method === "POST" && path === `/v1/videos/${kind === "interpolate" ? "interpolate" : "generations"}`) {
      const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
      if (kind === "interpolate" && b.fps === 120) return send(400, { error: { message: "at most 4x the clip's own 16 fps", type: "invalid_request_error" } });
      state.created.push(b);
      const id = `${kind}_${state.created.length}`;
      state.jobs.add(id);
      return send(202, { id, object: "video", status: "queued", model: kind === "interpolate" ? "rife-4.25" : "wan2.2-a14b" });
    }
    const m = /^\/v1\/videos\/([^/]+)(\/content|\/cancel)?$/.exec(path);
    if (m && state.jobs.has(m[1])) {
      if (m[2] === "/cancel") return send(200, { id: m[1], status: "cancelled" });
      if (m[2] === "/content") { res.setHeader("content-type", "video/mp4"); return res.end(kind === "interpolate" ? SMOOTH_MP4 : WAN_MP4); }
      return send(200, { id: m[1], object: "video", status: "succeeded", progress: 1, label_burned: true, stats: kind === "interpolate" ? { fps: 48 } : {} });
    }
    send(404, { error: { message: "not found", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("video-interpolate: video_b64 and source_video_id, only for tenants that opted in, the label kept on, not on the wrong path", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { db } = await import("../src/db.js");
  const rife = await fakeServer("interpolate");
  const wan = await fakeServer("wan");
  upsertModel({ id: "rife-local", backend: "external", kind: "video", base_url: rife.url, upstream_model: "rife-4.25", caps: { quality: 7, speed: 8, optIn: true } });
  upsertModel({ id: "wan-local", backend: "external", kind: "video", base_url: wan.url, upstream_model: "wan2.2-a14b", caps: { quality: 8, speed: 2, optIn: true } });
  upsertRoute({ name: "video-interpolate", kind: "video", strategy: "priority", candidates: ["rife-local"] });
  upsertRoute({ name: "video-wan-i", kind: "video", strategy: "priority", candidates: ["wan-local"] });
  upsertRoute({ name: "video", kind: "video", strategy: "priority", candidates: [] });
  upsertTenant({ id: "thread-ip", name: "Thread", allowed: ["+video-interpolate", "+video-wan-i"] });
  upsertTenant({ id: "other-ip", name: "Someone else", allowed: ["+video-interpolate", "+video-wan-i"] });
  upsertTenant({ id: "plain-ip", name: "No opt-in" });
  const thread = { authorization: `Bearer ${createKey("thread-ip", "t").key}` };
  const other = { authorization: `Bearer ${createKey("other-ip", "o").key}` };
  const plain = { authorization: `Bearer ${createKey("plain-ip", "p").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  try {
    const made = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: thread, payload: { model: "video-interpolate", video_b64: CLIP_B64, fps: 48 } });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-route"], "video-interpolate");
    assert.equal(made.headers["x-mux-model"], "rife-local");
    const job = JSON.parse(made.body);
    assert.match(job.id, /^video_[0-9a-f]{24}$/);
    assert.deepEqual(rife.state.created[0], { model: "rife-4.25", video_b64: CLIP_B64, fps: 48 });
    const poll = JSON.parse((await app.inject({ method: "GET", url: `/v1/videos/${job.id}`, headers: thread })).body);
    assert.equal(poll.stats.fps, 48);
    assert.equal(poll.label_burned, true);
    const content = await app.inject({ method: "GET", url: `/v1/videos/${job.id}/content`, headers: thread });
    assert.deepEqual(content.rawPayload, SMOOTH_MP4);
    assert.equal((await app.inject({ method: "GET", url: `/v1/videos/${job.id}`, headers: other })).statusCode, 404);

    // Chaining: a Wan clip (16 fps) this tenant made, made smooth by its id without sending it again; model defaults to the route
    const clip = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video-wan-i", prompt: "x" } });
    assert.equal(clip.statusCode, 202, clip.body);
    const clipId = JSON.parse(clip.body).id;
    const chained = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: thread, payload: { source_video_id: clipId, factor: 3 } });
    assert.equal(chained.statusCode, 202, chained.body);
    assert.deepEqual(rife.state.created.at(-1), { model: "rife-4.25", video_b64: WAN_MP4.toString("base64"), factor: 3 });
    const theirs = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: other, payload: { source_video_id: clipId } });
    assert.equal(theirs.statusCode, 404, theirs.body);

    // Opt-in: a tenant that did not name video-interpolate is refused, and nothing reaches the Mac
    const n = rife.state.created.length;
    const refused = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: plain, payload: { video_b64: CLIP_B64 } });
    assert.equal(refused.statusCode, 403, refused.body);

    for (const [payload, words] of [
      [{ video_b64: CLIP_B64, source_video_id: clipId }, /one of video_b64, video_url or source_video_id/],
      [{}, /one of video_b64/],
      [{ video_b64: CLIP_B64, factor: 5 }, /factor must be 2, 2.5, 3 or 4/],
      [{ video_b64: CLIP_B64, fps: "sixty" }, /fps must be a number/],
      [{ video_b64: CLIP_B64, label: false }, /label cannot be turned off/],
      [{ model: "video-wan-i", video_b64: CLIP_B64 }, /takes model video-interpolate/],
      [{ video_url: "http://127.0.0.1:1/clip.mp4" }, /public web/],
    ] as const) {
      const r = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: thread, payload });
      assert.equal(r.statusCode, 400, `${JSON.stringify(payload)}: ${r.body}`);
      assert.match(JSON.parse(r.body).error.message, words);
    }
    const wrongPath = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: thread, payload: { model: "video-interpolate", prompt: "x" } });
    assert.equal(wrongPath.statusCode, 400);
    assert.match(JSON.parse(wrongPath.body).error.message, /POST \/v1\/videos\/interpolate/);
    const upscalePath = await app.inject({ method: "POST", url: "/v1/videos/upscale", headers: thread, payload: { model: "video-interpolate", video_b64: CLIP_B64 } });
    assert.equal(upscalePath.statusCode, 400);
    // The server's own 400 comes back in its words
    const tooMuch = await app.inject({ method: "POST", url: "/v1/videos/interpolate", headers: thread, payload: { video_b64: CLIP_B64, fps: 120 } });
    assert.equal(tooMuch.statusCode, 400);
    assert.match(JSON.parse(tooMuch.body).error.message, /at most 4x/);
    assert.equal(rife.state.created.length, n);

    const logged = db.prepare("SELECT * FROM requests WHERE endpoint = 'openai.videos.interpolate'").all();
    assert.ok(logged.length >= 2);
    assert.ok(!JSON.stringify(logged).includes(CLIP_B64), "the clip is never logged");
  } finally {
    await app.close();
    rife.close();
    wan.close();
  }
});
