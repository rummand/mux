import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// Images as async jobs (router/image-jobs.ts): the gateway starts the job on the image server, gives the caller its own
// id, and passes status, content and cancel through; a tenant sees only its own jobs; a busy Mac is a 503 in words.
test("image jobs: 202 with mux's id, status and content through the gateway, only for the tenant that made it", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const seen: { method: string; path: string; body: Record<string, unknown> | null }[] = [];
  let busy = false;
  const jobs = new Map<string, string>();
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const raw = Buffer.concat(chunks).toString();
    seen.push({ method: req.method ?? "", path: req.url ?? "", body: raw ? JSON.parse(raw) : null });
    res.setHeader("content-type", "application/json");
    const send = (status: number, j: unknown) => { res.statusCode = status; res.end(JSON.stringify(j)); };
    if (req.method === "POST" && req.url === "/v1/images/jobs") {
      if (busy) return send(503, { error: { message: "the image server is busy with another image: try again in a few minutes", type: "server_error" } });
      jobs.set("up1", "in_progress");
      return send(202, { id: "up1", object: "image.job", status: "queued", progress: 0, step: 0, steps: 40 });
    }
    const m = /^\/v1\/images\/jobs\/(\w+)(\/content|\/cancel)?$/.exec(req.url ?? "");
    if (!m || !jobs.has(m[1])) return send(404, { error: { message: "no such image job", type: "invalid_request_error" } });
    if (m[2] === "/cancel") { jobs.set(m[1], "cancelled"); return send(200, { id: m[1], status: "cancelled" }); }
    if (m[2] === "/content") return send(200, { created: 2, model: "qwen-image-2.1-q8", data: [{ b64_json: "cG5n" }] });
    return send(200, { id: m[1], object: "image.job", status: jobs.get(m[1]), progress: 0.25, step: 10, steps: 40, seconds: 90 });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "qwen-jobs-test", backend: "external", kind: "image", base_url: url, upstream_model: "qwen-image-2.1-q8" });
  upsertRoute({ name: "image-qwen-jobs", kind: "image", strategy: "priority", candidates: ["qwen-jobs-test"] });
  upsertTenant({ id: "jobs-a", name: "jobs a" });
  upsertTenant({ id: "jobs-b", name: "jobs b" });
  const a = { authorization: `Bearer ${createKey("jobs-a", "t").key}` };
  const b = { authorization: `Bearer ${createKey("jobs-b", "t").key}` };
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  try {
    const bad = await app.inject({ method: "POST", url: "/v1/images/jobs", headers: a, payload: { model: "image-qwen-jobs" } });
    assert.equal(bad.statusCode, 400, bad.body);
    const start = await app.inject({ method: "POST", url: "/v1/images/jobs", headers: a, payload: { model: "image-qwen-jobs", prompt: "A bakery at dusk", size: "1024x1024", images: ["aGk="] } });
    assert.equal(start.statusCode, 202, start.body);
    const job = start.json() as { id: string; status: string; model: string };
    assert.match(job.id, /^imgjob_[0-9a-f]{24}$/);
    assert.equal(job.status, "queued");
    assert.equal(job.model, "qwen-jobs-test");
    assert.equal(start.headers["x-mux-route"], "image-qwen-jobs");
    assert.deepEqual(seen[0].body, { model: "qwen-image-2.1-q8", prompt: "A bakery at dusk", size: "1024x1024", images: ["aGk="] });
    const st = await app.inject({ method: "GET", url: `/v1/images/jobs/${job.id}`, headers: a });
    assert.equal(st.statusCode, 200, st.body);
    assert.deepEqual([st.json().id, st.json().status, st.json().step, st.json().steps], [job.id, "in_progress", 10, 40]);
    assert.equal(seen.at(-1)?.path, "/v1/images/jobs/up1");
    // another tenant cannot see, read or stop it
    for (const [m, p] of [["GET", ""], ["GET", "/content"], ["POST", "/cancel"]] as const)
      assert.equal((await app.inject({ method: m, url: `/v1/images/jobs/${job.id}${p}`, headers: b })).statusCode, 404);
    const content = await app.inject({ method: "GET", url: `/v1/images/jobs/${job.id}/content`, headers: a });
    assert.equal(content.statusCode, 200, content.body);
    assert.equal(content.json().data[0].b64_json, "cG5n");
    const cancel = await app.inject({ method: "POST", url: `/v1/images/jobs/${job.id}/cancel`, headers: a });
    assert.equal(cancel.json().status, "cancelled");
    // busy: a 503 in words at once, no other model tried
    busy = true;
    const n = seen.length;
    const b503 = await app.inject({ method: "POST", url: "/v1/images/jobs", headers: a, payload: { model: "image-qwen-jobs", prompt: "x" } });
    assert.equal(b503.statusCode, 503, b503.body);
    assert.match(b503.body, /busy with another image/);
    assert.equal(seen.length, n + 1);
    assert.equal((await app.inject({ method: "GET", url: "/v1/images/jobs/imgjob_nope", headers: a })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: `/v1/images/jobs/${job.id}` })).statusCode, 401);
  } finally {
    await app.close();
    srv.close();
  }
});
