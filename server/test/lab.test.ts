import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createHash } from "node:crypto";

const dir = mkdtempSync(join(tmpdir(), "mux-lab-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_ADMIN_TOKEN = "admin-token";

const PHOTO = Buffer.from("\xff\xd8 a room photo heron-2291").toString("base64");
const PORTRAIT = Buffer.from("\x89PNG an invented face wren-5530").toString("base64");
const CLIP = Buffer.from("\x00\x00\x00\x18ftypisom labelled clip");
const LAYOUT = { units: "m", rooms: [{ id: "room_0", polygon: [[0, 0], [9.5, 0], [9.5, 2.9], [0, 2.9]], floor_y: 0, ceiling_y: 2.7, doors: [], windows: [] }], cameras: [], scale_note: "MapAnything", confidence: 0.8 };

// A lab server like server/lab/*_server.py (lab_jobs.py), with the same contract and its own ids.
async function fakeLabServer(what: "polylayout" | "portrait") {
  const state = { created: [] as Record<string, unknown>[], jobs: new Map<string, string>(), asked: [] as string[], busy: false };
  const srv = createServer(async (req: IncomingMessage, res) => {
    const chunks: Buffer[] = [];
    for await (const c of req) chunks.push(c as Buffer);
    const send = (status: number, obj: unknown) => { res.statusCode = status; res.setHeader("content-type", "application/json"); res.end(JSON.stringify(obj)); };
    const [path] = (req.url ?? "").split("?");
    state.asked.push(req.url ?? "");
    if (req.method === "GET" && (path === "/v1/models" || path === "/health")) return send(200, { object: "list", data: [{ id: what, loaded: false }] });
    if (req.method === "POST" && path === `/v1/lab/${what}`) {
      const b = JSON.parse(Buffer.concat(chunks).toString()) as Record<string, unknown>;
      if (b.fps === 99) return send(400, { error: { message: "fps must be a whole number from 12 to 30", type: "invalid_request" } });
      if (state.busy) return send(429, { error: { message: "4 portrait jobs are already waiting or running; try again later", type: "queue_full" } });
      state.created.push(b);
      const id = `up_${state.created.length}`;
      state.jobs.set(id, "queued");
      return send(202, { id, object: `lab.${what}`, status: "queued", model: what });
    }
    const m = new RegExp(`^/v1/lab/${what}/([^/]+)(?:/(\\w+))?$`).exec(path);
    if (m && state.jobs.has(m[1])) {
      if (m[2] === "cancel") { state.jobs.set(m[1], "cancelled"); return send(200, { id: m[1], status: "cancelled" }); }
      if (m[2] === "video" || m[2] === "preview") { res.statusCode = 200; res.setHeader("content-type", m[2] === "video" ? "video/mp4" : "image/png"); return res.end(m[2] === "video" ? CLIP : Buffer.from(`\x89PNG ${req.url}`)); }
      if (m[2]) return send(404, { error: { message: "no such file", type: "not_found" } });
      return send(200, { id: m[1], object: `lab.${what}`, status: "succeeded", progress: 1, ...(what === "polylayout" ? { result: LAYOUT } : { label_burned: true, stats: { frames: 64 } }) });
    }
    send(404, { error: { message: "not found", type: "not_found" } });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  return { state, url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`, close: () => srv.close() };
}

test("lab: info, opt-in, layouts and portraits through the gateway; consent required and logged; only the tenant's own jobs", async () => {
  const Fastify = (await import("fastify")).default;
  const { upsertTenant, createKey } = await import("../src/tenants.js");
  const { upsertModel, upsertRoute } = await import("../src/models.js");
  const { registerGateway } = await import("../src/api/gateway.js");
  const { consentLog } = await import("../src/router/lab.js");
  const app = Fastify({ bodyLimit: 64 * 1024 * 1024 });
  registerGateway(app);
  upsertTenant({ id: "thread-l", name: "Thread", allowed: ["+lab-polylayout", "+lab-portrait"] });
  upsertTenant({ id: "plain-l", name: "Everything else" });
  upsertTenant({ id: "other-l", name: "Another Lab user", allowed: ["+lab-polylayout", "+lab-portrait"] });
  const thread = { authorization: `Bearer ${createKey("thread-l", "t").key}` };
  const plain = { authorization: `Bearer ${createKey("plain-l", "p").key}` };
  const other = { authorization: `Bearer ${createKey("other-l", "o").key}` };

  // Before the Mac has the routes: the Lab says why, and a job is 503 in words
  const before = JSON.parse((await app.inject({ method: "GET", url: "/v1/lab", headers: thread })).body);
  assert.equal(before.polylayout.available, false);
  assert.match(before.polylayout.why, /deploy\/lab-polylayout\.sh/);
  assert.equal(before.portrait.live.available, false, "live driving is off until the Mac reaches 10 fps");
  assert.equal((await app.inject({ method: "GET", url: "/v1/lab" })).statusCode, 401);

  const layout = await fakeLabServer("polylayout");
  const portrait = await fakeLabServer("portrait");
  upsertModel({ id: "polylayout", backend: "external", kind: "lab", base_url: layout.url, upstream_model: "polylayout", caps: { optIn: true } });
  upsertModel({ id: "personalive", backend: "external", kind: "lab", base_url: portrait.url, upstream_model: "personalive", caps: { optIn: true } });
  upsertRoute({ name: "lab-polylayout", kind: "lab", strategy: "priority", candidates: ["polylayout"] });
  upsertRoute({ name: "lab-portrait", kind: "lab", strategy: "priority", candidates: ["personalive"] });
  try {
    const info = JSON.parse((await app.inject({ method: "GET", url: "/v1/lab", headers: thread })).body);
    assert.equal(info.polylayout.available, true, JSON.stringify(info));
    assert.equal(info.portrait.available, true);
    assert.deepEqual(info.polylayout.photos, [3, 30]);
    const plainInfo = JSON.parse((await app.inject({ method: "GET", url: "/v1/lab", headers: plain })).body);
    assert.equal(plainInfo.portrait.available, false, "opt-in: a tenant that does not name the route has no Lab");
    assert.match(plainInfo.portrait.why, /\+lab-portrait/);

    // PolyLayout
    const ask = { images_b64: [PHOTO, PHOTO, PHOTO, PHOTO], known: { ceiling_m: 2.7 } };
    assert.equal((await app.inject({ method: "POST", url: "/v1/lab/polylayout", headers: plain, payload: ask })).statusCode, 403);
    for (const bad of [{}, { images_b64: [PHOTO, PHOTO] }, { images_b64: Array(31).fill(PHOTO) }, { images_b64: [PHOTO, "", PHOTO] }]) {
      assert.equal((await app.inject({ method: "POST", url: "/v1/lab/polylayout", headers: thread, payload: bad })).statusCode, 400);
    }
    assert.equal(layout.state.created.length, 0, "bad input never reaches the Mac");
    const made = await app.inject({ method: "POST", url: "/v1/lab/polylayout", headers: thread, payload: ask });
    assert.equal(made.statusCode, 202, made.body);
    assert.equal(made.headers["x-mux-route"], "lab-polylayout");
    const job = JSON.parse(made.body);
    assert.match(job.id, /^layout_[0-9a-f]{24}$/);
    assert.equal(job.model, "lab-polylayout");
    assert.deepEqual(layout.state.created[0].images_b64, ask.images_b64, "the photos go on untouched");
    const poll = JSON.parse((await app.inject({ method: "GET", url: `/v1/lab/polylayout/${job.id}`, headers: thread })).body);
    assert.equal(poll.id, job.id);
    assert.deepEqual(poll.result, LAYOUT);
    const prev = await app.inject({ method: "GET", url: `/v1/lab/polylayout/${job.id}/preview?photo=2&evil=1`, headers: thread });
    assert.equal(prev.statusCode, 200);
    assert.equal(prev.headers["content-type"], "image/png");
    assert.ok(layout.state.asked.includes("/v1/lab/polylayout/up_1/preview?photo=2"), "only the file's own query goes on");
    assert.equal((await app.inject({ method: "GET", url: `/v1/lab/polylayout/${job.id}`, headers: other })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: `/v1/lab/portrait/${job.id}`, headers: thread })).statusCode, 404, "a layout id is no portrait");
    assert.deepEqual(JSON.parse((await app.inject({ method: "POST", url: `/v1/lab/polylayout/${job.id}/cancel`, headers: thread })).body), { id: job.id, status: "cancelled" });

    // PersonaLive: consent first, before any machine is asked
    const p = { portrait_b64: PORTRAIT, driving: { video_b64: CLIP.toString("base64") }, seconds: 4 };
    for (const subject of [undefined, "real", { consent_id: "" }, { consent: "x" }]) {
      const r = await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject } });
      assert.equal(r.statusCode, 403, r.body);
      assert.equal(JSON.parse(r.body).error.type, "consent_required");
    }
    assert.equal((await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject: "fictional", label: false } })).statusCode, 400, "the AI label can't be turned off");
    assert.equal((await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject: "fictional", driving: {} } })).statusCode, 400);
    assert.equal(portrait.state.created.length, 0);
    const bad = await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject: "fictional", fps: 99 } });
    assert.equal(bad.statusCode, 400);
    assert.equal(JSON.parse(bad.body).error.message, "fps must be a whole number from 12 to 30", "the Mac's own words come back");

    const pm = await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject: { consent_id: "consent-elin-0042" } } });
    assert.equal(pm.statusCode, 202, pm.body);
    const pj = JSON.parse(pm.body);
    assert.match(pj.id, /^portrait_[0-9a-f]{24}$/);
    const ps = JSON.parse((await app.inject({ method: "GET", url: `/v1/lab/portrait/${pj.id}`, headers: thread })).body);
    assert.equal(ps.label_burned, true);
    const vid = await app.inject({ method: "GET", url: `/v1/lab/portrait/${pj.id}/video`, headers: thread });
    assert.equal(vid.headers["content-type"], "video/mp4");
    assert.ok(vid.rawPayload.equals(CLIP));
    assert.equal((await app.inject({ method: "GET", url: `/v1/lab/portrait/${pj.id}/video`, headers: other })).statusCode, 404);

    // Busy on the Mac: 503 in words
    portrait.state.busy = true;
    const busy = await app.inject({ method: "POST", url: "/v1/lab/portrait", headers: thread, payload: { ...p, subject: "fictional" } });
    assert.equal(busy.statusCode, 503);
    assert.match(JSON.parse(busy.body).error.message, /already waiting/);

    // The consent log: every portrait job, with the portrait's hash, never the picture
    const log = consentLog();
    const sha = createHash("sha256").update(Buffer.from(PORTRAIT, "base64")).digest("hex");
    const ok = log.find((r) => r.job_id === pj.id)!;
    assert.equal(ok.subject, "consent");
    assert.equal(ok.consent_id, "consent-elin-0042");
    assert.equal(ok.portrait_sha256, sha);
    assert.equal(ok.outcome, "accepted");
    assert.ok(log.some((r) => r.outcome === "refused: all_models_failed"), "a refused job is logged too");
    assert.ok(!JSON.stringify(log).includes(PORTRAIT), "never the picture");
    const admin = await app.inject({ method: "GET", url: "/api/admin/lab/consent" });
    assert.ok(admin.statusCode === 404 || admin.statusCode === 401, "the log is an admin route, not on the gateway");
  } finally {
    layout.close();
    portrait.close();
  }
});
