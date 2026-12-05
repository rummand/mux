#!/usr/bin/env node
// Does a duplex model speak? Spoken English questions through /v1/realtime to a duplex model, and a verdict per setup.
//
//   MUX_KEY=… node deploy/duplex-speaks.mjs --model minicpm-o-4.5 [--url http://127.0.0.1:7070] [--turns 3]
//       [--variants prefix:bloom,prefix:demo,prefix+instructions:bloom,instructions:none] [--wait 12]
//       [--key-file path] [--json out.json] [--save]
//
// Each setup ("variant") is one session: for MiniCPM-o, `prompt:ref_audio` as session.start engine_options
// (docs/minicpm-o.md: prompt prefix | prefix+instructions | instructions; ref_audio bloom | demo | none | /path.wav);
// for Haru, "default" (it takes none). Each turn is a question spoken by mux's own speak route (Kokoro af_heart), sent
// at real time in 20 ms frames, then silence for --wait seconds. A turn SPEAKS when the model opened a response with
// voice in it; it is SILENT otherwise, and mux's model_silent error says what the model did (LISTEN/SPEAK counts).
// Prints a line per turn and a verdict per setup: SPEAKS (n of N turns) or SILENT. Exit 0 when a setup spoke.
// --save writes the verdict to mux (settings.realtimeMeasured, which GET /v1/realtime/models reads; needs
// MUX_ADMIN_TOKEN): the best setup's result for this model, dated today. The key is never printed; nothing is kept.
import { readFileSync, writeFileSync } from "node:fs";
import WebSocket from "ws";

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith("--")) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith("--") ? all[i + 1] : "1"]);
  return acc;
}, []));
const BASE = (args.url ?? process.env.MUX_URL ?? "http://127.0.0.1:7070").replace(/\/$/, "");
const KEY = (args["key-file"] ? readFileSync(args["key-file"], "utf8") : process.env.MUX_KEY ?? "").trim();
const MODEL = args.model;
const TURNS = Number(args.turns ?? 3);
const WAIT_MS = Number(args.wait ?? 12) * 1000;
if (!KEY || !MODEL) { console.error("usage: MUX_KEY=… node deploy/duplex-speaks.mjs --model minicpm-o-4.5|haru-4b [--variants …] [--save]"); process.exit(2); }
const VARIANTS = (args.variants ?? (MODEL.startsWith("minicpm") ? "prefix:bloom,prefix:demo,prefix+instructions:bloom,instructions:none" : "default")).split(",").map((v) => v.trim()).filter(Boolean);
const QUESTIONS = ["Hello, can you hear me? Please say something back.", "What is the capital of France?", "Can you tell me a short joke?", "How are you today?"];
const RATE = 16000, FRAME = RATE / 50;

function parseWav(buf) {
  let off = 12, fmt = null;
  while (off + 8 <= buf.length) {
    const id = buf.toString("ascii", off, off + 4);
    let size = buf.readUInt32LE(off + 4);
    if (id === "fmt ") fmt = { format: buf.readUInt16LE(off + 8), ch: buf.readUInt16LE(off + 10), rate: buf.readUInt32LE(off + 12), bits: buf.readUInt16LE(off + 22) };
    if (id === "data") {
      if (size === 0 || size === 0xffffffff || off + 8 + size > buf.length) size = buf.length - off - 8;
      const d = buf.subarray(off + 8, off + 8 + size), n = Math.floor(d.length / (fmt.bits / 8) / fmt.ch), out = new Float32Array(n);
      for (let i = 0; i < n; i++) { let s = 0; for (let c = 0; c < fmt.ch; c++) { const at = (i * fmt.ch + c) * (fmt.bits / 8); s += fmt.format === 3 ? d.readFloatLE(at) : d.readInt16LE(at) / 32768; } out[i] = s / fmt.ch; }
      return { samples: out, rate: fmt.rate };
    }
    off += 8 + size + (size % 2);
  }
  throw new Error("the speak route did not answer a WAV");
}
function to16k({ samples, rate }) {
  const n = Math.floor(samples.length * RATE / rate), out = Buffer.alloc(n * 2);
  for (let i = 0; i < n; i++) { const x = i * rate / RATE, a = Math.floor(x), b = Math.min(samples.length - 1, a + 1), t = x - a; out.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round((samples[a] * (1 - t) + samples[b] * t) * 32767))), i * 2); }
  return out;
}
async function utterance(text) {
  const r = await fetch(`${BASE}/v1/audio/speech`, { method: "POST", headers: { authorization: `Bearer ${KEY}`, "content-type": "application/json" }, body: JSON.stringify({ model: "speak", input: text, voice: "af_heart", response_format: "wav" }) });
  if (!r.ok) throw new Error(`speak answered ${r.status}: ${(await r.text()).slice(0, 200)}`);
  return to16k(parseWav(Buffer.from(await r.arrayBuffer())));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function variant(name, audio) {
  const [prompt, ref] = name.split(":");
  const options = name === "default" ? undefined : { prompt, ...(ref ? { ref_audio: ref } : {}) };
  const ws = new WebSocket(`${BASE.replace(/^http/, "ws")}/v1/realtime`, "mux.realtime.v1", { headers: { authorization: `Bearer ${KEY}`, "x-mux-user": "duplex-speaks" } });
  const events = [];
  ws.on("message", (d, binary) => { if (!binary) { const e = JSON.parse(String(d)); e._at = performance.now(); events.push(e); } });
  await new Promise((res, rej) => { ws.once("open", res); ws.once("unexpected-response", (_q, r) => rej(new Error(`the socket was refused: ${r.statusCode}`))); ws.once("error", rej); });
  ws.send(JSON.stringify({ type: "session.start", model: MODEL, hearing: "energy", instructions: "You are Bloom, a friendly assistant. Answer out loud in English, in one or two short sentences.", ...(options ? { engine_options: options } : {}) }));
  const t0 = performance.now();
  let created = null;
  while (!created && performance.now() - t0 < 240_000) { created = events.find((e) => e.type === "session.created" || e.type === "session.ended" || (e.type === "error" && /^model_/.test(e.code))); await sleep(50); }
  if (!created || created.type !== "session.created") {
    ws.close();
    const why = created?.why ?? created?.reason ?? "no session.created within 240 s";
    console.log(`  ${name}: did not start — ${created?.code ?? ""} ${why}`);
    return { variant: name, started: false, why, turns: [] };
  }
  console.log(`  ${name}: session ${created.session_id} (${MODEL} loaded in ${Math.round((performance.now() - t0) / 100) / 10} s)`);
  // A microphone at real time: the question, then silence
  let queue = Buffer.alloc(0), sent = 0;
  const m0 = performance.now();
  const mic = setInterval(() => {
    const due = Math.floor((performance.now() - m0) / 20);
    while (sent < due) {
      let f = queue.length ? queue.subarray(0, FRAME * 2) : Buffer.alloc(FRAME * 2);
      queue = queue.subarray(f.length);
      if (f.length < FRAME * 2) f = Buffer.concat([f, Buffer.alloc(FRAME * 2 - f.length)]);
      if (ws.readyState === WebSocket.OPEN) ws.send(f, { binary: true });
      sent++;
    }
  }, 10);
  const turns = [];
  for (let i = 0; i < TURNS; i++) {
    const from = events.length;
    queue = audio[i % audio.length];
    await sleep((queue.length / 2 / RATE) * 1000 + WAIT_MS);
    const mine = events.slice(from);
    const responses = mine.filter((e) => e.type === "response.created").length;
    const audioMs = mine.filter((e) => e.type === "response.audio.delta").reduce((a, e) => a + (e.ms ?? 0), 0);
    const text = mine.filter((e) => e.type === "response.text.delta").map((e) => e.delta).join("").trim();
    const silent = mine.find((e) => e.type === "error" && e.code === "model_silent");
    const errors = mine.filter((e) => e.type === "error" && e.code !== "model_silent").map((e) => `${e.code}: ${e.why ?? e.message}`);
    const speaks = responses > 0 && audioMs > 0;
    turns.push({ turn: i + 1, speaks, responses, audio_ms: audioMs, text, did: silent?.did ?? null, silent_why: silent?.why ?? null, errors });
    console.log(`    turn ${i + 1}: ${speaks ? `SPEAKS ${audioMs} ms of voice${text ? ` "${text.slice(0, 80)}"` : ""}` : `SILENT${silent ? ` — ${silent.why}` : ""}`}${errors.length ? `; ${errors.join("; ")}` : ""}`);
  }
  clearInterval(mic);
  ws.send(JSON.stringify({ type: "session.end" }));
  await sleep(500);
  ws.close();
  await sleep(1500); // the wrapper takes one conversation at a time
  return { variant: name, started: true, turns, spoke: turns.filter((t) => t.speaks).length };
}

async function main() {
  console.log(`→ does ${MODEL} speak? ${TURNS} spoken turns per setup through ${BASE}/v1/realtime; setups: ${VARIANTS.join(", ")}`);
  const audio = [];
  for (let i = 0; i < Math.min(TURNS, QUESTIONS.length); i++) audio.push(await utterance(QUESTIONS[i]));
  const results = [];
  for (const v of VARIANTS) results.push(await variant(v, audio));
  console.log(`\n${MODEL}:`);
  for (const r of results) console.log(`  ${r.variant.padEnd(28)} ${!r.started ? `DID NOT START (${r.why})` : r.spoke ? `SPEAKS (${r.spoke} of ${r.turns.length} turns)` : "SILENT"}`);
  const best = [...results].sort((a, b) => (b.spoke ?? -1) - (a.spoke ?? -1))[0];
  const date = new Date().toISOString().slice(0, 10);
  const total = (r) => r.turns.reduce((acc, t) => { for (const [k, v] of Object.entries(t.did ?? {})) acc[k] = (acc[k] ?? 0) + v; return acc; }, {});
  const verdict = best?.spoke
    ? { date, speaks: true, what: `${MODEL} spoke in ${best.spoke} of ${best.turns.length} turns on ${date} (setup ${best.variant}; deploy/duplex-speaks.mjs)` }
    : { date, speaks: false, what: `${MODEL} spoke in no turn on ${date} (setups ${VARIANTS.join(", ")}${(() => { const d = total(results.find((r) => r.started) ?? { turns: [] }); return "listen" in d ? `; LISTEN ${d.listen} / SPEAK ${d.speak ?? 0} in the first setup` : "frames" in d ? `; ${d.voiced ?? 0} voiced of ${d.frames} frames in the first setup` : ""; })()}; deploy/duplex-speaks.mjs)` };
  console.log(`\nverdict: ${verdict.what}`);
  if (args.json) writeFileSync(args.json, JSON.stringify({ model: MODEL, date, results, verdict }, null, 2));
  if (args.save) {
    const token = process.env.MUX_ADMIN_TOKEN;
    if (!token) { console.error("--save needs MUX_ADMIN_TOKEN (in ~/.mux/mux.env)"); process.exit(2); }
    const h = { authorization: `Bearer ${token}`, "content-type": "application/json" };
    const s = await (await fetch(`${BASE}/api/admin/settings`, { headers: h })).json();
    const r = await fetch(`${BASE}/api/admin/settings`, { method: "PATCH", headers: h, body: JSON.stringify({ realtimeMeasured: { ...(s.realtimeMeasured ?? {}), [MODEL]: verdict } }) });
    console.log(r.ok ? `  saved to mux: GET /v1/realtime/models now says ${MODEL} is ${verdict.speaks ? "ready (if it runs)" : "not ready: " + verdict.what}` : `✗ saving answered ${r.status}`);
  }
  process.exit(best?.spoke ? 0 : 1);
}
main().catch((e) => { console.error(`✗ ${e.message}`); process.exit(1); });
