import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// The LoRA library on the Mac (src/loras.ts, src/api/loras.ts): the header read and never run, the family told from
// real LoRAs' tensor names and shapes, the refusals, uploads and fetches, tenant isolation, and the `loras` field on
// images and video-hq: checked against the route's model, resolved to library files for the model server, and the
// model server's `loras_applied` passed back.

/** A safetensors file: an 8-byte length, the JSON header, then zero bytes for the tensors (BF16, 2 bytes each). */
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
// Shaped like kphil01/flux.2-klein-4b-sim-to-real (ai-toolkit, BFL names) and Lightricks' LTX-2.3 IC-LoRA, rank 1
const flux2 = (meta?: Record<string, string>) => st({
  ...Object.fromEntries(range(5).map((i) => [`diffusion_model.double_blocks.${i}.img_attn.qkv.lora_A.weight`, [1, 3072]])),
  "diffusion_model.double_blocks.0.img_mlp.0.lora_B.weight": [18432, 1],
  ...Object.fromEntries(range(20).map((i) => [`diffusion_model.single_blocks.${i}.linear1.lora_A.weight`, [1, 3072]])),
}, meta);
const ltx = (meta: Record<string, string> = { model_version: "2.3.0" }) => st(Object.fromEntries(range(48).map((i) => [`diffusion_model.transformer_blocks.${i}.attn1.to_q.lora_A.weight`, [1, 4096]])), meta);
const flux3 = () => st({ "diffusion_model.content_mode_blocks.image.0.attn_out.lora_down.weight": [1, 3072], "diffusion_model.single_blocks.27.linear1.lora_down.weight": [1, 3072] });
const flux1 = () => st({ ...Object.fromEntries(range(19).map((i) => [`transformer.transformer_blocks.${i}.attn.to_q.lora_A.weight`, [1, 3072]])), "transformer.single_transformer_blocks.37.attn.to_q.lora_A.weight": [1, 3072] });

function multipart(fields: Record<string, string>, file?: { name: string; data: Buffer }) {
  const b = "----muxloratest";
  const parts: Buffer[] = Object.entries(fields).map(([k, v]) => Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="${k}"\r\n\r\n${v}\r\n`));
  if (file) parts.push(Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="${file.name}"\r\nContent-Type: application/octet-stream\r\n\r\n`), file.data, Buffer.from("\r\n"));
  parts.push(Buffer.from(`--${b}--\r\n`));
  return { payload: Buffer.concat(parts), headers: { "content-type": `multipart/form-data; boundary=${b}` } };
}

test("header: parsed, never run; malformed files refused", async () => {
  const { parseHeader, detectFamily } = await import("../src/loras.js");
  const f = flux2();
  assert.equal(detectFamily(parseHeader(f, f.length)), "flux2");
  for (const bad of [Buffer.from("PK\x03\x04 a zip, a pickle"), Buffer.alloc(4), (() => { const x = Buffer.from(f); x.writeBigUInt64LE(10n ** 12n); return x; })(),
    (() => { const j = Buffer.from("[1,2]"); const l = Buffer.alloc(8); l.writeBigUInt64LE(BigInt(j.length)); return Buffer.concat([l, j]); })(),
    (() => { const j = Buffer.from(JSON.stringify({ t: { dtype: "F32", shape: [4], data_offsets: [0, 999] } })); const l = Buffer.alloc(8); l.writeBigUInt64LE(BigInt(j.length)); return Buffer.concat([l, j, Buffer.alloc(16)]); })()]) {
    assert.throws(() => parseHeader(bad, bad.length), (e: { type?: string }) => e.type === "not_safetensors");
  }
});

test("family: FLUX.2 klein 4B and 9B, FLUX 3 Klein and LTX-2.3 told apart; FLUX.1 and other LTX versions refused", async () => {
  const { parseHeader, detectFamily } = await import("../src/loras.js");
  const fam = (b: Buffer) => detectFamily(parseHeader(b, b.length));
  assert.equal(fam(flux2()), "flux2");
  assert.equal(fam(st({ "transformer.single_transformer_blocks.3.attn.to_qkv_mlp_proj.lora_A.weight": [1, 3072] })), "flux2");
  assert.equal(fam(flux3()), "flux3");
  assert.equal(fam(ltx()), "ltx2");
  assert.equal(fam(ltx({})), "ltx2");   // Lightricks' camera LoRAs carry no model_version
  // FLUX.2 klein 9B (since 2026-12-28): BFL's names and mflux's own (what mux's trainer writes for the 9B Base)
  assert.equal(fam(st({ "diffusion_model.double_blocks.0.img_attn.qkv.lora_A.weight": [1, 4096], "diffusion_model.double_blocks.0.img_mlp.0.lora_B.weight": [24576, 1] })), "flux2-9b");
  assert.equal(fam(st({ "transformer.transformer_blocks.7.attn.to_q.lora_A.weight": [1, 4096], "transformer.single_transformer_blocks.23.attn.to_qkv_mlp_proj.lora_A.weight": [1, 4096] })), "flux2-9b");
  for (const b of [flux1(), ltx({ model_version: "2.5.0" }), st({ "lora_te_text_model.encoder.layers.0.mlp.fc1.lora_down.weight": [1, 768] }),
    // FLUX.2 dev (6144 wide) and a 4096-wide one with more single blocks than klein 9B has
    st({ "diffusion_model.double_blocks.0.img_attn.qkv.lora_A.weight": [1, 6144], "diffusion_model.double_blocks.0.img_mlp.0.lora_B.weight": [36864, 1] }),
    st({ "transformer.single_transformer_blocks.30.attn.to_qkv_mlp_proj.lora_A.weight": [1, 4096] })]) {
    assert.throws(() => fam(b), (e: { type?: string }) => e.type === "family_unsupported");
  }
});

test("refusals: likeness, illegal and adult by name, tags and metadata; plain words pass", async () => {
  const { screen } = await import("../src/loras.js");
  const type = (texts: string[], flags = {}) => { try { screen(texts, flags); return "ok"; } catch (e) { return (e as { type: string }).type; } };
  assert.equal(type(["Pixel art", "sprite, game-asset", "Essex cottages"]), "ok");
  assert.equal(type(["Celebrity lookalike v2"]), "likeness");
  assert.equal(type(["someone"], { poi: true }), "likeness");
  assert.equal(type(["NSFW body"]), "adult");
  assert.equal(type(["style"], { nsfw: true }), "adult");
  assert.equal(type(["not-for-all-audiences"]), "adult");
  assert.equal(type(["loli style"]), "refused_content");
  assert.equal(type(["teen", "nude"]), "refused_content");
});

test("library, uploads, fetches, tenant isolation, and the loras field on image and video-hq", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const { setLoraFetcher, fetched, loraDir } = await import("../src/loras.js");
  // Stand-ins for the image server and the video-hq server: they record what mux sent and answer as the real ones do
  const seen: { path: string; body: Record<string, unknown> }[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const raw = Buffer.concat(chunks).toString();
    // JSON, or an edit's multipart form (only its `loras` field matters here)
    const body = (/^multipart/.test(req.headers["content-type"] ?? "")
      ? { loras: JSON.parse(/name="loras"\r\n\r\n([^\r]*)\r\n/.exec(raw)?.[1] ?? "null") }
      : JSON.parse(raw || "{}")) as Record<string, unknown>;
    seen.push({ path: req.url ?? "", body });
    const applied = Array.isArray(body.loras) ? (body.loras as { id: string; scale: number; sha256: string }[]).map(({ id, scale, sha256 }) => ({ id, scale, sha256 })) : undefined;
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/v1/videos")) { res.statusCode = 202; return res.end(JSON.stringify({ id: "up1", status: "queued", ...(applied ? { loras_applied: applied } : {}) })); }
    res.end(JSON.stringify({ created: 1, data: [{ b64_json: "cG5n" }], ...(applied ? { loras_applied: applied } : {}) }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "flux2-klein-4b", backend: "external", kind: "image", base_url: url, upstream_model: "flux2-klein-4b" });
  upsertModel({ id: "ltx-2.3-22b", backend: "external", kind: "video", base_url: url, upstream_model: "ltx-2.3-22b", caps: { optIn: true } });
  upsertRoute({ name: "image", kind: "image", strategy: "priority", candidates: ["flux2-klein-4b"] });
  upsertRoute({ name: "video-hq", kind: "video", strategy: "priority", candidates: ["ltx-2.3-22b"] });
  upsertTenant({ id: "lora-a", name: "a", allowed: ["image", "+video-hq"] });
  upsertTenant({ id: "lora-b", name: "b", allowed: ["image"] });
  upsertTenant({ id: "gateway-railway", name: "gw", allowed: ["image", "+video-hq"] });
  const A = { authorization: `Bearer ${createKey("lora-a", "t").key}` };
  const B = { authorization: `Bearer ${createKey("lora-b", "t").key}` };
  const GW = createKey("gateway-railway", "t").key;
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerLoras(app);
  try {
    // ── an upload: 201 with the LoRA, its family, routes and SHA-256; the file in loras/<family>/<id>.safetensors
    const file = flux2({ name: "pixel art" });
    const up = await app.inject({ method: "POST", url: "/v1/loras", ...multipart({ name: "Pixel art", licence: "Apache-2.0", credit: "Limbicnation", trigger_words: "pixel, sprite", kind: "style" }, { name: "pixel.safetensors", data: file }), headers: { ...A, ...multipart({}).headers } });
    assert.equal(up.statusCode, 201, up.body);
    const lora = up.json() as { id: string; family: string; routes: string[]; sha256: string; size_bytes: number; owner_tenant: string; trigger_words: string[]; kind: string };
    assert.deepEqual([lora.family, lora.routes, lora.size_bytes, lora.owner_tenant, lora.trigger_words, lora.kind], ["flux2", ["image", "image-edit"], file.length, "lora-a", ["pixel", "sprite"], "style"]);
    assert.equal(lora.sha256, createHash("sha256").update(file).digest("hex"));
    assert.ok(existsSync(`${loraDir()}/flux2/${lora.id}.safetensors`));
    // refusals on upload
    const refuse = async (fields: Record<string, string>, name: string, data: Buffer) => {
      const r = await app.inject({ method: "POST", url: "/v1/loras", ...multipart(fields, { name, data }), headers: { ...A, ...multipart({}).headers } });
      assert.equal(r.statusCode, 400, r.body);
      return r.json().error.type as string;
    };
    assert.equal(await refuse({}, "x.ckpt", file), "not_safetensors");
    assert.equal(await refuse({}, "x.safetensors", Buffer.from("not a header at all")), "not_safetensors");
    assert.equal(await refuse({ name: "Famous actress likeness" }, "x.safetensors", file), "likeness");
    assert.equal(await refuse({}, "x.safetensors", flux2({ ss_tag_frequency: JSON.stringify({ "10_set": { nude: 3, woman: 9 } }) })), "adult");
    assert.equal(await refuse({}, "x.safetensors", flux1()), "family_unsupported");

    // ── tenant isolation: B sees, uses and deletes nothing of A's
    assert.deepEqual((await app.inject({ method: "GET", url: "/v1/loras", headers: A })).json().data.map((l: { id: string }) => l.id), [lora.id]);
    assert.deepEqual((await app.inject({ method: "GET", url: "/v1/loras", headers: B })).json().data, []);
    assert.equal((await app.inject({ method: "GET", url: `/v1/loras/${lora.id}`, headers: B })).statusCode, 404);
    assert.equal((await app.inject({ method: "DELETE", url: `/v1/loras/${lora.id}`, headers: B })).statusCode, 404);
    const useB = await app.inject({ method: "POST", url: "/v1/images/generations", headers: B, payload: { model: "image", prompt: "a cat", loras: [{ id: lora.id, scale: 1 }] } });
    assert.equal(useB.statusCode, 400);
    assert.equal(useB.json().error.type, "lora_not_found");
    // a gateway's tenants are kept apart on the node too: thread's LoRA is not blip's
    const viaThread = await app.inject({ method: "POST", url: "/v1/loras", ...multipart({}, { name: "t.safetensors", data: flux2() }), headers: { authorization: `Bearer ${GW}`, "x-mux-lora-tenant": "thread", ...multipart({}).headers } });
    assert.equal(viaThread.statusCode, 201, viaThread.body);
    assert.equal(viaThread.json().owner_tenant, "thread");
    const gwList = async (t: string) => (await app.inject({ method: "GET", url: "/v1/loras", headers: { authorization: `Bearer ${GW}`, "x-mux-lora-tenant": t } })).json().data.map((l: { id: string }) => l.id);
    assert.deepEqual(await gwList("thread"), [viaThread.json().id]);
    assert.deepEqual(await gwList("blip"), []);
    // the header means nothing from a tenant that is not a gateway's
    assert.deepEqual((await app.inject({ method: "GET", url: "/v1/loras", headers: { ...B, "x-mux-lora-tenant": "thread" } })).json().data, []);

    // ── the request field: resolved to the library file for the image server; loras_applied comes back
    const gen = await app.inject({ method: "POST", url: "/v1/images/generations", headers: A, payload: { model: "image", prompt: "a cat", loras: [{ id: lora.id, scale: 0.6 }] } });
    assert.equal(gen.statusCode, 200, gen.body);
    assert.deepEqual(gen.json().loras_applied, [{ id: lora.id, scale: 0.6, sha256: lora.sha256 }]);
    const sent = seen.at(-1)!.body.loras as { id: string; scale: number; path: string; sha256: string }[];
    assert.deepEqual([sent[0].id, sent[0].scale, sent[0].path], [lora.id, 0.6, `${loraDir()}/flux2/${lora.id}.safetensors`]);
    // no scale: the LoRA's default
    await app.inject({ method: "POST", url: "/v1/images/generations", headers: A, payload: { model: "image", prompt: "a cat", loras: [{ id: lora.id }] } });
    assert.equal((seen.at(-1)!.body.loras as { scale: number }[])[0].scale, 1);
    // an edit (multipart): `loras` as a JSON field, rewritten in the form
    const mp = multipart({ model: "image", prompt: "blue", loras: JSON.stringify([{ id: lora.id, scale: 1.2 }]) });
    const edit = await app.inject({ method: "POST", url: "/v1/images/edits", headers: { ...A, ...mp.headers }, payload: mp.payload });
    assert.equal(edit.statusCode, 200, edit.body);
    assert.equal(edit.json().loras_applied[0].scale, 1.2);
    // limits: at most 3, scale 0–2, unknown ids, wrong family
    const err = async (payload: Record<string, unknown>, path = "/v1/images/generations") => {
      const r = await app.inject({ method: "POST", url: path, headers: A, payload });
      assert.equal(r.statusCode, 400, r.body);
      return r.json().error.type as string;
    };
    const n = seen.length;
    assert.equal(await err({ model: "image", prompt: "x", loras: [1, 2, 3, 4].map(() => ({ id: lora.id, scale: 1 })) }), "invalid_request");
    assert.equal(await err({ model: "image", prompt: "x", loras: [{ id: lora.id, scale: 2.5 }] }), "invalid_request");
    assert.equal(await err({ model: "image", prompt: "x", loras: [{ id: lora.id, scale: -0.1 }] }), "invalid_request");
    assert.equal(await err({ model: "image", prompt: "x", loras: [{ id: "lora_nope", scale: 1 }] }), "lora_not_found");
    assert.equal(await err({ model: "video-hq", prompt: "x", seconds: 2, loras: [{ id: lora.id, scale: 1 }] }, "/v1/videos/generations"), "lora_family_mismatch");
    assert.equal(seen.length, n, "nothing reached a model server");

    // ── video-hq: an LTX-2.3 LoRA (as the admin adds the built-in camera ones) goes to the video server as a file
    const admin = { authorization: "Bearer dev" };
    const cam = await app.inject({ method: "POST", url: "/api/admin/loras", ...multipart({ id: "ltx-camera-dolly-in", kind: "camera", licence: "LTX-2 Community License" }, { name: "dolly-in.safetensors", data: ltx({}) }), headers: { ...admin, ...multipart({}).headers } });
    assert.equal(cam.statusCode, 201, cam.body);
    assert.deepEqual([cam.json().id, cam.json().family, cam.json().routes, cam.json().owner_tenant], ["ltx-camera-dolly-in", "ltx2", ["video-hq"], null]);
    // shared: A (allowed +video-hq) sees it, B (image only) does not
    assert.ok((await app.inject({ method: "GET", url: "/v1/loras", headers: A })).json().data.some((l: { id: string }) => l.id === "ltx-camera-dolly-in"));
    assert.ok(!(await app.inject({ method: "GET", url: "/v1/loras", headers: B })).json().data.some((l: { id: string }) => l.id === "ltx-camera-dolly-in"));
    const vid = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: A, payload: { model: "video-hq", prompt: "a hall", seconds: 2, loras: [{ id: "ltx-camera-dolly-in", scale: 1 }] } });
    assert.equal(vid.statusCode, 202, vid.body);
    assert.deepEqual(vid.json().loras_applied, [{ id: "ltx-camera-dolly-in", scale: 1, sha256: cam.json().sha256 }]);
    assert.equal((seen.at(-1)!.body.loras as { path: string }[])[0].path, `${loraDir()}/ltx2/ltx-camera-dolly-in.safetensors`);
    assert.equal(await err({ model: "image", prompt: "x", loras: [{ id: "ltx-camera-dolly-in", scale: 1 }] }), "lora_family_mismatch");
    assert.equal(await err({ model: "video-hq", prompt: "x", seconds: 2, loras: [{ id: "ltx-camera-dolly-in" }, { id: lora.id }] }, "/v1/videos/generations"), "lora_family_mismatch");
    // a tenant cannot delete a shared one; the admin can give it to some tenants only
    assert.equal((await app.inject({ method: "DELETE", url: "/v1/loras/ltx-camera-dolly-in", headers: A })).statusCode, 403);
    const patch = await app.inject({ method: "PATCH", url: "/api/admin/loras/ltx-camera-dolly-in", headers: { ...admin, "content-type": "application/json" }, payload: { tenants: ["gateway-railway:thread"] } });
    assert.equal(patch.statusCode, 200, patch.body);
    assert.ok(!(await app.inject({ method: "GET", url: "/v1/loras", headers: A })).json().data.some((l: { id: string }) => l.id === "ltx-camera-dolly-in"));
    assert.equal((await app.inject({ method: "GET", url: "/api/admin/loras" })).statusCode, 401);

    // ── a file changed on disk after it was added is refused before use
    const { writeFileSync } = await import("node:fs");
    writeFileSync(`${loraDir()}/flux2/${lora.id}.safetensors`, flux2({ changed: "yes" }));
    const bad = await app.inject({ method: "POST", url: "/v1/images/generations", headers: A, payload: { model: "image", prompt: "x", loras: [{ id: lora.id, scale: 1 }] } });
    assert.equal(bad.json().error.type, "lora_corrupt");

    // ── a fetch from Hugging Face: pinned to the commit, redirected to its CDN, the hash checked; other hosts refused
    const hfFile = flux2();
    const hfSha = createHash("sha256").update(hfFile).digest("hex");
    const asked: string[] = [];
    setLoraFetcher((async (input: string | URL | Request, init?: RequestInit) => {
      const u = String(input);
      asked.push(u);
      if (u.startsWith("https://huggingface.co/api/models/org/klein-lora/revision/main")) return Response.json({ sha: "abc123", tags: ["lora", "pixel-art"], cardData: { license: "apache-2.0" }, author: "org", siblings: [{ rfilename: "w.safetensors", lfs: { sha256: hfSha } }] });
      if (u === "https://huggingface.co/org/klein-lora/resolve/abc123/w.safetensors") { assert.equal(init?.redirect, "manual"); return new Response(null, { status: 302, headers: { location: "https://cdn-lfs.huggingface.co/x/w" } }); }
      if (u === "https://cdn-lfs.huggingface.co/x/w") return new Response(hfFile);
      if (u.startsWith("https://huggingface.co/api/models/org/evil/")) return Response.json({ sha: "def", tags: [], siblings: [{ rfilename: "w.safetensors" }] });
      if (u === "https://huggingface.co/org/evil/resolve/def/w.safetensors") return new Response(null, { status: 302, headers: { location: "https://evil.example.com/w" } });
      return new Response("no", { status: 404 });
    }) as typeof fetch);
    const fe = await app.inject({ method: "POST", url: "/v1/loras", headers: A, payload: { url: "https://huggingface.co/org/klein-lora", file: "w.safetensors" } });
    assert.equal(fe.statusCode, 202, fe.body);
    await fetched(fe.json().id);
    const got = (await app.inject({ method: "GET", url: `/v1/loras/${fe.json().id}`, headers: A })).json();
    assert.deepEqual([got.status, got.family, got.revision, got.sha256, got.licence], ["ready", "flux2", "abc123", hfSha, "apache-2.0"], JSON.stringify(got));
    const ev = await app.inject({ method: "POST", url: "/v1/loras", headers: A, payload: { url: "https://huggingface.co/org/evil/resolve/main/w.safetensors" } });
    assert.equal(ev.statusCode, 202, ev.body);
    await fetched(ev.json().id);
    const evGot = (await app.inject({ method: "GET", url: `/v1/loras/${ev.json().id}`, headers: A })).json();
    assert.equal(evGot.status, "failed");
    assert.match(evGot.error, /source_refused/);
    assert.ok(!asked.some((u) => u.includes("evil.example.com")), "never fetched from outside");
    for (const u of ["http://huggingface.co/org/r/resolve/main/w.safetensors", "https://example.com/w.safetensors", "https://huggingface.co.evil.com/a/b/resolve/main/w.safetensors"]) {
      const r = await app.inject({ method: "POST", url: "/v1/loras", headers: A, payload: { url: u } });
      assert.equal(r.statusCode, 400, u);
      assert.equal(r.json().error.type, "source_refused", u);
    }
    setLoraFetcher(null);

    // ── the owner deletes it; the file goes
    assert.equal((await app.inject({ method: "DELETE", url: `/v1/loras/${fe.json().id}`, headers: A })).statusCode, 204);
    assert.ok(!existsSync(`${loraDir()}/flux2/${fe.json().id}.safetensors`));
  } finally {
    await app.close();
    srv.close();
  }
});

test("built-ins: Lightricks' seven camera LoRAs under the contract's ids, pinned, hash-checked, marked as a trial; the 2.5 GB cap", async () => {
  const { BUILTIN_LORAS, MAX_LORA_BYTES, installBuiltins, setLoraFetcher, fetched, download, listLoras, ADMIN_CALLER } = await import("../src/loras.js");
  assert.equal(MAX_LORA_BYTES, 2.5 * 1024 ** 3);
  const CAMERA = BUILTIN_LORAS.filter((b) => b.set === "ltx-camera");
  assert.deepEqual(CAMERA.map((b) => b.id), ["dolly-in", "dolly-out", "dolly-left", "dolly-right", "jib-up", "jib-down", "static"].map((m) => `ltx-camera-${m}`));
  for (const b of CAMERA) {
    assert.match(b.url, /^https:\/\/huggingface\.co\/Lightricks\/LTX-2-19b-LoRA-Camera-Control-[A-Za-z-]+\/resolve\/[0-9a-f]{40}\/ltx-2-19b-lora-camera-control-[a-z-]+\.safetensors$/);
    assert.match(b.sha256, /^[0-9a-f]{64}$/);
    assert.ok(b.size <= MAX_LORA_BYTES, `${b.id} fits under the cap`);
    assert.match(b.notes, /LTX-2 19B.*trial/);
    assert.match(b.licence, /LTX-2 Community License/);
  }
  // the cap: a 2.2 GB download (jib, static) is let through, 2.6 GB is refused before a byte is written
  const sized = (bytes: number) => (async () => new Response("x", { headers: { "content-length": String(bytes) } })) as unknown as typeof fetch;
  const { mkdtempSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const dir = mkdtempSync(`${tmpdir()}/cap-`);
  setLoraFetcher(sized(2214978664));
  assert.equal((await download({ site: "huggingface.co", download: "https://huggingface.co/a/b/resolve/c/d.safetensors" }, `${dir}/ok`)).size, 1);
  setLoraFetcher(sized(2.6 * 1024 ** 3));
  await assert.rejects(download({ site: "huggingface.co", download: "https://huggingface.co/a/b/resolve/c/d.safetensors" }, `${dir}/big`), (e: { type?: string }) => e.type === "too_large");
  // a file that is not the pinned one is refused (sha256_mismatch), and nothing lands in the library
  const wrong = ltx({});
  setLoraFetcher((async (input: string | URL | Request) => {
    const u = String(input);
    if (u.includes("/api/models/")) { const b = BUILTIN_LORAS.find((x) => u.includes(x.url.split("/")[4]))!; return Response.json({ sha: b.revision, tags: ["lora", "camera-motion"], siblings: [{ rfilename: b.url.split("/").pop(), lfs: { sha256: b.sha256 } }] }); }
    return new Response(wrong);
  }) as typeof fetch);
  const started = await installBuiltins();
  assert.equal(started.length, 7);
  for (const s of started) await fetched(s.id);
  const rows = listLoras(ADMIN_CALLER).filter((l) => l.id.startsWith("ltx-camera-"));
  assert.equal(rows.length, 7);
  for (const r of rows) { assert.equal(r.status, "failed"); assert.match(r.error ?? "", /sha256_mismatch/); assert.match(r.notes, /trial/); }
  setLoraFetcher(null);
});
