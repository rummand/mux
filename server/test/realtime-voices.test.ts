import { test, after } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import Fastify from "fastify";
import WebSocket, { WebSocketServer } from "ws";
import { saveSettings } from "../src/db.js";
import { createKey, upsertTenant } from "../src/tenants.js";
import { deleteModel, upsertModel, upsertRoute } from "../src/models.js";
import { registerRealtime, nodeSocketUrl } from "../src/realtime/server.js";
import { duplexFor } from "../src/realtime/adapters.js";
import { INPUT_RATE } from "../src/realtime/audio.js";
import { listVoices, ERROR_CODES, type VoiceModel } from "../src/realtime/voices.js";
import { RouteError } from "../src/router/select.js";
import type { Provider } from "../src/providers.js";

/**
 * The voice-model listing (GET /v1/realtime/models, session.created.models) and the structured errors
 * ({type:"error", code, model, why, hint}) against fake duplex sidecars on real ports: no model is needed.
 */
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
function tone(ms: number, rate = INPUT_RATE, level = 0.3): Buffer {
  const n = Math.round((rate * ms) / 1000);
  const b = Buffer.alloc(n * 2);
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.round(Math.sin((2 * Math.PI * 220 * i) / rate) * level * 32767), i * 2);
  return b;
}

type Mode = "silent" | "speaks" | "busy" | "never-ready";
/** A duplex wrapper as haru_server.py / minicpm_o_server.py speak it: GET /v1/models, /health, WS /duplex. */
async function fakeWrapper(mode: Mode, id: string) {
  const server = http.createServer((req, res) => {
    if (req.url === "/health") { res.end("ok\n"); return; }
    if (req.url === "/v1/models") { res.setHeader("content-type", "application/json"); res.end(JSON.stringify({ data: [{ id, loaded: mode !== "never-ready", need_gb: 0 }] })); return; }
    res.statusCode = 404; res.end();
  });
  const wss = new WebSocketServer({ server, path: "/duplex" });
  wss.on("connection", (ws) => {
    ws.once("message", () => {
      if (mode === "busy") { ws.send(JSON.stringify({ type: "error", message: `${id} is in another conversation (one at a time)` })); ws.close(); return; }
      if (mode === "never-ready") return; // loads forever
      ws.send(JSON.stringify({ type: "ready", sample_rate: 24_000, frame_ms: 1000, can_speak: false }));
      let frames = 0; let spoke = false;
      ws.on("message", (data, binary) => {
        if (!binary) return;
        frames++;
        if (frames % 10 === 0) ws.send(JSON.stringify({ type: "stats", listen: frames / 10, speak: 0, speak_audio: 0, audio_chunks: 0 }));
        // After the caller's turn (~95 frames of 20 ms), a model that speaks answers: 0.5 s of voice, then quiet
        if (mode === "speaks" && frames >= 95 && !spoke) {
          spoke = true;
          ws.send(JSON.stringify({ type: "text", text: "Hello there." }));
          ws.send(tone(500, 24_000), { binary: true });
          ws.send(Buffer.alloc(24_000 * 2 * 1.2), { binary: true });
        }
      });
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", () => r()));
  return { url: `http://127.0.0.1:${(server.address() as { port: number }).port}/v1`, close: () => { for (const c of wss.clients) c.terminate(); wss.close(); server.close(); } };
}

/** A port nothing listens on. */
async function closedPort(): Promise<string> {
  const s = http.createServer();
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", () => r()));
  const port = (s.address() as { port: number }).port;
  await new Promise((r) => s.close(r));
  return `http://127.0.0.1:${port}/v1`;
}

upsertTenant({ id: "vx-bloom", name: "bloom (voices test)" });
upsertTenant({ id: "vx-other", name: "not a voice tenant" });
const key = createKey("vx-bloom", "test").key;
const otherKey = createKey("vx-other", "test").key;
saveSettings({ realtimeTenants: ["vx-bloom"], realtimeMaxSessions: 20, realtimeHearUrl: "", realtimeMeasured: {} });

const silent = await fakeWrapper("silent", "minicpm-o-4.5");
const speaks = await fakeWrapper("speaks", "haru-4b");
const busy = await fakeWrapper("busy", "busy-engine");
const slow = await fakeWrapper("never-ready", "slow-engine");
const dead = await closedPort();
const rt = (id: string, base: string, enabled = true) => upsertModel({ id, backend: "external", kind: "realtime", base_url: base, upstream_model: id, size_bytes: 0, enabled });

// The cascade's routes, a local chat model and a chat route on it
upsertModel({ id: "kokoro-test", backend: "external", kind: "speech", base_url: "http://127.0.0.1:1/v1", upstream_model: "kokoro" });
upsertModel({ id: "whisper-test", backend: "external", kind: "transcription", base_url: "http://127.0.0.1:1/v1", upstream_model: "whisper" });
upsertRoute({ name: "speak", kind: "speech", strategy: "priority", candidates: ["kokoro-test"] });
upsertRoute({ name: "transcribe", kind: "transcription", strategy: "priority", candidates: ["whisper-test"] });
upsertModel({ id: "qwen-voice-test", backend: "llamacpp", kind: "chat", path: "/nonexistent.gguf" });
upsertRoute({ name: "interactive", kind: "chat", strategy: "priority", candidates: ["qwen-voice-test"] });

const thinkerFails = { current: false };
const fakes = (caller: Parameters<typeof duplexFor>[0]) => ({
  thinker: { stream: async (_r: unknown, _s: AbortSignal, onText: (d: string) => void) => {
    if (thinkerFails.current) throw new RouteError("no model or route named nowhere", 404, "model_not_found");
    onText("Fine."); return { text: "Fine.", toolCalls: [], usage: { prompt_tokens: 1, completion_tokens: 1 }, coldStart: false };
  } },
  speaker: { speak: async () => ({ pcm: Buffer.alloc(4800), rate: 24_000 }) },
  transcriber: { transcribe: async () => "Hello?" },
  leadMs: 1e9,
  duplex: duplexFor(caller, 400),
  voices: () => listVoices(caller.tenant, 300),
  silentMs: 250,
});
const app = Fastify();
registerRealtime(app, { deps: fakes });
await app.listen({ port: 0, host: "127.0.0.1" });
const base = `http://127.0.0.1:${(app.server.address() as { port: number }).port}`;
after(async () => { await app.close(); for (const w of [silent, speaks, busy, slow]) w.close(); });

async function models(k = key): Promise<{ status: number; body: { data: VoiceModel[]; fallback: string } }> {
  const r = await fetch(`${base}/v1/realtime/models`, { headers: { authorization: `Bearer ${k}` } });
  return { status: r.status, body: await r.json() as never };
}
const entry = (list: VoiceModel[], id: string) => { const e = list.find((x) => x.id === id); assert.ok(e, `no entry ${id}: ${list.map((x) => x.id).join(", ")}`); return e; };

function session(start: Record<string, unknown>) {
  const ws = new WebSocket(nodeSocketUrl(base), { headers: { authorization: `Bearer ${key}` } });
  const events: Record<string, unknown>[] = [];
  ws.on("message", (d, binary) => { if (!binary) events.push(JSON.parse(String(d))); });
  const ready = new Promise<void>((r) => ws.once("open", () => { ws.send(JSON.stringify({ type: "session.start", ...start })); r(); }));
  return { ws, events, ready };
}
async function until(events: Record<string, unknown>[], pred: (e: Record<string, unknown>) => boolean, what: string, ms = 4000) {
  for (let t = 0; t < ms; t += 10) { const e = events.find(pred); if (e) return e; await wait(10); }
  throw new Error(`no ${what} within ${ms} ms; got ${JSON.stringify(events).slice(0, 600)}`);
}
const errorOf = (events: Record<string, unknown>[], code: string, ms?: number) => until(events, (e) => e.type === "error" && e.code === code, `error ${code}`, ms);
/** Every error event has the structured fields, with words in why and hint. */
function structured(e: Record<string, unknown>) {
  for (const k of ["code", "model", "why", "hint", "message"]) assert.ok(k in e, `error ${e.code} has no ${k}`);
  assert.ok(String(e.why).length > 10, `error ${e.code}: why is ${e.why}`);
  assert.ok(String(e.hint).length > 5, `error ${e.code}: hint is ${e.hint}`);
}
async function sayIt(ws: WebSocket) {
  const audio = Buffer.concat([Buffer.alloc(6400), tone(700), Buffer.alloc(32000)]);
  for (let o = 0; o < audio.length; o += 640) ws.send(audio.subarray(o, o + 640), { binary: true });
}

test("GET /v1/realtime/models: who may ask", async () => {
  const r = await fetch(`${base}/v1/realtime/models`);
  assert.equal(r.status, 401);
  assert.equal((await models(otherKey)).status, 403);
});

test("the listing: cascade, both duplex models, the realtime route and the chat models, each with installed, running, ready, why, hint, measured", async () => {
  deleteModel("haru-4b"); // not installed
  rt("minicpm-o-4.5", silent.url);
  upsertRoute({ name: "realtime", kind: "realtime", strategy: "priority", candidates: ["minicpm-o-4.5"] });
  const { status, body } = await models();
  assert.equal(status, 200);
  assert.equal(body.fallback, "cascade");
  for (const e of body.data) for (const k of ["id", "kind", "installed", "running", "ready", "why", "hint", "measured"]) assert.ok(k in e, `${e.id} has no ${k}`);
  for (const e of body.data) if (!e.ready) assert.ok(e.why, `${e.id} is not ready and says no why`);

  const cascade = entry(body.data, "cascade");
  assert.equal(cascade.kind, "cascade");
  assert.equal(cascade.ready, true);
  assert.equal(cascade.hearing, "energy"); // no hear sidecar in this test
  assert.match(cascade.measured!.what, /p50/);

  const haru = entry(body.data, "haru-4b");
  assert.deepEqual([haru.kind, haru.installed, haru.running, haru.ready], ["duplex", false, false, false]);
  assert.match(haru.why!, /not installed/);
  assert.match(haru.hint!, /deploy\/haru\.sh/);
  assert.match(haru.hint!, /cascade/);

  // MiniCPM-o: installed and its wrapper answers, but what was measured on 27 Nov keeps it not ready, and says so
  const mini = entry(body.data, "minicpm-o-4.5");
  assert.deepEqual([mini.kind, mini.installed, mini.running, mini.ready, mini.loaded], ["duplex", true, true, false, true]);
  assert.match(mini.why!, /LISTEN 488 of 494/);
  assert.equal(mini.measured!.date, "2026-11-27");
  assert.match(mini.hint!, /duplex-speaks\.mjs/);

  const route = entry(body.data, "realtime");
  assert.equal(route.kind, "realtime");
  assert.equal(route.ready, false);
  assert.match(route.why!, /minicpm-o-4\.5/);

  const chat = entry(body.data, "interactive");
  assert.deepEqual([chat.kind, chat.llm, chat.installed, chat.ready, chat.running], ["cascade", "interactive", true, true, false]);
  assert.match(chat.hint!, /cold start/);
  entry(body.data, "qwen-voice-test");
});

test("the listing: a newer measurement on the Mac (settings.realtimeMeasured) makes a running model ready; a dead port is not running", async () => {
  rt("haru-4b", dead);
  saveSettings({ realtimeMeasured: { "minicpm-o-4.5": { date: "2026-12-06", what: "spoke 5 of 5 turns", speaks: true } } });
  const { body } = await models();
  const mini = entry(body.data, "minicpm-o-4.5");
  assert.equal(mini.ready, true);
  assert.equal(mini.why, null);
  assert.equal(mini.measured!.date, "2026-12-06");
  assert.equal(entry(body.data, "realtime").ready, true);
  const haru = entry(body.data, "haru-4b");
  assert.deepEqual([haru.installed, haru.running, haru.ready], [true, false, false]);
  assert.match(haru.why!, /com\.mux\.haru on :8327.*not running/);
  rt("haru-4b", dead, false);
  assert.match(entry((await models()).body.data, "haru-4b").why!, /disabled/);
  saveSettings({ realtimeMeasured: {} });
});

test("session.created carries the same list as models", async () => {
  const s = session({ hearing: "energy" });
  await s.ready;
  const created = await until(s.events, (e) => e.type === "session.created", "session.created");
  const list = created.models as VoiceModel[];
  assert.ok(Array.isArray(list));
  assert.deepEqual(list.map((m) => m.id).slice(0, 3), ["cascade", "haru-4b", "minicpm-o-4.5"]);
  s.ws.close();
});

test("model_not_installed: a duplex model mux knows but does not have; the session ends, with the old code beside the new", async () => {
  deleteModel("haru-4b");
  const s = session({ model: "haru-4b" });
  await s.ready;
  const e = await errorOf(s.events, "model_not_installed");
  structured(e);
  assert.equal(e.model, "haru-4b");
  assert.equal(e.legacy_code, "engine_unavailable");
  assert.match(String(e.hint), /deploy\/haru\.sh.*cascade/);
  await until(s.events, (x) => x.type === "session.ended", "session.ended");
});

test("model_not_running: its port refuses the connection, or it is disabled in mux", async () => {
  rt("haru-4b", dead);
  let s = session({ model: "haru-4b" });
  await s.ready;
  let e = await errorOf(s.events, "model_not_running");
  structured(e);
  assert.match(String(e.why), /not running.*com\.mux\.haru/);
  rt("haru-4b", dead, false);
  s = session({ model: "haru-4b" });
  await s.ready;
  e = await errorOf(s.events, "model_not_running");
  assert.match(String(e.why), /disabled/);
});

test("model_unreachable: the wrapper answers but will not take the session (another conversation)", async () => {
  rt("busy-engine", busy.url);
  const s = session({ model: "busy-engine" });
  await s.ready;
  const e = await errorOf(s.events, "model_unreachable");
  structured(e);
  assert.match(String(e.why), /another conversation/);
  assert.equal(e.model, "busy-engine");
});

test("model_timeout: the model does not get ready in time", async () => {
  rt("slow-engine", slow.url);
  const s = session({ model: "slow-engine" });
  await s.ready;
  const e = await errorOf(s.events, "model_timeout");
  structured(e);
  assert.match(String(e.why), /did not get ready within/);
});

test("model_silent: a duplex turn that ends with no audio says what the model did (LISTEN/SPEAK); the session goes on", async () => {
  rt("minicpm-o-4.5", silent.url);
  const s = session({ model: "minicpm-o-4.5" });
  await s.ready;
  await until(s.events, (e) => e.type === "session.created", "session.created");
  await sayIt(s.ws);
  const e = await errorOf(s.events, "model_silent");
  structured(e);
  assert.equal(e.model, "minicpm-o-4.5");
  assert.equal(e.turn, 1);
  const did = e.did as Record<string, number>;
  assert.ok(did.listen > 0, JSON.stringify(did));
  assert.equal(did.speak, 0);
  assert.match(String(e.why), /MiniCPM-o 4\.5 heard turn 1 but answered with no audio within 250 ms: it chose LISTEN \d+ times and SPEAK 0 times/);
  assert.match(String(e.hint), /cascade/);
  assert.equal(s.events.some((x) => x.type === "session.ended"), false);
  s.ws.send(JSON.stringify({ type: "session.end" }));
  const ended = await until(s.events, (x) => x.type === "session.ended", "session.ended");
  assert.equal(ended.silent_turns, 1);
});

test("a duplex model that answers is not reported silent", async () => {
  rt("haru-4b", speaks.url);
  const s = session({ model: "haru-4b" });
  await s.ready;
  await until(s.events, (e) => e.type === "session.created", "session.created");
  await sayIt(s.ws);
  await until(s.events, (e) => e.type === "response.created", "response.created");
  await wait(500);
  assert.equal(s.events.some((e) => e.type === "error" && e.code === "model_silent"), false);
  s.ws.close();
});

test("tools_unsupported and face_unsupported: a duplex model with tools or a face goes on without them", async () => {
  rt("haru-4b", speaks.url);
  const s = session({ model: "haru-4b", tools: [{ type: "function", function: { name: "lookup" } }], face: true });
  await s.ready;
  const tools = await errorOf(s.events, "tools_unsupported");
  const face = await errorOf(s.events, "face_unsupported");
  for (const e of [tools, face]) { structured(e); assert.equal(e.model, "haru-4b"); assert.match(String(e.hint), /cascade/); }
  assert.equal(s.events.some((e) => e.type === "session.ended"), false);
  s.ws.close();
});

test("llm_unavailable: the cascade's LLM cannot be had; the old code is kept as legacy_code", async () => {
  thinkerFails.current = true;
  const s = session({ llm: "nowhere", hearing: "energy" });
  await s.ready;
  await until(s.events, (e) => e.type === "session.created", "session.created");
  s.ws.send(JSON.stringify({ type: "input.text", text: "Hello?" }));
  const e = await errorOf(s.events, "llm_unavailable");
  thinkerFails.current = false;
  structured(e);
  assert.equal(e.model, "nowhere");
  assert.equal(e.legacy_code, "response_failed");
  assert.match(String(e.why), /nowhere could not answer/);
  s.ws.close();
});

test("every code is one of the documented ones, and protocol errors carry the same fields", async () => {
  assert.deepEqual([...ERROR_CODES].sort(), ["face_unsupported", "llm_unavailable", "model_not_installed", "model_not_running", "model_silent", "model_timeout", "model_unreachable", "tools_unsupported"]);
  const s = session({ hearing: "energy" });
  await s.ready;
  await until(s.events, (e) => e.type === "session.created", "session.created");
  s.ws.send("{not json");
  const e = await errorOf(s.events, "invalid_json");
  structured(e);
  s.ws.close();
});

test("through a gateway: the listing is the node's; with the node gone, every model says why", async () => {
  const gw = Fastify();
  let node: Provider | null = { id: "mac", name: "mac-studio", kind: "mux", base_url: base, api_key: key, enabled: true, status: "online" } as Provider;
  registerRealtime(gw, { relayTo: () => node });
  await gw.listen({ port: 0, host: "127.0.0.1" });
  const gwBase = `http://127.0.0.1:${(gw.server.address() as { port: number }).port}`;
  const ask = async () => (await (await fetch(`${gwBase}/v1/realtime/models`, { headers: { authorization: `Bearer ${key}` } })).json()) as { data: VoiceModel[] };
  assert.equal(entry((await ask()).data, "cascade").ready, true);
  node = null;
  const down = (await ask()).data;
  for (const m of down) { assert.equal(m.ready, false); assert.match(m.why!, /no mux node is online/); }
  await gw.close();
});

test("the healer watches both duplex wrappers, on the ports the listing probes", async () => {
  const { VOICE } = await import("../src/healer.js");
  const { DUPLEX } = await import("../src/realtime/voices.js");
  for (const [id, d] of Object.entries(DUPLEX)) {
    const v = VOICE.find((x) => x.label === d.label);
    assert.ok(v, `the healer does not watch ${d.label}`);
    assert.equal(v.url, `http://127.0.0.1:${d.port}/health`);
    assert.equal(v.model, id);
  }
});
