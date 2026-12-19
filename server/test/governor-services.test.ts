import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-governor-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";

// Model servers like server/images/image_server.py with server/mux_governed.py: GET /v1/models says loaded, busy,
// jobs, last_used, can_unload and need_gb; POST /admin/unload lets go unless busy (409).
async function fakeServer(id: string, over: { needGb: number; heldGb: number }) {
  const state = { loaded: false, busy: false, jobs: 0, unloads: 0, refused: 0, generations: 0, lastUsed: 0 };
  const srv = createServer(async (req: IncomingMessage, res) => {
    for await (const _ of req) void _;
    res.setHeader("content-type", "application/json");
    if (req.method === "GET") {
      return res.end(JSON.stringify({ object: "list", data: [{ id, loaded: state.loaded, busy: state.busy, jobs: state.jobs, can_unload: true,
        last_used: state.lastUsed || null, ...(state.loaded ? {} : { need_gb: over.needGb }) }] }));
    }
    if (req.url === "/admin/unload") {
      if (state.busy || state.jobs) { state.refused++; res.statusCode = 409; return res.end(JSON.stringify({ unloaded: false, busy: true, reason: "working" })); }
      const was = state.loaded; state.loaded = false; if (was) state.unloads++;
      return res.end(JSON.stringify({ unloaded: was, loaded: false }));
    }
    state.generations++; state.loaded = true; state.lastUsed = Date.now() / 1000;
    res.end(JSON.stringify({ created: 1, data: [{ b64_json: Buffer.from("png").toString("base64") }] }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("the gateway's governor: swap mode unloads an idle model server for a cold one, never a busy one, and refuses in words with Retry-After", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { saveSettings } = await import("../src/db.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { registerAdmin } = await import("../src/admin/routes.js");
  const { setGovernorMeterForTests } = await import("../src/runtime/manager.js");
  const GB = 1024 ** 3;
  const a = await fakeServer("flux-a", { needGb: 0, heldGb: 20 });
  const b = await fakeServer("qwen-b", { needGb: 30, heldGb: 30 });
  a.state.loaded = true; a.state.lastUsed = Date.now() / 1000 - 3600;
  // The Mac: 25 GB free beside the two servers; whatever server A holds comes back when it lets go
  setGovernorMeterForTests(async () => 25 + (a.state.loaded ? 0 : 20));
  upsertModel({ id: "flux-a", backend: "external", kind: "image", base_url: a.url, size_bytes: 20 * GB });
  upsertModel({ id: "qwen-b", backend: "external", kind: "image", base_url: b.url, size_bytes: 30 * GB });
  upsertRoute({ name: "image-a", kind: "image", strategy: "priority", candidates: ["flux-a"] });
  upsertRoute({ name: "image-b", kind: "image", strategy: "priority", candidates: ["qwen-b"] });
  upsertTenant({ id: "gov-test", name: "Governor test" });
  const { key } = createKey("gov-test", "test");
  saveSettings({ governorMode: "idle", governorMinHotSec: 0, memoryHeadroomGb: 10 });
  const app = Fastify();
  registerGateway(app);
  registerAdmin(app);
  const admin = { authorization: "Bearer admin-token" };
  const make = (model: string) => app.inject({ method: "POST", url: "/v1/images/generations", headers: { authorization: `Bearer ${key}` }, payload: { model, prompt: "a lamp" } });
  try {
    // idle mode: the other model server is not unloaded for room; B (30 + 10 kept, 25 free) is refused in words
    let r = await make("image-b");
    assert.equal(r.statusCode, 503, r.body);
    assert.match(JSON.parse(r.body).error.message, /not enough memory for qwen-b: it needs about 30 GB plus 10 GB kept free, 25 GB is free/);
    assert.ok(Number(r.headers["retry-after"]) > 0, "a Retry-After");
    assert.equal(a.state.unloads, 0);
    assert.equal(b.state.generations, 0);

    // swap mode, A busy with a job: never unloaded mid-job; refused, with when to ask again
    saveSettings({ governorMode: "swap" });
    a.state.jobs = 1;
    r = await make("image-b");
    assert.equal(r.statusCode, 503, r.body);
    assert.match(JSON.parse(r.body).error.message, /flux-a \(model server :\d+\) 20 GB \(busy\)/);
    assert.equal(r.headers["retry-after"], "60");
    assert.equal(a.state.unloads, 0);

    // A idle: it goes (in-process, POST /admin/unload), and B is made
    a.state.jobs = 0;
    r = await make("image-b");
    assert.equal(r.statusCode, 200, r.body);
    assert.equal(a.state.unloads, 1);
    assert.equal(b.state.generations, 1);

    // /api/admin/memory: each server's class, state, memory, and the decisions
    const mem = JSON.parse((await app.inject({ method: "GET", url: "/api/admin/memory", headers: admin })).body);
    assert.equal(mem.mode, "swap");
    const byName = (m: string) => mem.backends.find((x: { models: string[] }) => x.models.includes(m));
    assert.equal(byName("flux-a").state, "cold");
    assert.equal(byName("qwen-b").state, "hot");
    assert.equal(byName("qwen-b").class, "cold");
    assert.equal(byName("qwen-b").idleMin, 10);
    assert.ok(mem.decisions.some((d: { action: string }) => d.action === "refuse"));

    // pinned: never unloaded, even from the admin API; unpinned and idle past its time: the sweep's work
    upsertModel({ id: "qwen-b", backend: "external", kind: "image", base_url: b.url, size_bytes: 30 * GB, pinned: true });
    const pinnedTry = await app.inject({ method: "POST", url: `/api/admin/memory/unload/${encodeURIComponent(byName("qwen-b").id)}`, headers: admin });
    assert.equal(pinnedTry.statusCode, 409);
    assert.match(JSON.parse(pinnedTry.body).why, /pinned/);
    upsertModel({ id: "qwen-b", backend: "external", kind: "image", base_url: b.url, size_bytes: 30 * GB, pinned: false });
    const ok = await app.inject({ method: "POST", url: `/api/admin/memory/unload/${encodeURIComponent(byName("qwen-b").id)}`, headers: admin });
    assert.equal(ok.statusCode, 200, ok.body);
    assert.equal(b.state.loaded, false);
  } finally {
    setGovernorMeterForTests(null);
    a.close(); b.close();
    await app.close();
  }
});
