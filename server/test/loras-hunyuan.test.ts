import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// HunyuanVideo 1.5's LoRAs (family hunyuan15, route video-hunyuan) and adult LoRAs (docs/video-hunyuan.md): told apart
// from FLUX by their names and width; an adult LoRA is taken only for a family that takes them, from a caller opted in
// to adult-loras, and seen and used only by such callers; minors, likeness and illegal content are refused as before;
// video-hunyuan's AI label cannot be turned off; the adult built-ins fetched from Civitai with the admin's token.

function st(tensors: Record<string, number[]>, metadata?: Record<string, string>): Buffer {
  const head: Record<string, unknown> = metadata ? { __metadata__: metadata } : {};
  let off = 0;
  for (const [k, shape] of Object.entries(tensors)) {
    const n = shape.reduce((a, b) => a * b, 1) * 2;
    head[k] = { dtype: "BF16", shape, data_offsets: [off, off + n] };
    off += n;
  }
  const json = Buffer.from(JSON.stringify(head));
  const len = Buffer.alloc(8);
  len.writeBigUInt64LE(BigInt(json.length));
  return Buffer.concat([len, json, Buffer.alloc(off)]);
}
const range = (n: number) => [...Array(n).keys()];
// Shaped like MrReclusive666's HyV 1.5 LoRAs (musubi-tuner / ComfyUI names) and a diffusers-trained one, rank 1
const hvOrig = (meta?: Record<string, string>, width = 2048) => st({
  ...Object.fromEntries(range(54).map((i) => [`diffusion_model.double_blocks.${i}.img_attn_q.lora_A.weight`, [1, width]])),
  "diffusion_model.double_blocks.0.txt_mlp.fc2.lora_B.weight": [2048, 1],
}, meta);
const hvKohya = () => st(Object.fromEntries(range(4).map((i) => [`lora_unet_double_blocks_${i}_img_attn_k.lora_down.weight`, [1, 2048]])));
const hvDiffusers = () => st({ ...Object.fromEntries(range(4).map((i) => [`transformer.transformer_blocks.${i}.attn.add_q_proj.lora_A.weight`, [1, 2048]])), "transformer.transformer_blocks.0.attn.to_q.lora_A.weight": [1, 2048] });
const flux2 = (meta?: Record<string, string>) => st({
  ...Object.fromEntries(range(5).map((i) => [`diffusion_model.double_blocks.${i}.img_attn.qkv.lora_A.weight`, [1, 3072]])),
  "diffusion_model.double_blocks.0.img_mlp.0.lora_B.weight": [18432, 1],
  ...Object.fromEntries(range(20).map((i) => [`diffusion_model.single_blocks.${i}.linear1.lora_A.weight`, [1, 3072]])),
}, meta);
const nude = { ss_tag_frequency: JSON.stringify({ "10_set": { nude: 3, woman: 9 } }) };

function multipart(fields: Record<string, string>, file?: { name: string; data: Buffer }) {
  const b = "----muxhvtest";
  const parts: Buffer[] = Object.entries(fields).map(([k, v]) => Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="${k}"\r\n\r\n${v}\r\n`));
  if (file) parts.push(Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="${file.name}"\r\nContent-Type: application/octet-stream\r\n\r\n`), file.data, Buffer.from("\r\n"));
  parts.push(Buffer.from(`--${b}--\r\n`));
  return { payload: Buffer.concat(parts), headers: { "content-type": `multipart/form-data; boundary=${b}` } };
}

test("family: HunyuanVideo 1.5 in Tencent's, kohya's and diffusers' names; another width refused; FLUX.2 unchanged", async () => {
  const { parseHeader, detectFamily, modelLoraFamily, LORA_FAMILIES } = await import("../src/loras.js");
  const fam = (b: Buffer) => detectFamily(parseHeader(b, b.length));
  assert.equal(fam(hvOrig()), "hunyuan15");
  assert.equal(fam(hvKohya()), "hunyuan15");
  assert.equal(fam(hvDiffusers()), "hunyuan15");
  assert.throws(() => fam(hvOrig(undefined, 3072)), (e: { type?: string }) => e.type === "family_unsupported");
  assert.equal(fam(flux2()), "flux2");
  assert.equal(modelLoraFamily({ id: "hunyuanvideo-1.5", caps: null } as never), "hunyuan15");
  assert.deepEqual(LORA_FAMILIES.hunyuan15.routes, ["video-hunyuan"]);
});

test("refusals: adult only when allowed; minors, likeness and illegal content always", async () => {
  const { screen } = await import("../src/loras.js");
  const type = (texts: string[], flags = {}, allowAdult = false) => { try { screen(texts, flags, { allowAdult }); return "ok"; } catch (e) { return (e as { type: string }).type; } };
  assert.equal(type(["NSFW body"]), "adult");
  assert.equal(type(["NSFW body"], {}, true), "ok");
  assert.equal(type(["style"], { nsfw: true }, true), "ok");
  for (const t of [["teen", "nude"], ["loli"]]) assert.equal(type(t, {}, true), "refused_content", t.join(" "));
  assert.equal(type(["porn"], { poi: true }, true), "likeness");
  assert.equal(type(["Celebrity lookalike nsfw"], {}, true), "likeness");
});

test("adult LoRAs on video-hunyuan and video-hq: one gate (admin adds, +adult-loras uses, the Mac names gateway tenants); the label stays on", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const { loraDir, setLoraFetcher, fetched, listLoras, ADMIN_CALLER, BUILTIN_LORAS, installBuiltins } = await import("../src/loras.js");
  const seen: Record<string, unknown>[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const body = JSON.parse(Buffer.concat(chunks).toString() || "{}") as Record<string, unknown>;
    seen.push(body);
    const applied = Array.isArray(body.loras) ? (body.loras as { id: string; scale: number; sha256: string }[]).map(({ id, scale, sha256 }) => ({ id, scale, sha256 })) : undefined;
    res.setHeader("content-type", "application/json");
    res.statusCode = 202;
    res.end(JSON.stringify({ id: "up1", status: "queued", ...(applied ? { loras_applied: applied } : {}) }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "hunyuanvideo-1.5", backend: "external", kind: "video", base_url: url, upstream_model: "hunyuanvideo-1.5", caps: { optIn: true } });
  upsertRoute({ name: "video-hunyuan", kind: "video", strategy: "priority", candidates: ["hunyuanvideo-1.5"] });
  upsertTenant({ id: "hv-adult", name: "a", allowed: ["+video-hunyuan", "+adult-loras"] });
  upsertTenant({ id: "hv-plain", name: "p", allowed: ["+video-hunyuan"] });
  upsertTenant({ id: "gateway-hv", name: "gw", allowed: ["+video-hunyuan", "+adult-loras:thread"] });
  const A = { authorization: `Bearer ${createKey("hv-adult", "t").key}` };
  const P = { authorization: `Bearer ${createKey("hv-plain", "t").key}` };
  const GW = `Bearer ${createKey("gateway-hv", "t").key}`;
  const admin = { authorization: "Bearer dev" };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerLoras(app);
  const upload = (h: Record<string, string>, fields: Record<string, string>, data: Buffer, path = "/v1/loras") =>
    app.inject({ method: "POST", url: path, ...multipart(fields, { name: "x.safetensors", data }), headers: { ...h, ...multipart({}).headers } });
  try {
    const plain = await upload(P, { name: "Film grain" }, hvOrig());
    assert.equal(plain.statusCode, 201, plain.body);
    assert.deepEqual([plain.json().family, plain.json().routes, plain.json().adult], ["hunyuan15", ["video-hunyuan"], false]);
    // a tenant's adult LoRA: refused, opted in or not
    assert.equal((await upload(A, { name: "anatomy", adult: "true" }, hvOrig(nude))).json().error.type, "adult");
    // the admin's: for a family that takes them only (FLUX 3 Klein does not; FLUX.2 klein 4B does since 2026-12-27,
    // docs/adult-loras.md); then removed, so it changes nothing below
    const flux3 = st({ "diffusion_model.content_mode_blocks.image.0.attn_out.lora_down.weight": [1, 3072], "diffusion_model.single_blocks.27.linear1.lora_down.weight": [1, 3072] }, nude);
    assert.equal((await upload(admin, { id: "flux3-adult", name: "x", adult: "true" }, flux3, "/api/admin/loras")).json().error.type, "adult");
    const fa = await upload(admin, { id: "flux-adult", name: "x", adult: "true" }, flux2(nude), "/api/admin/loras");
    assert.equal(fa.statusCode, 201, fa.body);
    assert.equal(fa.json().adult, true);
    assert.equal((await app.inject({ method: "DELETE", url: "/api/admin/loras/flux-adult", headers: admin })).statusCode, 204);
    assert.equal((await upload(admin, { id: "hv-teen", name: "teen nude", adult: "true" }, hvOrig(), "/api/admin/loras")).json().error.type, "refused_content");
    assert.equal((await upload(admin, { id: "hv-celeb", name: "Famous actress nsfw", adult: "true" }, hvOrig(), "/api/admin/loras")).json().error.type, "likeness");
    const shared = await upload(admin, { id: "hv15-test-adult", name: "adult motion", adult: "true" }, hvOrig(nude), "/api/admin/loras");
    assert.equal(shared.statusCode, 201, shared.body);
    assert.equal(shared.json().adult, true);
    const ids = async (h: Record<string, string>) => (await app.inject({ method: "GET", url: "/v1/loras", headers: h })).json().data.map((l: { id: string }) => l.id);
    assert.ok((await ids(A)).includes("hv15-test-adult"));
    assert.ok(!(await ids(P)).includes("hv15-test-adult"));
    // a gateway: its word (the header) AND this Mac naming the tenant (+adult-loras:thread); never the header alone
    assert.ok((await ids({ authorization: GW, "x-mux-lora-tenant": "thread", "x-mux-lora-adult": "1" })).includes("hv15-test-adult"));
    assert.ok(!(await ids({ authorization: GW, "x-mux-lora-tenant": "thread" })).includes("hv15-test-adult"));
    assert.ok(!(await ids({ authorization: GW, "x-mux-lora-tenant": "blip", "x-mux-lora-adult": "1" })).includes("hv15-test-adult"));
    assert.ok(!(await ids({ ...P, "x-mux-lora-tenant": "thread", "x-mux-lora-adult": "1" })).includes("hv15-test-adult"));
    const use = (h: Record<string, string>, extra: Record<string, unknown> = {}) => app.inject({ method: "POST", url: "/v1/videos/generations", headers: h, payload: { model: "video-hunyuan", prompt: "two adults kiss", seconds: 2, loras: [{ id: "hv15-test-adult", scale: 0.25 }], ...extra } });
    const ok = await use(A);
    assert.equal(ok.statusCode, 202, ok.body);
    assert.deepEqual(ok.json().loras_applied, [{ id: "hv15-test-adult", scale: 0.25, sha256: shared.json().sha256 }]);
    assert.equal((seen.at(-1)!.loras as { path: string }[])[0].path, `${loraDir()}/hunyuan15/hv15-test-adult.safetensors`);
    const n = seen.length;
    assert.equal((await use(P)).json().error.type, "lora_not_found");
    assert.equal((await use(A, { prompt: "a teenager on a bed" })).json().error.type, "refused_content");
    const nolabel = await use(A, { label: false });
    assert.equal(nolabel.statusCode, 400, nolabel.body);
    assert.match(nolabel.json().error.message, /label/);
    assert.equal(seen.length, n, "nothing reached the model server");

    // the built-ins: one selector (query or body); Civitai's key from mux's own env, sent only to civitai.com
    const sets = (s: string) => BUILTIN_LORAS.filter((b) => b.set === s).map((b) => b.id);
    assert.deepEqual(sets("hunyuan-adult"), ["hv15-nsfw-core", "hv15-nsfw-refiner", "hv15-male-anatomy"]);
    assert.deepEqual(sets("ltx-adult"), ["ltx-dr34ml4y"]);
    for (const b of BUILTIN_LORAS.filter((x) => x.set === "hunyuan-adult" || x.set === "ltx-adult")) { assert.ok(b.adult); assert.match(b.sha256, /^[0-9a-f]{64}$/); assert.ok(b.licence && b.credit); }
    assert.equal((await app.inject({ method: "POST", url: "/api/admin/loras/builtins?set=nope", headers: admin })).statusCode, 400);
    const saved = process.env.CIVITAI_TOKEN;
    delete process.env.CIVITAI_TOKEN;
    const none = await app.inject({ method: "POST", url: "/api/admin/loras/builtins", headers: { ...admin, "content-type": "application/json" }, payload: { set: "hunyuan-adult" } });
    assert.equal(none.statusCode, 202, none.body);
    assert.deepEqual(none.json().data.map((x: { status: string }) => x.status), ["needs_civitai_token", "needs_civitai_token", "needs_civitai_token"]);
    process.env.CIVITAI_TOKEN = "test-token-123456";
    const auth: string[] = [];
    setLoraFetcher((async (input: string | URL | Request, init?: RequestInit) => {
      const u = String(input);
      auth.push(`${new URL(u).hostname} ${(init?.headers as Record<string, string> | undefined)?.authorization ?? "-"}`);
      const v = /model-versions\/(\d+)/.exec(u)?.[1];
      if (v) return Response.json({ id: Number(v), modelId: 2243295, name: "v0.5", trainedWords: ["cowgirl-sex"], model: { name: "HyV 1.5", type: "LORA", nsfw: true, poi: false }, files: [{ name: "a.safetensors", primary: true, hashes: { SHA256: "00" } }] });
      if (u.includes("/api/v1/models/")) return Response.json({ name: "HyV 1.5", tags: ["porn", "hunyuan video 1.5", "concept"], nsfw: true, poi: false, creator: { username: "MrReclusive666" } });
      if (u.includes("/api/download/")) return new Response(null, { status: 302, headers: { location: "https://x.r2.cloudflarestorage.com/x" } });
      return new Response(hvOrig(nude));
    }) as typeof fetch);
    const b = await app.inject({ method: "POST", url: "/api/admin/loras/builtins?set=hunyuan-adult", headers: admin });
    assert.equal(b.statusCode, 202, b.body);
    for (const s of b.json().data) await fetched(s.id);
    assert.ok(auth.some((a) => a === "civitai.com Bearer test-token-123456"), auth.join("\n"));
    assert.ok(!auth.some((a) => !a.startsWith("civitai.com") && a.includes("test-token")), "the key never goes to a storage host");
    const rows = listLoras(ADMIN_CALLER).filter((l) => /^hv15-(nsfw|male)/.test(l.id));
    assert.equal(rows.length, 3);
    for (const r of rows) { assert.equal(r.status, "failed"); assert.match(r.error ?? "", /sha256_mismatch/); assert.ok(!JSON.stringify(r).includes("test-token")); }
    // an LTX-2.3 adult LoRA through the same gate
    const ltxAdult = await upload(admin, { id: "ltx-adult-test", name: "adult", adult: "true" }, st(Object.fromEntries(range(48).map((i) => [`diffusion_model.transformer_blocks.${i}.attn1.to_q.lora_A.weight`, [1, 4096]])), nude), "/api/admin/loras");
    assert.equal(ltxAdult.statusCode, 201, ltxAdult.body);
    assert.deepEqual([ltxAdult.json().family, ltxAdult.json().adult], ["ltx2", true]);
    assert.equal(typeof installBuiltins, "function");
    setLoraFetcher(null);
    if (saved === undefined) delete process.env.CIVITAI_TOKEN; else process.env.CIVITAI_TOKEN = saved;
  } finally {
    await app.close();
    srv.close();
  }
});
