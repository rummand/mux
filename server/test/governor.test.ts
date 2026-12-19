import { test } from "node:test";
import assert from "node:assert/strict";
import { Governor, evictionOrder, idleDue, plan, type Backend, type Policy } from "../src/runtime/governor.js";

// The memory governor's policy with stand-ins: backends that hold memory, a meter that frees what an unload frees, and
// a clock the test moves. No model, no server, no Mac.

const MIN = 60_000;
const T0 = 1_800_000_000_000;
const policy: Policy = { marginGb: 10, minHotMs: 2 * MIN, maxLoadsPerHour: 6 };
const none = () => 0;

function backend(id: string, over: Partial<Backend> = {}): Backend {
  return { id, name: id, kind: "service", models: [id], cls: "cold", state: "hot", heldGb: 10, lastUsed: T0 - 30 * MIN, loadedAt: T0 - 60 * MIN, idleMs: 10 * MIN, canUnload: true, ...over };
}

/** A Mac with `baseFree` GB free beside the backends, which give their memory back when unloaded. */
function world(list: Backend[], baseFree: number, opts: { refuse?: string[]; acting?: (b: Backend) => boolean } = {}) {
  let now = T0;
  const unloaded: string[] = [];
  const gov = new Governor({
    meter: async () => baseFree + list.filter((b) => unloaded.includes(b.id)).reduce((a, b) => a + b.heldGb, 0),
    backends: async () => list.map((b) => (unloaded.includes(b.id) ? { ...b, state: "cold", heldGb: 0, loadedAt: null } : b)),
    unload: async (b) => { if (opts.refuse?.includes(b.id)) return false; unloaded.push(b.id); return true; },
    policy: () => policy,
    acting: opts.acting,
    now: () => now,
    sleep: async () => undefined,
  });
  return { gov, unloaded, tick: (ms: number) => { now += ms; } };
}

test("LRU: what may go is ordered cold-class first, then least recently used", () => {
  const list = [
    backend("warm-old", { cls: "warm", lastUsed: T0 - 300 * MIN }),
    backend("cold-new", { lastUsed: T0 - 5 * MIN }),
    backend("cold-old", { lastUsed: T0 - 50 * MIN }),
    backend("cold-mid", { lastUsed: T0 - 20 * MIN }),
  ];
  assert.deepEqual(evictionOrder(list, T0, policy, none).map((b) => b.id), ["cold-old", "cold-mid", "cold-new", "warm-old"]);
});

test("never busy, pinned, loading, just loaded, without an unload, or holding nothing", () => {
  const list = [
    backend("busy", { state: "busy", lastUsed: T0 - 100 * MIN }),
    backend("pinned", { cls: "pinned", lastUsed: T0 - 100 * MIN }),
    backend("warming", { state: "warming", lastUsed: 0 }),
    backend("fresh", { loadedAt: T0 - 30_000, lastUsed: T0 - 100 * MIN }),
    backend("no-endpoint", { canUnload: false, lastUsed: T0 - 100 * MIN }),
    backend("cold", { state: "cold", heldGb: 0 }),
    backend("ok"),
  ];
  assert.deepEqual(evictionOrder(list, T0, policy, none).map((b) => b.id), ["ok"]);
});

test("a cold request makes room: LRU idle ones go, one at a time, until free covers its need plus the margin", async () => {
  const list = [
    backend("a", { heldGb: 8, lastUsed: T0 - 40 * MIN }),
    backend("b", { heldGb: 8, lastUsed: T0 - 30 * MIN }),
    backend("c", { heldGb: 8, lastUsed: T0 - 20 * MIN }),
    backend("busy", { heldGb: 50, state: "busy", lastUsed: T0 - 90 * MIN }),
  ];
  const w = world(list, 20);
  // needs 25 + 10 margin = 35; 20 free: a (+8) is not enough, b (+8) makes 36
  const r = await w.gov.makeRoom({ id: "new", name: "Qwen-Image 2.1", needGb: 25 });
  assert.deepEqual(r, { ok: true, evicted: ["a", "b"] });
  assert.deepEqual(w.unloaded, ["a", "b"]);
  assert.ok(w.gov.decisions.some((d) => d.action === "room" && d.why.includes("unloaded a, b")));
  // fits already: nothing goes
  const w2 = world(list, 40);
  assert.deepEqual(await w2.gov.makeRoom({ id: "new", name: "x", needGb: 25 }), { ok: true, evicted: [] });
  assert.deepEqual(w2.unloaded, []);
});

test("not enough even after unloading what may go: a refusal in words with a Retry-After, and nothing unloaded", async () => {
  const list = [
    backend("idle", { heldGb: 5 }),
    backend("planner", { cls: "pinned", heldGb: 19, name: "qwen3.6-35b-a3b" }),
    backend("render", { state: "busy", heldGb: 13, name: "the image server" }),
  ];
  const w = world(list, 10);
  const r = await w.gov.makeRoom({ id: "qwen", name: "Qwen-Image 2.1", needGb: 30 });
  assert.equal(r.ok, false);
  if (r.ok) return;
  assert.match(r.why, /not enough memory for Qwen-Image 2\.1: it needs about 30 GB plus 10 GB kept free, 10 GB is free/);
  assert.match(r.why, /would free only 5\.0 GB more/);
  assert.match(r.why, /qwen3\.6-35b-a3b 19 GB \(pinned\)/);
  assert.match(r.why, /the image server 13 GB \(busy\)/);
  assert.equal(r.retryAfterS, 60, "a busy one may be done in about a minute");
  assert.deepEqual(w.unloaded, [], "a plan that cannot fit unloads nothing");
  assert.equal(w.gov.decisions.at(-1)?.action, "refuse");
  // only pinned and outside memory: ask again in 5 minutes
  const r2 = await world([backend("p", { cls: "pinned" })], 0).gov.makeRoom({ id: "x", name: "x", needGb: 30 });
  assert.equal(!r2.ok && r2.retryAfterS, 300);
  assert.match(!r2.ok ? r2.why : "", /nothing idle can be unloaded/);
});

test("one that turns busy as it is asked keeps its model, and the next goes instead", async () => {
  const list = [backend("a", { lastUsed: T0 - 40 * MIN }), backend("b", { lastUsed: T0 - 30 * MIN })];
  const w = world(list, 20, { refuse: ["a"] });
  const r = await w.gov.makeRoom({ id: "new", name: "x", needGb: 15 });
  assert.deepEqual(r, { ok: true, evicted: ["b"] });
  assert.ok(w.gov.decisions.some((d) => d.id === "a" && d.action === "keep"));
});

test("idle: a cold-class model goes after its idle time, not before; warm and pinned never for idleness; busy never", async () => {
  const list = [
    backend("cold", { lastUsed: T0 - 9 * MIN }),
    backend("warm", { cls: "warm", idleMs: 0, lastUsed: T0 - 500 * MIN }),
    backend("pinned", { cls: "pinned", idleMs: 0, lastUsed: T0 - 500 * MIN }),
    backend("busy", { state: "busy", lastUsed: T0 - 500 * MIN }),
    backend("long", { idleMs: 60 * MIN, lastUsed: T0 - 30 * MIN }),
  ];
  const w = world(list, 50);
  assert.deepEqual(await w.gov.sweepIdle(), []);
  w.tick(2 * MIN);   // cold: idle 11 min of its 10
  assert.deepEqual(await w.gov.sweepIdle(), ["cold"]);
  w.tick(30 * MIN);  // long: idle 62 min of its 60
  assert.deepEqual(await w.gov.sweepIdle(), ["long"]);
  assert.deepEqual(w.unloaded, ["cold", "long"]);
  assert.deepEqual(idleDue(list, T0 + 1000 * MIN, policy, none).due.map((b) => b.id).sort(), ["cold", "long"]);
});

test("observing: says what it would unload, unloads nothing", async () => {
  const list = [backend("svc", { lastUsed: T0 - 30 * MIN })];
  const w = world(list, 50, { acting: () => false });
  assert.deepEqual(await w.gov.sweepIdle(), []);
  await w.gov.sweepIdle();
  assert.deepEqual(w.unloaded, []);
  assert.equal(w.gov.decisions.filter((d) => d.action === "would-unload").length, 1, "said once, not every sweep");
});

test("no thrash: nothing just loaded goes for room, and a model loaded too often in an hour is kept hot", async () => {
  // just loaded (1 min ago, minimum 2): refused with when to ask again
  const fresh = [backend("fresh", { loadedAt: T0 - MIN, lastUsed: T0 - MIN, heldGb: 20 })];
  const w = world(fresh, 10);
  const r = await w.gov.makeRoom({ id: "other", name: "other", needGb: 15 });
  assert.equal(r.ok, false);
  if (!r.ok) { assert.equal(r.retryAfterS, 60); assert.match(r.why, /loaded 1 min ago|loaded 60 s ago/); }
  w.tick(61_000);
  assert.deepEqual(await w.gov.makeRoom({ id: "other", name: "other", needGb: 15 }), { ok: true, evicted: ["fresh"] });

  // loaded 6 times in the last hour: kept, for room and for idleness, and it says why once
  const busyOne = [backend("popular", { lastUsed: T0 - 30 * MIN })];
  const w2 = world(busyOne, 10);
  for (let i = 0; i < 6; i++) w2.gov.noteLoad("popular");
  assert.equal(w2.gov.loadsLastHour("popular"), 6);
  const r2 = await w2.gov.makeRoom({ id: "other", name: "other", needGb: 15 });
  assert.equal(r2.ok, false);
  assert.match(!r2.ok ? r2.why : "", /loaded 6 times in the last hour/);
  assert.deepEqual(await w2.gov.sweepIdle(), []);
  await w2.gov.sweepIdle();
  assert.equal(w2.gov.decisions.filter((d) => d.action === "keep" && d.id === "popular").length, 1);
  // an hour on, the count has gone and it may go again
  w2.tick(61 * MIN);
  assert.equal(w2.gov.loadsLastHour("popular"), 0);
  assert.deepEqual(await w2.gov.sweepIdle(), ["popular"]);
});

test("plan: least recently used first, until the shortfall is covered", () => {
  const list = [backend("a", { heldGb: 30, lastUsed: T0 - 10 * MIN }), backend("b", { heldGb: 4, lastUsed: T0 - 50 * MIN }), backend("c", { heldGb: 4, lastUsed: T0 - 40 * MIN })];
  const p = plan({ id: "x", name: "x", needGb: 20 }, 15, list, T0, policy, none);   // short 15
  assert.deepEqual(p.ok && p.evict.map((b) => b.id), ["b", "c", "a"]);
  const q = plan({ id: "x", name: "x", needGb: 5 }, 10, list, T0, policy, none);    // short 5
  assert.deepEqual(q.ok && q.evict.map((b) => b.id), ["b", "c"]);
  // the target itself is never its own victim
  const own = plan({ id: "a", name: "a", needGb: 40 }, 10, list, T0, policy, none);
  assert.equal(own.ok, false);
});
