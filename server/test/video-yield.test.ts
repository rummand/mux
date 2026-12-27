import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { chmodSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-yield-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";
// A stand-in llama-server: answers /health and chat on the --port mux gives it, holds nothing
const fakeLlama = join(dir, "llama-server");
writeFileSync(fakeLlama, `#!${process.execPath}
const a = process.argv; const port = Number(a[a.indexOf("--port") + 1]); const id = a[a.indexOf("--alias") + 1];
require("node:http").createServer((req, res) => { req.resume(); req.on("end", () => {
  res.setHeader("content-type", "application/json");
  if (req.url === "/health") return res.end('{"status":"ok"}');
  res.end(JSON.stringify({ id: "c", object: "chat.completion", model: id, choices: [{ index: 0, message: { role: "assistant", content: "hi from " + id }, finish_reason: "stop" }], usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } }));
}); }).listen(port, "127.0.0.1");
`);
chmodSync(fakeLlama, 0o755);
process.env.MUX_LLAMA_SERVER = fakeLlama;

// A video server like server/video/wan_server.py: needs 48 GB free to load, jobs it numbers itself, /admin/unload
async function fakeVideo() {
  const state = { loaded: false, jobs: new Map<string, string>(), unloads: 0, created: 0 };
  const srv = createServer(async (req: IncomingMessage, res) => {
    for await (const _ of req) void _;
    const send = (code: number, o: unknown) => { res.statusCode = code; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(o)); };
    const path = (req.url ?? "").split("?")[0];
    const running = [...state.jobs.values()].filter((s) => s === "queued" || s === "running").length;
    if (req.method === "GET" && path === "/v1/models") return send(200, { data: [{ id: "wan-test", loaded: state.loaded, busy: running > 0, jobs: running, can_unload: true, ...(state.loaded ? {} : { need_gb: 48 }) }] });
    if (req.method === "POST" && path === "/admin/unload") {
      if (running) return send(409, { unloaded: false, busy: true, reason: "a job" });
      if (state.loaded) state.unloads++;
      state.loaded = false;
      return send(200, { unloaded: true });
    }
    if (req.method === "POST" && path === "/v1/videos/generations") {
      const id = `up_${++state.created}`;
      state.jobs.set(id, "queued");
      state.loaded = true;
      return send(202, { id, object: "video", status: "queued", model: "wan-test" });
    }
    const m = /^\/v1\/videos\/([^/]+)$/.exec(path);
    if (m && state.jobs.has(m[1])) return send(200, { id: m[1], status: state.jobs.get(m[1]) });
    send(404, { error: { message: "no such video", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

const until = async (ok: () => boolean, what: string, ms = 8000) => {
  const t = Date.now();
  while (!ok()) { if (Date.now() - t > ms) throw new Error(`timed out waiting: ${what}`); await new Promise((r) => setTimeout(r, 50)); }
};

test("video yield: a big video job switches the chat model off and unloads it, chat uses the next candidate, and it comes back when the job ends", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute, getModel } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveSettings, db } = await import("../src/db.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerAdmin } = await import("../src/admin/routes.js");
  const mgr = await import("../src/runtime/manager.js");
  const GB = 1024 ** 3;
  const weights = join(dir, "w.gguf");
  writeFileSync(weights, "gguf");
  const v = await fakeVideo();
  // The Mac: 20 GB free with the chat model loaded, 48.5 GB without (it holds ~28.5)
  mgr.setGovernorMeterForTests(async () => (mgr.isLoaded("qwen-big") ? 20 : 48.5));
  upsertModel({ id: "qwen-big", backend: "llamacpp", kind: "chat", path: weights, size_bytes: GB, ctx: 8192, pinned: true, caps: { memGb: 1 } });
  upsertModel({ id: "qwen-small", backend: "llamacpp", kind: "chat", path: weights, size_bytes: GB, ctx: 8192, caps: { memGb: 1 } });
  upsertModel({ id: "wan-local", backend: "external", kind: "video", base_url: v.url, upstream_model: "wan-test", size_bytes: 72 * GB });
  upsertRoute({ name: "agent", kind: "chat", strategy: "priority", candidates: ["qwen-big", "qwen-small"] });
  upsertRoute({ name: "video-wan", kind: "video", strategy: "priority", candidates: ["wan-local"] });
  upsertTenant({ id: "yield-test", name: "Yield test" });
  const auth = { authorization: `Bearer ${createKey("yield-test", "t").key}` };
  const admin = { authorization: "Bearer admin-token" };
  saveSettings({ memoryHeadroomGb: 0, governorMinHotSec: 0, videoYieldModels: ["qwen-big"], videoYieldMinGb: 40, videoYieldDrainS: 1, videoYieldWaitS: 2, videoYieldForce: false });
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerAdmin(app);
  const clip = () => app.inject({ method: "POST", url: "/v1/videos/generations", headers: auth, payload: { model: "video-wan", prompt: "a red bicycle", seconds: 2 } });
  const chat = () => app.inject({ method: "POST", url: "/v1/chat/completions", headers: auth, payload: { model: "agent", messages: [{ role: "user", content: "hi" }] } });
  try {
    await mgr.warm("qwen-big");
    assert.ok(mgr.isLoaded("qwen-big"));

    // videoYieldForce off: a request in flight on the chat model: it is never unloaded; after the drain it is switched on again and kept,
    // and the clip (48 GB, 20 free) is refused in words
    const m = getModel("qwen-big")!;
    await mgr.acquire(m);
    let r = await clip();
    assert.equal(r.statusCode, 503, r.body);
    assert.match(r.body, /not enough memory for wan-local/);
    assert.ok(mgr.isLoaded("qwen-big"), "kept loaded: a request was in flight");
    assert.equal(getModel("qwen-big")!.enabled, true, "switched on again after the drain");
    assert.equal(db.prepare("SELECT COUNT(*) n FROM video_yield").get().n, 0);
    mgr.release("qwen-big");

    // Idle: switched off, unloaded, the memory waited for, and the clip goes on
    r = await clip();
    assert.equal(r.statusCode, 202, r.body);
    assert.equal(v.state.created, 1);
    assert.equal(mgr.isLoaded("qwen-big"), false, "unloaded for the clip, though pinned");
    assert.equal(getModel("qwen-big")!.enabled, false, "switched off: a chat request cannot load it back");
    assert.deepEqual((db.prepare("SELECT model_id, for_model, was_loaded FROM video_yield").all()), [{ model_id: "qwen-big", for_model: "wan-local", was_loaded: 1 }]);
    // Chat falls to the route's next candidate meanwhile
    const c = await chat();
    assert.equal(c.statusCode, 200, c.body);
    assert.equal(c.headers["x-mux-model"], "qwen-small");
    // ... and says so (owner, 2026-12-27: "always say it"): which model gave way, and why
    assert.equal(c.headers["x-mux-fallback-from"], "qwen-big");
    assert.match(String(c.headers["x-mux-fallback-reason"]), /^video_yield: qwen-big gave way to a video on wan-local/);
    const st = JSON.parse((await app.inject({ method: "GET", url: "/v1/models/agent/status", headers: auth })).body);
    assert.equal(st.models.find((x: { id: string }) => x.id === "qwen-big")?.wait?.reason, "video_yield", JSON.stringify(st));
    assert.equal(st.serves_now, "qwen-small", "the route says who answers now");
    // The admin memory report says what is yielded and for what
    const mem = JSON.parse((await app.inject({ method: "GET", url: "/api/admin/memory", headers: admin })).body);
    assert.equal(mem.videoYield.yielded[0].model, "qwen-big");
    assert.equal(mem.videoYield.yielded[0].for, "wan-local");
    assert.equal(mem.videoYield.holds.length, 1);
    assert.equal(mem.videoYield.holds[0].job, true);

    // Still running: nothing comes back
    await mgr.videoYield.tick();
    assert.equal(getModel("qwen-big")!.enabled, false);

    // The job ends: the idle video server lets go, the chat model is switched on and loaded again
    v.state.jobs.set("up_1", "succeeded");
    await mgr.videoYield.tick();
    assert.equal(getModel("qwen-big")!.enabled, true);
    await until(() => mgr.isLoaded("qwen-big"), "qwen-big loaded again");
    assert.equal(v.state.unloads, 1, "the video server was asked to let go first");
    assert.equal(db.prepare("SELECT COUNT(*) n FROM video_yield").get().n, 0);

    // A failed job ends the hold the same way
    v.state.loaded = false;
    r = await clip();
    assert.equal(r.statusCode, 202, r.body);
    assert.equal(getModel("qwen-big")!.enabled, false);
    v.state.jobs.set("up_2", "failed");
    await mgr.videoYield.tick();
    assert.equal(getModel("qwen-big")!.enabled, true);
    await until(() => mgr.isLoaded("qwen-big"), "qwen-big loaded after the failed job");

    // The owner (or --free-memory) sets enabled by hand during a hold: his word stands, the yield lets go of it
    v.state.loaded = false;
    r = await clip();
    assert.equal(r.statusCode, 202, r.body);
    let p = await app.inject({ method: "PATCH", url: "/api/admin/models/qwen-big", headers: admin, payload: { enabled: false } });
    assert.equal(p.statusCode, 200, p.body);
    v.state.jobs.set("up_3", "succeeded");
    await mgr.videoYield.tick();
    assert.equal(getModel("qwen-big")!.enabled, false, "the owner's off is not undone by the yield");

    // A model the owner switched off himself is never touched (nor switched on after)
    v.state.loaded = false;
    r = await clip();
    assert.equal(db.prepare("SELECT COUNT(*) n FROM video_yield").get().n, 0);
    v.state.jobs.set("up_4", "succeeded");
    await mgr.videoYield.tick();
    assert.equal(getModel("qwen-big")!.enabled, false);
    p = await app.inject({ method: "PATCH", url: "/api/admin/models/qwen-big", headers: admin, payload: { enabled: true } });
    assert.equal(p.statusCode, 200);

    // A crash with a model yielded: the next start switches it on again
    db.prepare("INSERT INTO video_yield(model_id, at, for_model, was_loaded, held_gb) VALUES('qwen-big', 1, 'wan-local', 1, 28)").run();
    upsertModel({ ...getModel("qwen-big")!, enabled: false });
    mgr.videoYield.restoreAtStart();
    assert.equal(getModel("qwen-big")!.enabled, true);
    assert.equal(db.prepare("SELECT COUNT(*) n FROM video_yield").get().n, 0);
  } finally {
    mgr.setGovernorMeterForTests(null);
    await mgr.stopAll();
    v.close();
    await app.close();
  }
});

test("video yield: a small job, or one that fits beside the chat model, yields nothing", async () => {
  const { VideoYield } = await import("../src/runtime/videoYield.js");
  const { upsertModel, getModel } = await import("../src/models.js");
  const { saveSettings } = await import("../src/db.js");
  upsertModel({ id: "chat-y", backend: "llamacpp", kind: "chat", size_bytes: 1, ctx: 1024 });
  saveSettings({ videoYieldModels: ["chat-y"], videoYieldMinGb: 40 });
  const unloads: string[] = [];
  const y = new VideoYield({
    isLocal: () => true, busy: () => false, loaded: () => true, sizeGb: () => 30,
    unload: async (id) => { unloads.push(id); return true; }, load: async () => undefined, meter: async () => 100,
    jobState: async () => "running", freeVideo: async () => undefined, note: () => undefined,
  });
  const video = { id: "v", kind: "video" } as never;
  assert.equal(await y.yieldFor(video, 20, 10, 10), null, "under videoYieldMinGb");
  assert.equal(await y.yieldFor(video, 48, 70, 10), null, "fits beside it");
  assert.deepEqual(unloads, []);
  assert.equal(getModel("chat-y")!.enabled, true);
  saveSettings({ videoYieldModels: [] });
  assert.equal(await y.yieldFor(video, 48, 10, 10), null, "turned off with []");
});

test("video yield with videoYieldForce (owner, 2026-12-27: \"Qwen gives way\"): still busy after the drain, it is unloaded anyway", async () => {
  const { VideoYield } = await import("../src/runtime/videoYield.js");
  const { upsertModel, getModel } = await import("../src/models.js");
  const { saveSettings, db } = await import("../src/db.js");
  upsertModel({ id: "chat-busy", backend: "llamacpp", kind: "chat", size_bytes: 1, ctx: 1024, pinned: true });
  saveSettings({ videoYieldModels: ["chat-busy"], videoYieldMinGb: 40, videoYieldDrainS: 0, videoYieldWaitS: 0, videoYieldForce: true });
  const unloads: string[] = [];
  let loaded = true;
  const y = new VideoYield({
    isLocal: () => true, busy: () => true, loaded: () => loaded, sizeGb: () => 33,
    unload: async (id) => { unloads.push(id); loaded = false; return true; }, load: async () => undefined, meter: async () => 80,
    jobState: async () => "running", freeVideo: async () => undefined, note: () => undefined,
  });
  try {
    const token = await y.yieldFor({ id: "ltx", kind: "video" } as never, 44, 45, 10);
    assert.ok(token, "a hold was taken");
    assert.deepEqual(unloads, ["chat-busy"], "unloaded though requests were in flight");
    assert.equal(getModel("chat-busy")!.enabled, false);
    assert.equal(db.prepare("SELECT for_model FROM video_yield WHERE model_id = 'chat-busy'").get().for_model, "ltx");
    assert.match(y.log.map((l) => l.what).join("\n"), /still busy after 0 s: unloaded anyway for ltx/);
    y.drop(token!, "its job ended");
    await y.restore([], "test");
    assert.equal(getModel("chat-busy")!.enabled, true, "back on after the video");
  } finally { saveSettings({ videoYieldModels: [], videoYieldForce: true }); }
});
