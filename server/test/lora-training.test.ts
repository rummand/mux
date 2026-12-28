import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Fastify from "fastify";

// LoRA training (src/lora-training.ts, src/api/lora-training.ts; docs/lora-training.md): the contract's checks, who
// may train and whose a training is, the queue and the gpu-lane hold, and a whole run with a stand-in trainer that
// writes progress, a sample and a FLUX.2 klein LoRA in mflux's own names, which the library must take as flux2.

/** A PNG's signature and IHDR, all the server reads of it (it never decodes a picture). */
function png(w: number, h: number): Buffer {
  const ihdr = Buffer.alloc(25);
  ihdr.writeUInt32BE(13, 0); ihdr.write("IHDR", 4, "ascii"); ihdr.writeUInt32BE(w, 8); ihdr.writeUInt32BE(h, 12); ihdr[16] = 8; ihdr[17] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), ihdr, Buffer.alloc(64)]);
}
const pics = (n: number, w = 768, h = 1024) => Array.from({ length: n }, (_, i) => ({ b64: png(w, h).toString("base64"), ...(i % 2 ? { caption: "three-quarter portrait, soft light" } : {}) }));

/** The stand-in trainer: what train_lora.py writes, in a few hundred milliseconds. `MODE` picks a failure. */
const STUB = `
const fs = require("fs"), path = require("path");
const dir = process.argv[process.argv.indexOf("--dir") + 1];
const cfg = JSON.parse(fs.readFileSync(path.join(dir, "job.json"), "utf8"));
const out = (o) => fs.appendFileSync(path.join(dir, "progress.jsonl"), JSON.stringify(o) + "\\n");
const caps = fs.readdirSync(path.join(dir, "data")).filter((f) => f.endsWith(".txt")).length;
out({ t: "stage", stage: "checking" });
if (process.env.STUB_MODE === "minor") { out({ t: "fail", type: "minor_suspected", message: "image 3: a face estimated under 21" }); process.exit(0); }
if (process.env.STUB_MODE === "crash") process.exit(1);
out({ t: "checked", captions: caps });
out({ t: "stage", stage: "training" });
// a LoRA in mflux's names: klein 4B is 3072 wide with 5 + 20 blocks, klein 9B 4096 with 8 + 24
const nine = /9b/.test(cfg.mflux_model), w = nine ? 4096 : 3072;
const tensors = {}; let off = 0;
const add = (k, shape) => { const n = shape.reduce((a, b) => a * b, 1) * 2; tensors[k] = { dtype: "BF16", shape, data_offsets: [off, off + n] }; off += n; };
for (let b = 0; b < (nine ? 8 : 5); b++) for (const m of ["to_q", "to_k", "to_v"]) { add("transformer.transformer_blocks." + b + ".attn." + m + ".lora_A.weight", [cfg.rank, w]); add("transformer.transformer_blocks." + b + ".attn." + m + ".lora_B.weight", [w, cfg.rank]); }
for (let b = 0; b < (nine ? 24 : 20); b++) { add("transformer.single_transformer_blocks." + b + ".attn.to_qkv_mlp_proj.lora_A.weight", [cfg.rank, w]); add("transformer.single_transformer_blocks." + b + ".attn.to_qkv_mlp_proj.lora_B.weight", [w * 9, cfg.rank]); }
const head = Buffer.from(JSON.stringify({ __metadata__: { model: cfg.mflux_model, mflux_version: "0.24.0" }, ...tensors }));
const len = Buffer.alloc(8); len.writeBigUInt64LE(BigInt(head.length));
const lora = Buffer.concat([len, head, Buffer.alloc(off)]);
fs.mkdirSync(path.join(dir, "out"), { recursive: true });
const jpg = (name, o) => { fs.writeFileSync(path.join(dir, "samples", name), Buffer.from([0xff, 0xd8, 0xff, 0xd9])); out({ t: "sample", file: name, ...o }); };
for (let s = 10; s <= cfg.steps; s += 10) {
  out({ t: "step", step: s, steps: cfg.steps, loss: 0.5 - s / 1000 });
  const S = String(s).padStart(6, "0");
  if (s % cfg.checkpoint_every === 0 || s === cfg.steps) { fs.writeFileSync(path.join(dir, "out", "ckpt-s" + S + ".safetensors"), lora); out({ t: "checkpoint", step: s, file: "ckpt-s" + S + ".safetensors", bytes: lora.length }); }
  if (s % cfg.sample_every === 0) {
    if (cfg.kind === "base") jpg("s" + S + "-b0.jpg", { step: s, index: 0, model: "base", steps: cfg.sample_steps, guidance: cfg.sample_guidance, seed: 7 });
    jpg("s" + S + "-d0.jpg", { step: s, index: 0, model: "distilled", steps: 4, guidance: 1, seed: 7 });
  }
}
const file = path.join(dir, "out", "lora.safetensors");
fs.writeFileSync(file, lora);
out({ t: "done", lora: file });
`;

async function until(f: () => boolean | Promise<boolean>, tick: () => Promise<void>, ms = 15_000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { await tick(); if (await f()) return; await new Promise((r) => setTimeout(r, 100)); }
  throw new Error("timed out");
}

test("LoRA training: the contract's checks, who may train, a whole run, failures, cancel, the gpu-lane hold", async () => {
  const work = mkdtempSync(join(tmpdir(), "mux-train-"));
  const weights = join(work, "klein"); mkdirSync(weights);
  process.env.MUX_LORA_TRAIN_FLUX2_PATH = weights;
  for (const k of ["MUX_LORA_TRAIN_BASE_4B_PATH", "MUX_LORA_TRAIN_BASE_9B_PATH", "MUX_LORA_TRAIN_FLUX2_9B_SERVE_PATH"]) { process.env[k] = join(work, k); mkdirSync(process.env[k]!); }
  const stub = join(work, "stub.cjs"); writeFileSync(stub, STUB);

  const { upsertRoute, upsertModel } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const { registerLoraTraining } = await import("../src/api/lora-training.js");
  const T = await import("../src/lora-training.js");
  const { trainingHold } = await import("../src/gpu-hold.js");

  upsertModel({ id: "flux2-klein-4b", backend: "external", kind: "image", base_url: "http://127.0.0.1:9/v1", upstream_model: "flux2-klein-4b" });
  upsertRoute({ name: "image", kind: "image", strategy: "priority", candidates: ["flux2-klein-4b"] });
  upsertTenant({ id: "tr-open", name: "open", allowed: [] });                         // no restricting list: may train
  upsertTenant({ id: "tr-listed", name: "listed", allowed: ["image", "lora-training"] });
  upsertTenant({ id: "tr-image-only", name: "image only", allowed: ["image"] });      // a list without lora-training
  upsertTenant({ id: "gateway-railway", name: "gw", allowed: [] });
  const OPEN = { authorization: `Bearer ${createKey("tr-open", "t").key}` };
  const LISTED = { authorization: `Bearer ${createKey("tr-listed", "t").key}` };
  const IMG = { authorization: `Bearer ${createKey("tr-image-only", "t").key}` };
  const GW = createKey("gateway-railway", "t").key;

  let mode = "";
  let gpu: string | null = null;
  T.setTrainerCommand(({ dir }) => ({ cmd: "/bin/sh", args: ["-c", `STUB_MODE=${mode} exec "${process.execPath}" "${stub}" --dir "${dir}"`] }));
  const broughtIn: string[] = [];
  T.setGates({ gpuBusy: () => gpu, room: async () => ({ ok: true, why: "" }), freeGb: async () => 64, bringIn: async (w) => { broughtIn.push(w.model_id); } });
  const captioned: string[] = [];
  T.setCaptioner(async (_img, _ext, trigger) => { captioned.push(trigger); return `${trigger}, half-length, cream knit, window light`; });

  const app = Fastify();
  registerLoras(app);
  registerLoraTraining(app);
  const post = (headers: Record<string, string>, body: unknown) => app.inject({ method: "POST", url: "/v1/loras/trainings", headers: { ...headers, "content-type": "application/json" }, payload: JSON.stringify(body) });
  const ok = { base: "flux2-klein-4b", name: "Elin", trigger: "elinthread woman", subject: "fictional", images: pics(12), steps: 200 };

  // The checks, before anything is written
  const code = async (h: Record<string, string>, b: unknown) => { const r = await post(h, b); return `${r.statusCode} ${r.json().error?.type ?? ""}`.trim(); };
  assert.equal(await code(OPEN, { ...ok, base: "qwen-image" }), "400 base_unsupported");
  assert.match((await post(OPEN, { ...ok, base: "qwen-image" })).json().error.message, /no Qwen-Image trainer/);
  assert.equal(await code(OPEN, { ...ok, images: pics(9) }), "400 too_few_images");
  assert.equal(await code(OPEN, { ...ok, images: pics(61) }), "400 too_many_images");
  assert.equal(await code(OPEN, { ...ok, subject: undefined }), "400 consent_required");
  assert.equal(await code(OPEN, { ...ok, subject: "someone" }), "400 consent_required");
  assert.equal(await code(OPEN, { ...ok, name: "Celebrity lookalike" }), "400 consent_required");
  assert.equal(await code(OPEN, { ...ok, trigger: "nsfw woman" }), "400 adult");
  assert.equal(await code(OPEN, { ...ok, images: [...pics(11), { b64: png(600, 800).toString("base64"), caption: "a schoolgirl, nude" }] }), "400 refused_content");
  assert.equal(await code(OPEN, { ...ok, images: [...pics(11), { b64: Buffer.from("GIF89a....").toString("base64") }] }), "400 image_unreadable");
  assert.equal(await code(OPEN, { ...ok, images: [...pics(11), { b64: png(400, 900).toString("base64") }] }), "400 image_unreadable");
  assert.equal(await code(OPEN, { ...ok, rank: 128 }), "400 invalid_request");
  assert.equal(await code(OPEN, { ...ok, resolution: 640 }), "400 invalid_request");
  assert.equal(await code(OPEN, { ...ok, trigger: "a, b" }), "400 invalid_request");
  assert.equal((await app.inject({ method: "POST", url: "/v1/loras/trainings", headers: { ...OPEN, "content-type": "application/json" }, payload: "not json" })).statusCode, 400);
  // a real person: only with a consent id, and then the words may name one
  assert.equal(await code(IMG, ok), "403 route_not_allowed");
  assert.equal((await app.inject({ method: "GET", url: "/v1/loras/trainings", headers: IMG })).statusCode, 403);
  assert.equal((await app.inject({ method: "GET", url: "/v1/loras/trainings" })).statusCode, 401);
  const bases = (await app.inject({ method: "GET", url: "/v1/loras/trainings/bases", headers: LISTED })).json().data;
  assert.deepEqual(bases.map((b: { id: string }) => b.id), ["flux2-klein-4b", "flux2-klein-base-4b", "flux2-klein-base-9b"]);
  assert.deepEqual(bases.map((b: { family: string }) => b.family), ["flux2", "flux2", "flux2-9b"]);
  assert.deepEqual(bases[1].defaults, { steps: 2000, rank: 32, learning_rate: 1e-4, resolution: 1024, sample_every: 250, checkpoint_every: 250, sample_steps: 50, sample_guidance: 4 });
  assert.equal(bases[1].serves_on, "flux2-klein-4b-q4");
  assert.match(bases[2].licence, /Non-Commercial/);
  assert.equal(await code(OPEN, { ...ok, base: "flux2-klein-base-4b", steps: 6001 }), "400 invalid_request");
  assert.equal(await code(OPEN, { ...ok, base: "flux2-klein-base-4b", sample_steps: 70 }), "400 invalid_request");
  assert.equal(await code(OPEN, { ...ok, base: "flux2-klein-base-4b", resolution: 1100 }), "400 invalid_request");
  assert.equal(await code(OPEN, { ...ok, base: "flux2-klein-base-9b" }), "400 base_unsupported");   // no image-9b route here yet

  // A whole run, while the gpu lane is busy first
  gpu = "the gpu lane: deploy/video-magi2.sh (job x)";
  const created = await post(LISTED, ok);
  assert.equal(created.statusCode, 202);
  const t0 = created.json();
  assert.equal(t0.status, "queued");
  assert.equal(t0.images, 12);
  assert.deepEqual(t0.captions, { given: 6, auto: 0, trigger_only: 0 });
  assert.equal(JSON.stringify(t0).includes(ok.images[0].b64.slice(0, 40)), false, "the answer never carries a picture");
  await T.tick();
  const waiting = (await app.inject({ method: "GET", url: `/v1/loras/trainings/${t0.id}`, headers: LISTED })).json();
  assert.equal(waiting.status, "queued");
  assert.match(waiting.waiting_for, /gpu lane/);
  assert.equal(trainingHold(), null);
  // another tenant and another gateway caller never see it
  assert.equal((await app.inject({ method: "GET", url: `/v1/loras/trainings/${t0.id}`, headers: OPEN })).statusCode, 404);
  assert.equal((await app.inject({ method: "POST", url: `/v1/loras/trainings/${t0.id}/cancel`, headers: OPEN })).statusCode, 404);
  assert.deepEqual((await app.inject({ method: "GET", url: "/v1/loras/trainings", headers: { authorization: `Bearer ${GW}`, "x-mux-lora-tenant": "thread" } })).json().data, []);

  gpu = null;
  let held = false;
  await until(async () => {
    if (trainingHold()) held = true;
    return (await app.inject({ method: "GET", url: `/v1/loras/trainings/${t0.id}`, headers: LISTED })).json().status === "succeeded";
  }, T.tick);
  assert.ok(held, "the training held the gpu lane while it ran");
  assert.equal(trainingHold(), null);
  const done = (await app.inject({ method: "GET", url: `/v1/loras/trainings/${t0.id}`, headers: LISTED })).json();
  assert.equal(done.progress, 1);
  assert.equal(done.step, 200);
  assert.equal(done.loss.length, 20);
  assert.deepEqual(done.captions, { given: 6, auto: 6, trigger_only: 0 });
  assert.equal(captioned.length, 6);
  assert.equal(done.samples.length, 1);
  assert.equal(done.samples[0].model, "distilled");
  assert.equal(done.samples[0].steps, 4);
  assert.match(done.samples[0].prompt, /elinthread woman/);
  assert.deepEqual(done.checkpoints.map((k: { step: number }) => k.step), [200]);
  assert.equal(done.checkpoints[0].lora_id, done.lora_id);
  assert.equal(done.checkpoints[0].final, true);
  assert.equal(done.lora.family, "flux2");
  assert.equal(done.lora.kind, "character");
  assert.deepEqual(done.lora.trigger_words, ["elinthread woman"]);
  assert.equal(done.lora.owner_tenant, "tr-listed");
  assert.match(done.lora.notes, /subject fictional/);
  assert.equal(done.lora.source_url, `mux:training/${t0.id}`);
  const sample = await app.inject({ method: "GET", url: done.samples[0].url, headers: LISTED });
  assert.equal(sample.statusCode, 200);
  assert.equal(sample.headers["content-type"], "image/jpeg");
  assert.equal((await app.inject({ method: "GET", url: done.samples[0].url, headers: OPEN })).statusCode, 404);
  assert.equal((await app.inject({ method: "GET", url: `/v1/loras/trainings/${t0.id}/samples/..%2Fjob.json`, headers: LISTED })).statusCode, 404);
  assert.equal(existsSync(join(T._test.dirOf(t0.id), "data")), false, "the pictures are deleted when it ends");
  // the LoRA: the trainer's own, listed and deletable by it, unseen by others
  const mine = (await app.inject({ method: "GET", url: "/v1/loras", headers: LISTED })).json().data.map((l: { id: string }) => l.id);
  assert.deepEqual(mine, [done.lora_id]);
  assert.deepEqual((await app.inject({ method: "GET", url: "/v1/loras", headers: OPEN })).json().data, []);
  assert.equal((await app.inject({ method: "POST", url: `/v1/loras/trainings/${t0.id}/cancel`, headers: LISTED })).json().error.type, "training_finished");

  // On the Base (4B): checkpoints every 100 steps, samples on the Base (50 steps, CFG 4) and on the distilled model (4)
  const b4 = (await post(LISTED, { ...ok, name: "Elin base", base: "flux2-klein-base-4b", steps: 300, checkpoint_every: 100, resolution: 1280 })).json();
  assert.deepEqual(b4.params, { rank: 32, learning_rate: 1e-4, resolution: 1280, sample_every: 100, checkpoint_every: 100, sample_steps: 50, sample_guidance: 4 });
  await until(async () => (await app.inject({ method: "GET", url: `/v1/loras/trainings/${b4.id}`, headers: LISTED })).json().status === "succeeded", T.tick);
  assert.ok(broughtIn.includes("flux2-klein-base-4b") && broughtIn.includes("flux2-klein-4b-q4"), "the Base and the served model are brought in from cold storage");
  const b4done = (await app.inject({ method: "GET", url: `/v1/loras/trainings/${b4.id}`, headers: LISTED })).json();
  assert.deepEqual(b4done.checkpoints.map((k: { step: number }) => k.step), [100, 200, 300]);
  assert.deepEqual(b4done.checkpoints.map((k: { final: boolean }) => k.final), [false, false, true]);
  assert.deepEqual(b4done.samples.map((x: { model: string; step: number }) => `${x.model}@${x.step}`), ["base@100", "distilled@100", "base@200", "distilled@200", "base@300", "distilled@300"]);
  assert.equal(b4done.samples[0].steps, 50);
  assert.equal(b4done.samples[0].guidance, 4);
  assert.equal((await app.inject({ method: "GET", url: b4done.samples[0].url, headers: LISTED })).statusCode, 200);
  const job = JSON.parse(readFileSync(join(T._test.dirOf(b4.id), "job.json"), "utf8"));
  assert.equal(job.kind, "base");
  assert.equal(job.mflux_model, "flux2-klein-base-4b");
  assert.equal(job.serve.mflux_model, "flux2-klein-4b");
  assert.equal(b4done.lora.family, "flux2");
  assert.match(b4done.lora.licence, /Base 4B/);
  // pick a checkpoint: a LoRA of its own, the same one when picked again, usable on the same routes
  const pick = async (h: Record<string, string>, step: number | string) => app.inject({ method: "POST", url: `/v1/loras/trainings/${b4.id}/checkpoints/${step}`, headers: h });
  const p200 = (await pick(LISTED, 200)).json();
  assert.equal(p200.step, 200);
  assert.equal(p200.lora.family, "flux2");
  assert.deepEqual(p200.lora.routes, ["image", "image-edit"]);
  assert.match(p200.lora.name, /step 200/);
  assert.match(p200.lora.source_url, /#step-200$/);
  assert.equal((await pick(LISTED, 200)).json().lora_id, p200.lora_id);
  assert.equal((await pick(LISTED, 300)).json().lora_id, b4done.lora_id, "the last step is the training's own LoRA");
  assert.equal((await pick(LISTED, 150)).json().error.type, "checkpoint_not_found");
  assert.equal((await pick(OPEN, 200)).statusCode, 404);
  assert.equal((await app.inject({ method: "GET", url: `/v1/loras/trainings/${b4.id}`, headers: LISTED })).json().checkpoints[1].lora_id, p200.lora_id);

  // On the Base 9B: its LoRA is a klein 9B one, for the routes image-9b / image-edit-9b
  upsertModel({ id: "flux2-klein-9b-q8", backend: "external", kind: "image", base_url: "http://127.0.0.1:9/v1", upstream_model: "flux2-klein-9b-q8" });
  upsertRoute({ name: "image-9b", kind: "image", strategy: "priority", candidates: ["flux2-klein-9b-q8"] });
  const b9 = (await post(OPEN, { ...ok, name: "Elin 9B", base: "flux2-klein-base-9b", steps: 200, checkpoint_every: 100 })).json();
  await until(async () => (await app.inject({ method: "GET", url: `/v1/loras/trainings/${b9.id}`, headers: OPEN })).json().status === "succeeded", T.tick);
  const b9done = (await app.inject({ method: "GET", url: `/v1/loras/trainings/${b9.id}`, headers: OPEN })).json();
  assert.equal(b9done.family, "flux2-9b");
  assert.equal(b9done.lora.family, "flux2-9b");
  assert.deepEqual(b9done.lora.routes, ["image-9b", "image-edit-9b"]);
  assert.match(b9done.lora.licence, /Non-Commercial/);
  const { modelLoraFamily } = await import("../src/loras.js");
  assert.equal(modelLoraFamily({ id: "flux2-klein-9b-q8", upstream_model: "flux2-klein-9b-q8", caps: null }), "flux2-9b");

  // A face estimated as a minor fails the training before anything is trained
  mode = "minor";
  const m = (await post(OPEN, { ...ok, name: "Other" })).json();
  await until(async () => (await app.inject({ method: "GET", url: `/v1/loras/trainings/${m.id}`, headers: OPEN })).json().status === "failed", T.tick);
  const mf = (await app.inject({ method: "GET", url: `/v1/loras/trainings/${m.id}`, headers: OPEN })).json();
  assert.equal(mf.error.type, "minor_suspected");
  assert.equal(mf.lora_id, null);
  assert.equal(existsSync(join(T._test.dirOf(m.id), "data")), false);

  // A trainer that dies says so
  mode = "crash";
  const c = (await post(OPEN, { ...ok, name: "Crash" })).json();
  await until(async () => (await app.inject({ method: "GET", url: `/v1/loras/trainings/${c.id}`, headers: OPEN })).json().status === "failed", T.tick);
  assert.equal((await app.inject({ method: "GET", url: `/v1/loras/trainings/${c.id}`, headers: OPEN })).json().error.type, "lost");

  // Cancel while queued; the queue's limit per tenant
  gpu = "busy";
  mode = "";
  const q = (await post(OPEN, { ...ok, name: "Queued" })).json();
  const cancelled = (await app.inject({ method: "POST", url: `/v1/loras/trainings/${q.id}/cancel`, headers: OPEN })).json();
  assert.equal(cancelled.status, "cancelled");
  for (let i = 0; i < 5; i++) assert.equal((await post(OPEN, { ...ok, name: `Q${i}` })).statusCode, 202);
  assert.equal(await code(OPEN, { ...ok, name: "Q6" }), "429 queue_full");
  // through a gateway's tenant, each caller is apart: a consent id names a real person
  const viaThread = await post({ authorization: `Bearer ${GW}`, "x-mux-lora-tenant": "thread" }, { ...ok, name: "Real person", subject: { consent_id: "consent_8f2" } });
  assert.equal(viaThread.statusCode, 202);
  assert.deepEqual(viaThread.json().subject, { type: "consent", consent_id: "consent_8f2" });
  assert.equal((await app.inject({ method: "GET", url: `/v1/loras/trainings/${viaThread.json().id}`, headers: { authorization: `Bearer ${GW}`, "x-mux-lora-tenant": "blip" } })).statusCode, 404);
  await app.close();
});

test("ops: a gpu or exclusive job is refused while a training holds the lane", async () => {
  const { readFileSync } = await import("node:fs");
  const src = readFileSync(new URL("../src/ops.ts", import.meta.url), "utf8");
  assert.match(src, /lane === "gpu" \|\| lane === "exclusive"\) \{\s*const t = trainingHold\(\);/);
});
