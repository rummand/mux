import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// Wan 2.2 A14B on mux (route video-wan, docs/video-wan.md): its LoRA family told from real Wan LoRAs' names and shapes,
// the adult LoRAs (admin-added only, seen only by tenants with "+adult-loras", through a gateway only when it says so),
// a high/low pair brought in by either half, the prompt read for minors and non-consent with an adult LoRA, and the
// pinned built-ins (Civitai's waiting for a key).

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
// Shaped like lopi999/Wan2.2-I2V_General-NSFW-LoRA and lightx2v's Lightning (read by range request 2026-12-25), rank 1
const wan = (width = 5120, blocks = 40, prefix = "diffusion_model.blocks.", sep = ".", meta?: Record<string, string>) => st(Object.fromEntries(range(blocks).flatMap((i) => [
  [`${prefix}${i}${sep}self_attn${sep}q.lora_A.weight`, [1, width]], [`${prefix}${i}${sep}cross_attn${sep}k.lora_A.weight`, [1, width]], [`${prefix}${i}${sep}ffn${sep}0.lora_A.weight`, [1, width]],
])), meta);

test("family: Wan 2.2 A14B LoRAs (diffusers/ComfyUI names, 5120 wide, 40 blocks); 1.3B/5B and kohya names refused", async () => {
  const { parseHeader, detectFamily, modelLoraFamily } = await import("../src/loras.js");
  const fam = (b: Buffer) => detectFamily(parseHeader(b, b.length));
  assert.equal(fam(wan()), "wan22");
  assert.equal(fam(wan(5120, 40, "blocks.")), "wan22");
  for (const bad of [wan(1536, 30), wan(3072, 30), wan(5120, 40, "lora_unet_blocks_", "_")]) assert.throws(() => fam(bad), (e: { type?: string }) => e.type === "family_unsupported");
  assert.throws(() => fam(wan(5120, 40, "lora_unet_blocks_", "_")), /kohya/);
  assert.equal(modelLoraFamily({ id: "mac-studio/wan2.2-a14b", upstream_model: "wan2.2-a14b", caps: { optIn: true } }), "wan22");
});

test("adult LoRAs: admin only, behind +adult-loras, pairs, prompt rules, the gateway's word", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerLoras } = await import("../src/api/loras.js");
  const { BUILTIN_LORAS, installBuiltins, setLoraFetcher, fetched, loraDir, listLoras, ADMIN_CALLER } = await import("../src/loras.js");
  const seen: { body: Record<string, unknown>; headers: IncomingMessage["headers"] }[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const body = JSON.parse(Buffer.concat(chunks).toString() || "{}") as Record<string, unknown>;
    seen.push({ body, headers: req.headers });
    res.setHeader("content-type", "application/json");
    res.statusCode = 202;
    res.end(JSON.stringify({ id: "up1", status: "queued" }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "wan2.2-a14b", backend: "external", kind: "video", base_url: url, upstream_model: "wan2.2-a14b", caps: { optIn: true, lora_family: "wan22" } });
  upsertRoute({ name: "video-wan", kind: "video", strategy: "priority", candidates: ["wan2.2-a14b"] });
  upsertTenant({ id: "wan-adult", name: "a", allowed: ["+video-wan", "+adult-loras"] });
  upsertTenant({ id: "wan-plain", name: "p", allowed: ["+video-wan"] });
  upsertTenant({ id: "gateway-railway", name: "gw", allowed: ["+video-wan", "+adult-loras"] });
  const A = { authorization: `Bearer ${createKey("wan-adult", "t").key}` };
  const P = { authorization: `Bearer ${createKey("wan-plain", "t").key}` };
  const GW = { authorization: `Bearer ${createKey("gateway-railway", "t").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  registerLoras(app);
  try {
    // the built-ins: two pinned pairs; the Hugging Face pair fetched (stand-in Hub), the Civitai pair waits for a key
    const adult = BUILTIN_LORAS.filter((b) => b.set === "wan-adult");
    assert.deepEqual(adult.map((b) => b.id), ["wan-general-nsfw-high", "wan-general-nsfw-low", "wan-dr34ml4y-high", "wan-dr34ml4y-low"]);
    for (const b of adult) { assert.ok(b.adult); assert.match(b.sha256, /^[0-9a-f]{64}$/); assert.ok(b.licence && b.credit); }
    const files: Record<string, Buffer> = { "NSFW-22-H-e8.safetensors": wan(5120, 40, "diffusion_model.blocks.", ".", { a: "1" }), "NSFW-22-L-e8.safetensors": wan(5120, 40, "diffusion_model.blocks.", ".", { a: "2" }) };
    const pins = Object.fromEntries(Object.entries(files).map(([n, f]) => [n, createHash("sha256").update(f).digest("hex")]));
    const cubey = adult.filter((b) => b.id.startsWith("wan-general"));
    for (const b of cubey) b.sha256 = pins[b.url.split("/").pop()!];   // the stand-in files' hashes as the pins
    setLoraFetcher((async (input: string | URL | Request) => {
      const u = String(input);
      if (u.includes("/api/models/lopi999/")) return Response.json({ sha: cubey[0].revision, tags: ["lora", "not-for-all-audiences"], cardData: { license: "mit" }, siblings: Object.entries(pins).map(([rfilename, sha256]) => ({ rfilename, lfs: { sha256 } })) });
      const f = files[u.split("/").pop()!];
      return f ? new Response(f) : new Response("no", { status: 404 });
    }) as typeof fetch);
    delete process.env.CIVITAI_TOKEN;
    const { civitaiToken } = await import("../src/loras.js");
    const { config } = await import("../src/config.js");
    const { writeFileSync, rmSync } = await import("node:fs");
    const { join } = await import("node:path");
    writeFileSync(join(config.home, "civitai.env"), "CIVITAI_TOKEN=abc123\n");
    assert.equal(civitaiToken(), "abc123");
    rmSync(join(config.home, "civitai.env"));
    assert.equal(civitaiToken(), undefined);
    const started = await installBuiltins("wan-adult");
    assert.deepEqual(started.map((s) => s.status), ["fetching", "fetching", "needs_civitai_token", "needs_civitai_token"]);
    for (const s of started) await fetched(s.id);
    const rows = listLoras(ADMIN_CALLER).filter((l) => l.id.startsWith("wan-general"));
    assert.deepEqual(rows.map((r) => [r.status, r.family, r.adult, r.routes[0]]), [["ready", "wan22", true, "video-wan"], ["ready", "wan22", true, "video-wan"]], JSON.stringify(rows));
    setLoraFetcher(null);

    // seen only by a tenant with +adult-loras; through a gateway, only when the gateway says its caller is
    const ids = async (h: Record<string, string>) => (await app.inject({ method: "GET", url: "/v1/loras", headers: h })).json().data.map((l: { id: string }) => l.id).sort();
    assert.deepEqual(await ids(A), ["wan-general-nsfw-high", "wan-general-nsfw-low"]);
    assert.deepEqual(await ids(P), []);
    assert.deepEqual(await ids({ ...GW, "x-mux-lora-tenant": "blip" }), []);
    assert.deepEqual(await ids({ ...GW, "x-mux-lora-tenant": "thread", "x-mux-lora-adult": "1" }), ["wan-general-nsfw-high", "wan-general-nsfw-low"]);
    // a tenant's own adult LoRA is still refused, opted in or not
    const b = "----w";
    const up = await app.inject({ method: "POST", url: "/v1/loras", headers: { ...A, "content-type": `multipart/form-data; boundary=${b}` },
      payload: Buffer.concat([Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="name"\r\n\r\nnsfw body\r\n--${b}\r\nContent-Disposition: form-data; name="adult"\r\n\r\ntrue\r\n--${b}\r\nContent-Disposition: form-data; name="file"; filename="x.safetensors"\r\n\r\n`), wan(), Buffer.from(`\r\n--${b}--\r\n`)]) });
    assert.equal(up.statusCode, 400, up.body);
    assert.equal(up.json().error.type, "adult");

    // a request: either half brings its pair; the model server gets both files, marked adult
    const gen = (h: Record<string, string>, payload: Record<string, unknown>) => app.inject({ method: "POST", url: "/v1/videos/generations", headers: h, payload: { model: "video-wan", seconds: 2, ...payload } });
    const ok = await gen(A, { prompt: "Two adults kiss on a bed", loras: [{ id: "wan-general-nsfw-high", scale: 0.8 }] });
    assert.equal(ok.statusCode, 202, ok.body);
    const sent = seen.at(-1)!.body.loras as { id: string; scale: number; path: string; adult?: boolean }[];
    assert.deepEqual(sent.map((l) => [l.id, l.scale, l.adult, l.path]), [
      ["wan-general-nsfw-high", 0.8, true, `${loraDir()}/wan22/wan-general-nsfw-high.safetensors`], ["wan-general-nsfw-low", 0.8, true, `${loraDir()}/wan22/wan-general-nsfw-low.safetensors`]]);
    const n = seen.length;
    for (const prompt of ["a teen girl undresses", "a schoolgirl", "she is asleep", "non-consensual"]) {
      const r = await gen(A, { prompt, loras: [{ id: "wan-general-nsfw-low" }] });
      assert.equal(r.statusCode, 400, prompt);
      assert.equal(r.json().error.type, "refused_content", prompt);
    }
    const plain = await gen(P, { prompt: "Two adults kiss", loras: [{ id: "wan-general-nsfw-high" }] });
    assert.equal(plain.json().error.type, "lora_not_found");
    assert.equal(seen.length, n, "nothing reached the model server");
    // a gateway's caller with the gateway's word: the same; without it: not found
    const viaGw = await gen({ ...GW, "x-mux-lora-tenant": "thread", "x-mux-lora-adult": "1" }, { prompt: "Two adults kiss", loras: [{ id: "wan-general-nsfw-high" }] });
    assert.equal(viaGw.statusCode, 202, viaGw.body);
    const noWord = await gen({ ...GW, "x-mux-lora-tenant": "thread" }, { prompt: "Two adults kiss", loras: [{ id: "wan-general-nsfw-high" }] });
    assert.equal(noWord.json().error.type, "lora_not_found");
  } finally {
    await app.close();
    srv.close();
  }
});
