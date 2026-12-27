import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

// Owner, 2026-12-27: when a route's first model is refused (memory, busy) and another answers, "always say it": the
// reply carries x-mux-model, x-mux-fallback-from and x-mux-fallback-reason, and an async job's JSON (at creation and in
// every status) carries fallback_from and fallback_reason. docs/tenants.md says what a tenant reads.

async function videoServer(refuse: boolean) {
  const srv = createServer(async (req, res) => {
    for await (const _ of req) void _;
    res.setHeader("content-type", "application/json");
    const path = (req.url ?? "").split("?")[0];
    if (req.method === "POST" && path === "/v1/videos/generations") {
      if (refuse) { res.statusCode = 503; res.setHeader("retry-after", "30"); return res.end(JSON.stringify({ error: { message: "not enough memory for ltx-test: it needs about 44 GB", type: "memory_busy" } })); }
      res.statusCode = 202; return res.end(JSON.stringify({ id: "up_1", object: "video", status: "queued", model: "wan-test" }));
    }
    if (path === "/v1/videos/up_1") return res.end(JSON.stringify({ id: "up_1", object: "video", status: "running", model: "wan-test", progress: 0.5 }));
    res.statusCode = 404; res.end(JSON.stringify({ error: { message: "no", type: "not_found" } }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("a video route that falls back says so: headers on the reply, fields in the job's JSON and its status", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const ltx = await videoServer(true), wan = await videoServer(false);
  upsertModel({ id: "ltx-test", backend: "external", kind: "video", base_url: ltx.url, upstream_model: "ltx-test" });
  upsertModel({ id: "wan-test", backend: "external", kind: "video", base_url: wan.url, upstream_model: "wan-test" });
  upsertRoute({ name: "video-fb", kind: "video", strategy: "priority", candidates: ["ltx-test", "wan-test"] });
  upsertTenant({ id: "fb-test", name: "Fallback test" });
  const auth = { authorization: `Bearer ${createKey("fb-test", "t").key}` };
  const app = Fastify();
  registerGateway(app);
  try {
    const r = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: auth, payload: { model: "video-fb", prompt: "an empty glass pavilion", seconds: 2 } });
    assert.equal(r.statusCode, 202, r.body);
    assert.equal(r.headers["x-mux-model"], "wan-test");
    assert.equal(r.headers["x-mux-fallback-from"], "ltx-test");
    assert.match(String(r.headers["x-mux-fallback-reason"]), /^memory_busy: not enough memory for ltx-test/);
    const j = r.json();
    assert.equal(j.fallback_from, "ltx-test");
    assert.match(j.fallback_reason, /^memory_busy: /);
    const st = (await app.inject({ method: "GET", url: `/v1/videos/${j.id}`, headers: auth })).json();
    assert.equal(st.status, "running");
    assert.equal(st.fallback_from, "ltx-test", "every status of the job says it");
    assert.match(st.fallback_reason, /^memory_busy: /);

    // The first model answers: no fallback fields, no fallback headers
    upsertRoute({ name: "video-fb", kind: "video", strategy: "priority", candidates: ["wan-test", "ltx-test"] });
    const ok = await app.inject({ method: "POST", url: "/v1/videos/generations", headers: auth, payload: { model: "video-fb", prompt: "an empty glass pavilion", seconds: 2 } });
    assert.equal(ok.statusCode, 202, ok.body);
    assert.equal(ok.headers["x-mux-fallback-from"], undefined);
    assert.equal(ok.json().fallback_from, undefined);
  } finally { ltx.close(); wan.close(); await app.close(); }
});
