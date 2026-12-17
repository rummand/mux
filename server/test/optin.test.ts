import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import Fastify from "fastify";

// Opt-in models (Caps.optIn): Chroma1-HD, the adult-content model on route image-adult (docs/chroma.md). A tenant
// reaches it only by naming it in `allowed` ("+image-adult" adds it, a plain entry too); "everything" (an empty list)
// does not include it, and it never answers as a backup, in a route that lists no models, or as a rescue.

test("mayUse: plain entries restrict, +name only adds, an opt-in name must be named", async () => {
  const { mayUse } = await import("../src/tenants.js");
  assert.equal(mayUse({ allowed: [] }, "image"), true);
  assert.equal(mayUse({ allowed: [] }, "image-adult", true), false);
  assert.equal(mayUse({ allowed: ["+image-adult"] }, "image"), true, "a + entry does not restrict the rest");
  assert.equal(mayUse({ allowed: ["+image-adult"] }, "image-adult", true), true);
  assert.equal(mayUse({ allowed: ["image-adult"] }, "image-adult", true), true);
  assert.equal(mayUse({ allowed: ["image"] }, "image-adult", true), false);
  assert.equal(mayUse({ allowed: ["image", "+image-adult"] }, "video"), false);
  assert.equal(mayUse({ allowed: ["+image-adult"] }, "chroma1-hd", true), false, "the route opted in is not the model by name");
});

test("opt-in: image-adult answers only for a tenant that names it; never through everything, a backup or a bare route", async () => {
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const seen: string[] = [];
  const srv = createServer(async (req: IncomingMessage, res) => {
    for await (const _ of req) { /* drain */ }
    seen.push(req.url ?? "");
    res.setHeader("content-type", "application/json");
    // The plain model fails, so a route would try whatever stands behind it
    if ((req.url ?? "").includes("plain-upstream")) { res.statusCode = 500; res.end('{"error":{"message":"boom"}}'); return; }
    res.end(JSON.stringify({ created: 1, model: "chroma1-hd", label_burned: true, data: [{ b64_json: "cG5n" }] }));
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "chroma-test", backend: "external", kind: "image", base_url: url, upstream_model: "chroma1-hd", caps: { quality: 10, speed: 9, optIn: true } });
  upsertModel({ id: "plain-test", backend: "external", kind: "image", base_url: url, upstream_model: "plain-upstream" });
  upsertRoute({ name: "image-adult", kind: "image", strategy: "priority", candidates: ["chroma-test"] });
  upsertRoute({ name: "image", kind: "image", strategy: "quality", candidates: [] });   // every image model of its kind
  const key = (id: string, allowed: string[]) => { upsertTenant({ id, name: id, allowed }); return createKey(id, "test").key; };
  const everything = key("optin-all", []);
  const opted = key("optin-plus", ["+image-adult"]);
  const plain = key("optin-plain", ["image-adult"]);
  const narrow = key("optin-narrow", ["image"]);
  const app = Fastify();
  registerGateway(app);
  const gen = (k: string, model: string) => app.inject({ method: "POST", url: "/v1/images/generations", headers: { authorization: `Bearer ${k}` }, payload: { model, prompt: "a still life of pears", size: "1024x1024" } });
  const listed = async (k: string) => (JSON.parse((await app.inject({ method: "GET", url: "/v1/models", headers: { authorization: `Bearer ${k}` } })).body).data as { id: string }[]).map((x) => x.id);
  try {
    for (const [k, name] of [[everything, "image-adult"], [everything, "chroma-test"], [narrow, "image-adult"], [opted, "chroma-test"]] as const) {
      const r = await gen(k, name);
      assert.equal(r.statusCode, 403, `${name}: ${r.body}`);
      assert.match(JSON.parse(r.body).error.message, /may not use/);
    }
    assert.ok(!seen.some((u) => u.includes("chroma1-hd")), "nothing reached the opt-in model");
    // A bare route (no models listed) takes every image model but this one, and it is no backup when the other fails
    const bare = await gen(everything, "image");
    assert.equal(bare.statusCode, 503, bare.body);
    const byName = await gen(everything, "plain-test");
    assert.equal(byName.statusCode, 503, byName.body);
    assert.ok(!seen.some((u) => u.includes("chroma1-hd")), "never a backup or a member of a bare route");
    assert.ok(!(await listed(everything)).some((n) => n === "image-adult" || n === "chroma-test"));

    for (const k of [opted, plain]) {
      const r = await gen(k, "image-adult");
      assert.equal(r.statusCode, 200, r.body);
      assert.equal(r.headers["x-mux-route"], "image-adult");
      assert.equal(r.headers["x-mux-model"], "chroma-test");
      assert.equal(JSON.parse(r.body).label_burned, true);
    }
    assert.equal(seen.filter((u) => u === "/v1/images/generations?model=chroma1-hd").length, 2);
    assert.ok((await listed(opted)).includes("image-adult"));
    assert.ok((await listed(opted)).includes("image"), "+image-adult does not narrow the rest");
    assert.ok(!(await listed(opted)).includes("chroma-test"));
  } finally {
    await app.close();
    srv.close();
  }
});
