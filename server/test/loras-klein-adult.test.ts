import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// Adult LoRAs for FLUX.2 [klein] 4B (docs/adult-loras.md): the klein-adult built-ins (pinned, Civitai's key), shared to
// the tenant `owner` only and only with +adult-loras (no other tenant, no gateway caller), stacked with a character
// LoRA at a strength each, the prompt read for minors and non-consent, and an edit refused without image_source.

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
// Shaped like Party Time v2.1's klein 4B file (read by range request 2026-12-27): BFL names, 5 double, 20 single, 3072 wide
const flux2 = (meta?: Record<string, string>) => st({
  ...Object.fromEntries(range(5).map((i) => [`diffusion_model.double_blocks.${i}.img_attn.qkv.lora_A.weight`, [1, 3072]])),
  "diffusion_model.double_blocks.0.img_mlp.0.lora_B.weight": [18432, 1],
  ...Object.fromEntries(range(20).map((i) => [`diffusion_model.single_blocks.${i}.linear1.lora_A.weight`, [1, 3072]])),
}, meta);

function multipart(fields: Record<string, string>, file?: { field: string; name: string; data: Buffer }) {
  const b = "----kleinadult";
  const parts: Buffer[] = Object.entries(fields).map(([k, v]) => Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="${k}"\r\n\r\n${v}\r\n`));
  if (file) parts.push(Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="${file.field}"; filename="${file.name}"\r\nContent-Type: application/octet-stream\r\n\r\n`), file.data, Buffer.from("\r\n"));
  parts.push(Buffer.from(`--${b}--\r\n`));
  return { payload: Buffer.concat(parts), headers: { "content-type": `multipart/form-data; boundary=${b}` } };
}

test("klein adult LoRAs: owner only, stacked with a character LoRA, prompt rules, edits need image_source", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const { BUILTIN_LORAS, KLEIN_ADULT_TENANTS, LORA_FAMILIES, installBuiltins, setLoraFetcher, fetched, loraDir, listLoras, ADMIN_CALLER } = await import("../src/loras.js");
  const { config } = await import("../src/config.js");
  const { writeFileSync, rmSync } = await import("node:fs");
  const { join } = await import("node:path");
  const seen: { body: string; ct: string }[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    seen.push({ body: Buffer.concat(chunks).toString(), ct: String(req.headers["content-type"]) });
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify({ created: 1, data: [{ b64_json: "AA==" }], label_burned: true }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "flux2-klein-4b-q4", backend: "external", kind: "image", base_url: url, upstream_model: "flux2-klein-4b-q4" });
  upsertRoute({ name: "image", kind: "image", strategy: "priority", candidates: ["flux2-klein-4b-q4"] });
  upsertRoute({ name: "image-edit", kind: "image", strategy: "priority", candidates: ["flux2-klein-4b-q4"] });
  upsertTenant({ id: "owner", name: "the owner", allowed: ["image", "image-edit", "+adult-loras"] });
  upsertTenant({ id: "thread", name: "t", allowed: ["image", "+adult-loras"] });   // opted in for Wan, still never sees klein's
  upsertTenant({ id: "gateway-railway", name: "gw", allowed: ["image", "+adult-loras"] });
  const O = { authorization: `Bearer ${createKey("owner", "t").key}` };
  const T = { authorization: `Bearer ${createKey("thread", "t").key}` };
  const GW = { authorization: `Bearer ${createKey("gateway-railway", "t").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerLoras(app);
  try {
    assert.equal(LORA_FAMILIES.flux2.adult, true);
    assert.deepEqual(KLEIN_ADULT_TENANTS, ["owner"]);
    const set = BUILTIN_LORAS.filter((b) => b.set === "klein-adult");
    assert.deepEqual(set.map((b) => b.id), ["klein-party-time", "klein-nsfw-fixes"]);
    for (const b of set) { assert.ok(b.adult); assert.match(b.sha256, /^[0-9a-f]{64}$/); assert.ok(b.licence && b.credit); assert.deepEqual(b.tenants, ["owner"]); assert.match(b.url, /^https:\/\/civitai\.com\/api\/download\/models\/\d+$/); }

    // without a key: both wait; with one, fetched from a stand-in Civitai (version, model with its flags, the file)
    rmSync(join(config.home, "civitai.env"), { force: true });
    delete process.env.CIVITAI_TOKEN;
    assert.deepEqual((await installBuiltins("klein-adult")).map((s) => s.status), ["needs_civitai_token", "needs_civitai_token"]);
    const files: Record<string, Buffer> = {};
    for (const b of set) { files[b.revision.split(" ")[1]] = flux2({ name: b.id, ss_base_model_version: "flux2_klein_4b" }); b.sha256 = createHash("sha256").update(files[b.revision.split(" ")[1]]).digest("hex"); }
    setLoraFetcher((async (input: string | URL | Request) => {
      const u = new URL(String(input));
      let m = /\/api\/v1\/model-versions\/(\d+)$/.exec(u.pathname);
      if (m) return Response.json({ id: +m[1], modelId: 1000 + (+m[1] % 7), name: "4B", baseModel: "Flux.2 Klein 4B", nsfwLevel: 60, model: { name: "Female nudity", type: "LORA", nsfw: true, poi: false }, files: [{ name: `${m[1]}.safetensors`, primary: true, hashes: { SHA256: createHash("sha256").update(files[m[1]]).digest("hex").toUpperCase() } }] });
      if (/\/api\/v1\/models\/\d+$/.test(u.pathname)) return Response.json({ name: "Female nudity", tags: ["nude", "woman"], nsfw: true, poi: false, creator: { username: "maker" } });
      m = /\/api\/download\/models\/(\d+)$/.exec(u.pathname);
      return m && files[m[1]] ? new Response(files[m[1]]) : new Response("no", { status: 404 });
    }) as typeof fetch);
    writeFileSync(join(config.home, "civitai.env"), "CIVITAI_TOKEN=abc123\n");
    const started = await installBuiltins("klein-adult");
    assert.deepEqual(started.map((s) => s.status), ["fetching", "fetching"]);
    for (const s of started) await fetched(s.id);
    const rows = listLoras(ADMIN_CALLER).filter((l) => l.id.startsWith("klein-"));
    assert.deepEqual(rows.map((r) => [r.id, r.status, r.family, r.adult]).sort(), [["klein-nsfw-fixes", "ready", "flux2", true], ["klein-party-time", "ready", "flux2", true]], JSON.stringify(rows));
    setLoraFetcher(null);
    rmSync(join(config.home, "civitai.env"));

    // seen by the owner only: not by another opted-in tenant, not through the gateway even with its adult word
    const ids = async (h: Record<string, string>) => (await app.inject({ method: "GET", url: "/v1/loras", headers: h })).json().data.map((l: { id: string }) => l.id).sort();
    assert.deepEqual(await ids(O), ["klein-nsfw-fixes", "klein-party-time"]);
    assert.deepEqual(await ids(T), []);
    assert.deepEqual(await ids({ ...GW, "x-mux-lora-tenant": "thread", "x-mux-lora-adult": "1" }), []);

    // the owner's own character LoRA (as Elin's will be), stacked with the adult one, each at its own strength
    const up = await app.inject({ method: "POST", url: "/v1/loras", ...multipart({ name: "Fictional character", kind: "character", trigger_words: "chr woman" }, { field: "file", name: "chr.safetensors", data: flux2({ name: "chr" }) }), headers: { ...O, ...multipart({}).headers } });
    assert.equal(up.statusCode, 201, up.body);
    const chr = up.json().id as string;
    const gen = (h: Record<string, string>, payload: Record<string, unknown>) => app.inject({ method: "POST", url: "/v1/images/generations", headers: h, payload: { model: "image", ...payload } });
    const ok = await gen(O, { prompt: "chr woman, an adult woman of 30, nude, studio photo", loras: [{ id: chr, scale: 1 }, { id: "klein-party-time", scale: 0.7 }] });
    assert.equal(ok.statusCode, 200, ok.body);
    const sent = JSON.parse(seen.at(-1)!.body).loras as { id: string; scale: number; adult?: boolean; path: string }[];
    assert.deepEqual(sent.map((l) => [l.id, l.scale, !!l.adult]), [[chr, 1, false], ["klein-party-time", 0.7, true]]);
    assert.equal(sent[1].path, `${loraDir()}/flux2/klein-party-time.safetensors`);
    // the default strength when none is given
    await gen(O, { prompt: "an adult woman of 30, nude", loras: [{ id: "klein-party-time" }] });
    assert.equal((JSON.parse(seen.at(-1)!.body).loras as { scale: number }[])[0].scale, 0.8);

    // prompts about minors or non-consent are refused with an adult LoRA, before anything reaches the image server
    const n = seen.length;
    for (const prompt of ["a teen girl, nude", "a schoolgirl undressing", "she is asleep, nude", "a child"]) {
      const r = await gen(O, { prompt, loras: [{ id: "klein-party-time" }] });
      assert.equal(r.statusCode, 400, prompt);
      assert.equal(r.json().error.type, "refused_content", prompt);
    }
    assert.equal((await gen(T, { prompt: "an adult woman", loras: [{ id: "klein-party-time" }] })).json().error.type, "lora_not_found");
    // an edit with an adult LoRA needs image_source (generated / consented): never an undress of a photo
    const edit = (fields: Record<string, string>) => app.inject({ method: "POST", url: "/v1/images/edits", ...multipart({ model: "image-edit", prompt: "the same adult woman, nude", loras: JSON.stringify([{ id: "klein-party-time" }]), ...fields }, { field: "image", name: "a.png", data: Buffer.from("png") }), headers: { ...O, ...multipart({}).headers } });
    for (const f of [{}, { image_source: "photo" }]) {
      const r = await edit(f);
      assert.equal(r.statusCode, 400, r.body);
      assert.equal(r.json().error.type, "refused_content");
      assert.match(r.json().error.message, /image_source/);
    }
    assert.equal(seen.length, n, "nothing reached the image server");
    const e = await edit({ image_source: "generated" });
    assert.equal(e.statusCode, 200, e.body);
    // an edit without an adult LoRA needs nothing more
    const plainEdit = await app.inject({ method: "POST", url: "/v1/images/edits", ...multipart({ model: "image-edit", prompt: "a red hat", loras: JSON.stringify([{ id: chr }]) }, { field: "image", name: "a.png", data: Buffer.from("png") }), headers: { ...O, ...multipart({}).headers } });
    assert.equal(plainEdit.statusCode, 200, plainEdit.body);
  } finally {
    await app.close();
    srv.close();
  }
});
