import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Fastify from "fastify";

// Cold storage (storage.ts, docs/cold-storage.md) and what a tenant sees while it waits (api/status.ts, activity.ts):
// a model's folder goes out to "the drive" (a temporary folder: MUX_COLD_SAME_DISK_OK lets it sit on the same disk)
// and comes back to the same path, unchanged, when the model is asked for.
const dir = mkdtempSync(join(tmpdir(), "mux-cold-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
process.env.MUX_COLD_SAME_DISK_OK = "1";
const COLD = join(dir, "drive", "mux-cold");
mkdirSync(join(dir, "drive"));   // the "drive": its volume must be there, as /Volumes/PortableSSD is

const { config } = await import("../src/config.js");
const { db, saveSettings } = await import("../src/db.js");
const { upsertModel, upsertRoute, getModel } = await import("../src/models.js");
const { upsertTenant, createKey } = await import("../src/tenants.js");
const storage = await import("../src/storage.js");
const { acquire, release, ModelUnavailable } = await import("../src/runtime/manager.js");
const { asTenant, enterModel, leaveModel, resetActivityForTests } = await import("../src/activity.js");
const { registerGateway } = await import("../src/api/gateway.js");

saveSettings({ coldStorageDir: COLD, coldWaitInlineS: 600, diskReserveGb: 0, coldDriveReserveGb: 0 });

/** A model folder with a few files, a subfolder and a symlink, its files dated in the past. */
function makeFolder(name: string, mb = 2) {
  const p = join(config.modelsDir, name);
  mkdirSync(join(p, "sub"), { recursive: true });
  writeFileSync(join(p, "model.gguf"), Buffer.alloc(mb * 1024 * 1024, 7));
  writeFileSync(join(p, "sub", "config.json"), JSON.stringify({ name }));
  symlinkSync("model.gguf", join(p, "link.gguf"));
  const old = new Date("2026-11-01T00:00:00Z");
  utimesSync(join(p, "model.gguf"), old, old);
  return p;
}
const until = async (fn: () => boolean, ms = 10_000) => { const t = Date.now(); while (!fn()) { if (Date.now() - t > ms) throw new Error("timed out"); await new Promise((r) => setTimeout(r, 20)); } };

test("a llama.cpp model's folder is known from its path, goes out to the drive and comes back the same", async () => {
  const p = makeFolder("org--Cold-Test-GGUF");
  upsertModel({ id: "cold-test", backend: "llamacpp", kind: "chat", path: join(p, "model.gguf") });
  const m = getModel("cold-test")!;
  assert.deepEqual(storage.foldersOf(m).map((f) => f.path), [p]);
  assert.equal(storage.topFolder(join(config.modelsDir, "hf", "x")), null, "a shared cache is never a model's folder");

  const before = await storage.manifest(p);
  await Promise.all(storage.moveModel("cold-test", "out").map((x) => x.promise));
  assert.ok(!existsSync(p), "gone from the internal disk");
  assert.ok(existsSync(join(COLD, "org--Cold-Test-GGUF", "model.gguf")), "on the drive");
  assert.equal(storage.storageState(m).state, "external");

  await storage.ensureInternal(m);   // short: waited for (coldWaitInlineS 600)
  assert.ok(existsSync(join(p, "model.gguf")));
  assert.ok(storage.sameManifest(before, await storage.manifest(p)), "the same files, sizes, times and symlink");
  assert.equal(statSync(join(p, "model.gguf")).mtime.toISOString(), "2026-11-01T00:00:00.000Z");
  assert.equal(JSON.parse(readFileSync(join(p, "sub", "config.json"), "utf8")).name, "org--Cold-Test-GGUF");
  assert.equal(storage.storageState(m).state, "internal");

  // The drive kept its copy: going out again is only a delete
  await Promise.all(storage.moveModel("cold-test", "out").map((x) => x.promise));
  assert.ok(!existsSync(p));
  await storage.ensureInternal(m);
});

test("a long move answers at once: 503 model_moving_in with Retry-After, error.wait and a status URL; then ready", async () => {
  const p = makeFolder("org--Slow-GGUF", 8);
  upsertModel({ id: "cold-slow", backend: "llamacpp", kind: "chat", path: join(p, "model.gguf") });
  upsertRoute({ name: "cold-chat", kind: "chat", strategy: "priority", candidates: ["cold-slow"] });
  upsertTenant({ id: "cold-a", name: "cold a" });
  const key = { authorization: `Bearer ${createKey("cold-a", "t").key}` };
  await Promise.all(storage.moveModel("cold-slow", "out").map((x) => x.promise));
  saveSettings({ coldWaitInlineS: 0 });
  const app = Fastify();
  registerGateway(app);
  try {
    const r = await app.inject({ method: "POST", url: "/v1/chat/completions", headers: key, payload: { model: "cold-chat", messages: [{ role: "user", content: "hi" }] } });
    assert.equal(r.statusCode, 503, r.body);
    const e = r.json().error;
    assert.equal(e.wait.reason, "moving_in");
    assert.equal(e.wait.status_url, "/v1/models/cold-chat/status", "named as the caller asked: the route");
    assert.ok(Number(r.headers["retry-after"]) >= 1);

    const st = await app.inject({ method: "GET", url: e.wait.status_url, headers: key });
    assert.equal(st.statusCode, 200, st.body);
    const s = st.json();
    assert.equal(s.object, "route.status");
    assert.ok(["moving_in", "internal"].includes(s.models[0].storage.state), JSON.stringify(s));
    await until(() => existsSync(join(p, "model.gguf")));
    const after = (await app.inject({ method: "GET", url: "/v1/models/cold-slow/status", headers: key })).json();
    assert.equal(after.storage.state, "internal");
    assert.equal(after.ready, true);
    assert.equal(after.wait, null);
    assert.equal((await app.inject({ method: "GET", url: "/v1/models/nope/status", headers: key })).statusCode, 404);
    assert.equal((await app.inject({ method: "GET", url: "/v1/models/cold-slow/status" })).statusCode, 401);
  } finally { saveSettings({ coldWaitInlineS: 600 }); await app.close(); }
});

test("the drive not connected: 503 storage_offline, and the status says unavailable", async () => {
  const p = makeFolder("org--Offline-GGUF");
  upsertModel({ id: "cold-offline", backend: "llamacpp", kind: "chat", path: join(p, "model.gguf") });
  await Promise.all(storage.moveModel("cold-offline", "out").map((x) => x.promise));
  saveSettings({ coldStorageDir: "/Volumes/mux-no-such-drive/mux-cold" });
  try {
    assert.equal(storage.driveOnline(), false);
    const m = getModel("cold-offline")!;
    await assert.rejects(acquire(m), (e: InstanceType<typeof ModelUnavailable>) => e.type === "storage_offline" && e.status === 503);
    assert.equal(storage.storageState(m).state, "unavailable");
    assert.ok(!existsSync("/Volumes/mux-no-such-drive"), "an unmounted drive's folder is never made on the internal disk");
  } finally { saveSettings({ coldStorageDir: COLD }); }
  await storage.ensureInternal(getModel("cold-offline")!);
});

test("what goes out: idle past coldAfterH, never kept-internal, pinned or just added ones", () => {
  const old = Date.now() - 30 * 86400_000;
  const a = makeFolder("org--Idle-GGUF"), b = makeFolder("org--Kept-GGUF"), c = makeFolder("org--New-GGUF"), d = makeFolder("org--Pinned-GGUF");
  upsertModel({ id: "cold-idle", backend: "llamacpp", kind: "chat", path: join(a, "model.gguf"), created_at: old });
  upsertModel({ id: "cold-kept", backend: "llamacpp", kind: "chat", path: join(b, "model.gguf"), created_at: old });
  upsertModel({ id: "cold-new", backend: "llamacpp", kind: "chat", path: join(c, "model.gguf") });
  upsertModel({ id: "cold-pinned", backend: "llamacpp", kind: "chat", path: join(d, "model.gguf"), created_at: old, pinned: true });
  db.prepare("INSERT INTO requests(id, ts, tenant_id, endpoint, model_id, status) VALUES(?, ?, 'x', 'openai.chat', 'cold-idle', 200)").run(`r_${Math.random()}`, Date.now() - 9 * 86400_000);
  saveSettings({ coldKeepInternal: ["cold-kept"] });
  for (const id of ["cold-idle", "cold-kept", "cold-new", "cold-pinned"]) storage.foldersOf(getModel(id)!);
  const out = storage.plan().out.map((x) => x.path);
  assert.ok(out.includes(a), JSON.stringify(out));
  assert.ok(!out.includes(b) && !out.includes(c) && !out.includes(d), JSON.stringify(out));
  // an hour unused is enough (owner, 2026-12-25); half an hour is not
  const e = makeFolder("org--Hour-GGUF"), g = makeFolder("org--HalfHour-GGUF");
  upsertModel({ id: "cold-hour", backend: "llamacpp", kind: "chat", path: join(e, "model.gguf"), created_at: Date.now() - 2 * 3600_000 });
  upsertModel({ id: "cold-half", backend: "llamacpp", kind: "chat", path: join(g, "model.gguf"), created_at: Date.now() - 30 * 60_000 });
  for (const id of ["cold-hour", "cold-half"]) storage.foldersOf(getModel(id)!);
  const out2 = storage.plan().out.map((x) => x.path);
  assert.ok(out2.includes(e) && !out2.includes(g), JSON.stringify(out2));
  saveSettings({ coldKeepInternal: [] });
});

test("a launchd server's folders are named by the admin; a folder two models share goes out only when neither is wanted", async () => {
  const shared = makeFolder("shared-encoder"), own = makeFolder("video-own");
  upsertModel({ id: "cold-video-a", backend: "external", kind: "video", base_url: "http://127.0.0.1:9/v1" });
  upsertModel({ id: "cold-video-b", backend: "external", kind: "video", base_url: "http://127.0.0.1:9/v1" });
  storage.setFolders("cold-video-a", [own, shared]);
  storage.setFolders("cold-video-b", [shared]);
  assert.throws(() => storage.setFolders("cold-video-b", [join(config.modelsDir, "hf")]), /shared cache/);
  assert.deepEqual(storage.foldersOf(getModel("cold-video-a")!).map((f) => f.path).sort(), [own, shared].sort());
  asTenant("someone");
  enterModel("cold-video-b");
  const mv = storage.moveModel("cold-video-a", "out");
  await Promise.allSettled(mv.map((x) => x.promise));
  assert.ok(existsSync(shared), "cold-video-b is in use: the shared folder stays");
  assert.ok(!existsSync(own), "the folder only cold-video-a needs went");
  leaveModel("cold-video-b");
  await storage.ensureInternal(getModel("cold-video-a")!);
  assert.ok(existsSync(own));
});

test("another tenant on a model: the status says so (how many, never who), and when it is free again", async () => {
  resetActivityForTests();
  // A model server running one job at a time, busy now
  let busy = true;
  const srv = createServer((req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/v1/models")) return res.end(JSON.stringify({ data: [{ id: "cold-img", loaded: true, busy, queued: busy ? 2 : 0 }] }));
    res.statusCode = 404; res.end("{}");
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  const url = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
  upsertModel({ id: "cold-img", backend: "external", kind: "image", base_url: url });
  upsertTenant({ id: "cold-b", name: "cold b" }); upsertTenant({ id: "cold-c", name: "cold c" });
  const b = { authorization: `Bearer ${createKey("cold-b", "t").key}` };
  const app = Fastify();
  registerGateway(app);
  try {
    asTenant("cold-c");
    const up = await acquire(getModel("cold-img")!);   // cold-c's job is in flight
    assert.ok(up.baseUrl);
    const s = (await app.inject({ method: "GET", url: "/v1/models/cold-img/status", headers: b })).json();
    assert.deepEqual(s.usage, { yours: 0, others: 1 });
    assert.equal(s.ready, false);
    assert.equal(s.wait.reason, "other_tenant");
    assert.equal(s.runtime.queued, 2);
    assert.ok(!JSON.stringify(s).includes("cold-c"), "never who");
    const all = (await app.inject({ method: "GET", url: "/v1/status?kind=image", headers: b })).json();
    assert.ok(all.models.some((x: { id: string }) => x.id === "cold-img"));
    asTenant("cold-b");
    release("cold-img");   // a release by a tenant that holds nothing (a double release) takes nothing off cold-c
    assert.deepEqual((await app.inject({ method: "GET", url: "/v1/models/cold-img/status", headers: b })).json().usage, { yours: 0, others: 1 });
    asTenant("cold-c");
    release("cold-img");
    busy = false;
    const free = (await app.inject({ method: "GET", url: "/v1/models/cold-img/status", headers: b })).json();
    assert.deepEqual(free.usage, { yours: 0, others: 0 });
    assert.equal(free.ready, true);
  } finally { await app.close(); srv.close(); }
});

test("making room for an install: idle folders go out least recently used first, never kept, recent or just added ones", async () => {
  const day = 86400_000, old = Date.now() - 60 * day;
  const a = makeFolder("org--Room-A-GGUF"), b = makeFolder("org--Room-B-GGUF"), k = makeFolder("org--Room-Keep-GGUF"), r = makeFolder("org--Room-Recent-GGUF");
  for (const [id, p] of [["room-a", a], ["room-b", b], ["room-keep", k], ["room-recent", r]] as const) upsertModel({ id, backend: "llamacpp", kind: "chat", path: join(p, "model.gguf"), created_at: old });
  const used = (id: string, ago: number) => db.prepare("INSERT INTO requests(id, ts, tenant_id, endpoint, model_id, status) VALUES(?, ?, 'x', 'openai.chat', ?, 200)").run(`r_${Math.random()}`, Date.now() - ago, id);
  used("room-a", 3 * day); used("room-b", 1 * day); used("room-keep", 5 * day); used("room-recent", 10 * 60_000);
  saveSettings({ coldKeepInternal: ["room-keep"] });
  try {
    // More than the disk has: every idle folder would go, in order of last use, and it says it is not enough
    const all = await storage.makeRoomFor(Math.ceil(storage.freeGb()) + 100, { dryRun: true });
    const names = all.queued.map((q) => q.folder);
    assert.equal(all.enough, false);
    assert.ok(all.short_gb! > 0);
    assert.ok(names.indexOf("org--Room-A-GGUF") >= 0 && names.indexOf("org--Room-A-GGUF") < names.indexOf("org--Room-B-GGUF"), JSON.stringify(names));
    assert.ok(!names.includes("org--Room-Keep-GGUF") && !names.includes("org--Room-Recent-GGUF"), JSON.stringify(names));
    assert.equal(storage.moving().length, 0, "a dry run moves nothing");
    // Only a day's idle allowed: A (3 days) but not B (1 day)
    const strict = await storage.makeRoomFor(Math.ceil(storage.freeGb()) + 100, { dryRun: true, minIdleH: 30 });
    assert.ok(strict.queued.some((q) => q.folder === "org--Room-A-GGUF") && !strict.queued.some((q) => q.folder === "org--Room-B-GGUF"));
    // A little more than is free: the least recently used idle folder goes out, for real
    const first = all.queued[0].folder;
    const real = await storage.makeRoomFor(storage.freeGb() + 0.001);
    assert.equal(real.enough, true);
    assert.equal(real.queued[0].folder, first);
    await until(() => storage.moving().length === 0);
    assert.equal(storage.folders().find((f) => f.path.endsWith(first))!.state, "external");
  } finally { saveSettings({ coldKeepInternal: [] }); }
});

test("a copy matches with times up to 2 s apart (exFAT rounds), never with another size, and says what differs", () => {
  const a = new Map([["m.safetensors", { size: 10, mtime: 1000 }], ["l", { size: 0, mtime: 0, link: "x" }]]);
  const b = (f: Record<string, unknown>) => new Map([["m.safetensors", { size: 10, mtime: 1000, ...f }], ["l", { size: 0, mtime: 0, link: "x" }]]);
  assert.equal(storage.manifestDiff(a, b({ mtime: 1001 })), null, "a second off is the drive's rounding");
  assert.equal(storage.manifestDiff(a, b({ mtime: 998 })), null);
  assert.match(storage.manifestDiff(a, b({ mtime: 1003 })) ?? "", /time differs by 3 s/);
  assert.match(storage.manifestDiff(a, b({ size: 9 })) ?? "", /9 bytes, not 10/);
  assert.match(storage.manifestDiff(a, new Map([["m.safetensors", { size: 10, mtime: 1000 }]])) ?? "", /^l is missing/);
  const extra = b({}); extra.set("new", { size: 1, mtime: 1 });
  assert.match(storage.manifestDiff(a, extra) ?? "", /^new is extra/);
  assert.ok(!storage.sameManifest(a, b({ size: 11 })));
});

test("a folder does not go out when the drive would keep less than its reserve, and says why", async () => {
  const p = join(config.modelsDir, "org--Full-Drive-GGUF"); mkdirSync(p, { recursive: true });
  writeFileSync(join(p, "model.gguf"), "x".repeat(1024));
  upsertModel({ id: "full-drive", backend: "llamacpp", kind: "chat", path: join(p, "model.gguf") });
  saveSettings({ coldDriveReserveGb: 1e9 });
  try {
    await assert.rejects(Promise.all(storage.moveModel("full-drive", "out").map((x) => x.promise)), /the drive has \d+ GB free/);
    assert.ok(existsSync(join(p, "model.gguf")), "still on the internal disk");
    assert.ok(!existsSync(join(COLD, "org--Full-Drive-GGUF")), "nothing written to the drive");
  } finally { saveSettings({ coldDriveReserveGb: 0 }); }
});

test("a move in that stops moving forward is given up in words after STALL_MS, never left at 0 %; the next request starts afresh", async () => {
  const p = makeFolder("org--Stuck-GGUF", 4);
  upsertModel({ id: "cold-stuck", backend: "llamacpp", kind: "chat", path: join(p, "model.gguf") });
  const m = getModel("cold-stuck")!;
  await Promise.all(storage.moveModel("cold-stuck", "out").map((x) => x.promise));
  saveSettings({ coldWaitInlineS: 0 });
  try {
    await assert.rejects(storage.ensureInternal(m), (e: InstanceType<typeof storage.StorageWait>) => e.type === "model_moving_in");
    // The drive stops answering: no byte for longer than the stall limit (the clock is moved, not waited for)
    storage.stallCheck(Date.now() + storage.STALL_MS + 60_000);
    const st = storage.storageState(m);
    assert.equal(st.state, "stuck", JSON.stringify(st));
    assert.match(String((st as { error?: string }).error), /org--Stuck-GGUF stopped coming in from the external drive: no progress for \d+ min/);
    await assert.rejects(storage.ensureInternal(m), (e: InstanceType<typeof storage.StorageWait>) => e.type === "storage_error" && /stopped coming in/.test(e.message));
    await until(() => storage.moving().length === 0);
    assert.ok(!existsSync(join(p, "model.gguf")), "the half copy never became the folder");
    assert.match(storage.folders().find((f) => f.path === p)!.error ?? "", /stopped coming in/, "the reason stays on the folder");
    saveSettings({ coldWaitInlineS: 600 });
    await storage.ensureInternal(m);   // the drive answers again: a new request brings it in
    assert.ok(existsSync(join(p, "model.gguf")));
    assert.equal(storage.folders().find((f) => f.path === p)!.error, null);
  } finally { saveSettings({ coldWaitInlineS: 600 }); }
});
