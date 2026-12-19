/**
 * mux's memory governor: one policy, in one place, for every model on this machine that holds memory — the
 * llama-servers mux starts itself (runtime/manager.ts) and the Python model servers launchd keeps up (the image,
 * video, camera, chroma, ideogram, backdrop and measure servers). docs/memory.md says how to run it; docs/decisions.md
 * says why it lives in the gateway.
 *
 * Each backend has a class:
 *   pinned  always hot: never unloaded for idleness or for room (a model's `pinned`)
 *   warm    kept loaded while memory allows: never unloaded for idleness, but may go to make room (`keep_alive_min` 0)
 *   cold    unloaded after its idle time (`keep_alive_min`, else the default for its kind)
 * and a state: cold (nothing loaded), warming (loading), hot (loaded, idle), busy (working: a request in flight, a
 * job queued or running, its lock held). Busy and pinned backends are never unloaded, and nothing that has been hot
 * for less than the minimum hot time goes to make room, nor one that has been loaded too often in the last hour
 * (that is thrash: it is wanted, keep it).
 *
 * This file is the policy only, with no I/O of its own: the meter, the list of backends and the unload are given to
 * it, so the tests run it with stand-ins (test/governor.test.ts).
 */

export type GovClass = "pinned" | "warm" | "cold";
export type GovState = "cold" | "warming" | "hot" | "busy";

export interface Backend {
  /** A model id (a llama-server), or `service:<port>` (a Python server, which may answer for several models). */
  id: string;
  /** What to call it in words: "qwen3.6-35b-a3b", "the image server (:8312) holding flux3-image-klein-q8". */
  name: string;
  kind: "llama" | "service";
  models: string[];
  cls: GovClass;
  state: GovState;
  /** What it holds now (0 when cold), in GB. */
  heldGb: number;
  /** When it last did work (ms since the epoch; 0: not since mux started). */
  lastUsed: number;
  /** When it became hot (ms), or null when it is not loaded. */
  loadedAt: number | null;
  /** Idle time before it is unloaded (ms); 0: never for idleness (pinned and warm). */
  idleMs: number;
  /** Whether mux has a way to unload it (a Python server without POST /admin/unload has none). */
  canUnload: boolean;
}

export interface Policy {
  /** Memory kept free beyond what a load needs (mux's memoryHeadroomGb). */
  marginGb: number;
  /** A backend hot for less than this is not unloaded to make room (no thrash). */
  minHotMs: number;
  /** A backend loaded this often in the last hour is kept hot: not unloaded for idleness or for room. 0: no limit. */
  maxLoadsPerHour: number;
}

export interface Decision {
  at: number;
  action: "unload" | "would-unload" | "refuse" | "room" | "keep" | "load";
  id: string;
  why: string;
  freeGb?: number;
}

export type Refusal = { ok: false; why: string; retryAfterS: number };

const HOUR = 3600_000;
const gb = (n: number) => `${n.toFixed(n < 10 ? 1 : 0)} GB`;
const mins = (ms: number) => (ms < 90_000 ? `${Math.max(1, Math.round(ms / 1000))} s` : `${Math.round(ms / 60_000)} min`);

/** Whether `b` may be unloaded now to make room; if not, why, and when it may be (ms), if that is known. */
export function evictable(b: Backend, now: number, p: Policy, loadsLastHour: number): { ok: true } | { ok: false; why: string; inMs?: number } {
  if (b.state === "cold") return { ok: false, why: "holds nothing" };
  if (b.cls === "pinned") return { ok: false, why: "pinned" };
  if (b.state === "busy") return { ok: false, why: "busy", inMs: 60_000 };
  if (b.state === "warming") return { ok: false, why: "loading", inMs: 60_000 };
  if (!b.canUnload) return { ok: false, why: "has no unload endpoint" };
  if (b.loadedAt != null && now - b.loadedAt < p.minHotMs) return { ok: false, why: `loaded ${mins(now - b.loadedAt)} ago (kept at least ${mins(p.minHotMs)})`, inMs: b.loadedAt + p.minHotMs - now };
  if (p.maxLoadsPerHour > 0 && loadsLastHour >= p.maxLoadsPerHour) return { ok: false, why: `loaded ${loadsLastHour} times in the last hour (kept hot rather than thrash)` };
  return { ok: true };
}

/** What may go to make room, in the order it goes: cold-class before warm, then least recently used first. */
export function evictionOrder(backends: Backend[], now: number, p: Policy, loads: (id: string) => number, except: Set<string> = new Set()): Backend[] {
  const rank = (b: Backend) => (b.cls === "cold" ? 0 : 1);
  return backends
    .filter((b) => !except.has(b.id) && b.heldGb > 0 && evictable(b, now, p, loads(b.id)).ok)
    .sort((a, b) => rank(a) - rank(b) || a.lastUsed - b.lastUsed);
}

/**
 * The plan to fit `needGb` beside `freeGb` (plus the margin): which backends to unload, in order, or a refusal in
 * words with a Retry-After. Pure: makeRoom carries it out one unload at a time and measures again after each.
 */
export function plan(target: { id: string; name: string; needGb: number }, freeGb: number, backends: Backend[], now: number, p: Policy,
  loads: (id: string) => number, except: Set<string> = new Set()): { ok: true; evict: Backend[] } | Refusal {
  const short = target.needGb + p.marginGb - freeGb;
  if (short <= 0) return { ok: true, evict: [] };
  const order = evictionOrder(backends, now, p, loads, new Set([...except, target.id]));
  const evict: Backend[] = [];
  let freed = 0;
  for (const b of order) {
    if (freed >= short) break;
    evict.push(b);
    freed += b.heldGb;
  }
  if (freed >= short) return { ok: true, evict };
  // Not enough even with everything that may go: say what holds the rest, and when to ask again.
  const held = backends.filter((b) => b.heldGb > 0 && b.id !== target.id && !order.includes(b));
  const blocked = held.map((b) => ({ b, e: evictable(b, now, p, loads(b.id)) })).filter((x) => !x.e.ok) as { b: Backend; e: { ok: false; why: string; inMs?: number } }[];
  const soon = blocked.map((x) => x.e.inMs).filter((x): x is number => typeof x === "number" && x > 0);
  const retryAfterS = Math.min(600, Math.max(15, Math.ceil((soon.length ? Math.min(...soon) : 300_000) / 1000)));
  const words = blocked.length ? `; kept: ${blocked.map((x) => `${x.b.name} ${gb(x.b.heldGb)} (${x.e.why})`).join(", ")}` : "";
  return {
    ok: false, retryAfterS,
    why: `not enough memory for ${target.name}: it needs about ${gb(target.needGb)} plus ${gb(p.marginGb)} kept free, ${gb(Math.max(0, freeGb))} is free`
      + `${order.length ? ` and unloading ${order.map((b) => b.name).join(", ")} would free only ${gb(freed)} more` : ", and nothing idle can be unloaded"}${words}.`
      + ` Try again in about ${mins(retryAfterS * 1000)}`,
  };
}

/** Backends past their idle time: hot (not busy), cold class, idle time set, past the minimum hot time, not thrashing. */
export function idleDue(backends: Backend[], now: number, p: Policy, loads: (id: string) => number): { due: Backend[]; kept: { b: Backend; why: string }[] } {
  const due: Backend[] = [], kept: { b: Backend; why: string }[] = [];
  for (const b of backends) {
    if (b.state !== "hot" || b.cls !== "cold" || !(b.idleMs > 0) || !b.canUnload) continue;
    if (now - b.lastUsed < b.idleMs) continue;
    if (b.loadedAt != null && now - b.loadedAt < p.minHotMs) continue;
    const n = loads(b.id);
    if (p.maxLoadsPerHour > 0 && n >= p.maxLoadsPerHour) { kept.push({ b, why: `idle ${mins(now - b.lastUsed)} but loaded ${n} times in the last hour: kept hot rather than thrash` }); continue; }
    due.push(b);
  }
  return { due, kept };
}

export interface GovernorDeps {
  /** Memory that a new load can really have now, in GB. */
  meter: () => Promise<number>;
  /** Every backend as it is now. */
  backends: () => Promise<Backend[]>;
  /** Unload one; resolves true when it went (a 409 from a server that turned busy: false). */
  unload: (b: Backend, why: string) => Promise<boolean>;
  policy: () => Policy;
  /** Whether to unload this backend (true) or only say it would (observing). */
  acting?: (b: Backend) => boolean;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
  /** Each decision, as it is made (the event log). */
  log?: (d: Decision) => void;
}

/** The governor: carries out plans one unload at a time, measuring again after each, and remembers what it did. */
export class Governor {
  readonly decisions: Decision[] = [];
  private loadTimes = new Map<string, number[]>();
  constructor(private d: GovernorDeps) {}

  private now() { return (this.d.now ?? Date.now)(); }
  private acting(b: Backend) { return this.d.acting ? this.d.acting(b) : true; }
  note(x: Omit<Decision, "at">) {
    const dec = { at: this.now(), ...x };
    this.decisions.push(dec);
    if (this.decisions.length > 200) this.decisions.splice(0, this.decisions.length - 200);
    this.d.log?.(dec);
  }

  /** A backend became hot: counted for the thrash limit. */
  noteLoad(id: string, why = "loaded") {
    const t = this.now();
    this.loadTimes.set(id, [...(this.loadTimes.get(id) ?? []).filter((x) => t - x < HOUR), t]);
    this.note({ action: "load", id, why });
  }
  loadsLastHour = (id: string) => (this.loadTimes.get(id) ?? []).filter((x) => this.now() - x < HOUR).length;

  /**
   * Make room for `target` (`needGb` more than it holds now): unload what the plan says, one at a time, measuring again
   * after each (macOS shows freed memory some seconds late, so it waits for most of it to show). Never more than 8
   * unloads for one request. Resolves with what went, or a refusal in words with a Retry-After.
   */
  async makeRoom(target: { id: string; name: string; needGb: number }, except: Set<string> = new Set()): Promise<{ ok: true; evicted: string[] } | Refusal> {
    const evicted: string[] = [];
    const tried = new Set(except);
    for (let round = 0; round < 8; round++) {
      const free = await this.d.meter();
      const p = this.d.policy();
      const r = plan(target, free, await this.d.backends(), this.now(), p, this.loadsLastHour, tried);
      if (!r.ok) { this.note({ action: "refuse", id: target.id, why: r.why, freeGb: free }); return r; }
      if (!r.evict.length) {
        if (evicted.length) this.note({ action: "room", id: target.id, why: `room made for ${target.name}: unloaded ${evicted.join(", ")}`, freeGb: free });
        return { ok: true, evicted };
      }
      const victim = r.evict[0];
      const why = `room for ${target.name} (~${gb(target.needGb)}; ${gb(free)} free, ${gb(p.marginGb)} kept)`;
      if (!this.acting(victim)) {
        this.note({ action: "would-unload", id: victim.id, why, freeGb: free });
        return { ok: true, evicted };
      }
      tried.add(victim.id);
      const went = await this.d.unload(victim, why);
      this.note({ action: went ? "unload" : "keep", id: victim.id, why: went ? why : `${why}: it refused (busy)`, freeGb: free });
      if (!went) continue;
      evicted.push(victim.id);
      if (victim.heldGb >= 2) {
        for (let i = 0; i < 15; i++) {
          if ((await this.d.meter()) >= free + victim.heldGb * 0.7) break;
          await (this.d.sleep ?? ((ms) => new Promise((res) => setTimeout(res, ms))))(1000);
        }
      }
    }
    const free = await this.d.meter();
    const why = `not enough memory for ${target.name} after unloading ${evicted.join(", ") || "nothing"} (${gb(free)} free)`;
    this.note({ action: "refuse", id: target.id, why, freeGb: free });
    return { ok: false, why, retryAfterS: 120 };
  }

  /** Unload every backend past its idle time (or, observing, say so). Returns the ids unloaded. */
  async sweepIdle(): Promise<string[]> {
    const { due, kept } = idleDue(await this.d.backends(), this.now(), this.d.policy(), this.loadsLastHour);
    for (const k of kept) if (!this.decisions.some((d) => d.id === k.b.id && d.action === "keep" && this.now() - d.at < 10 * 60_000)) this.note({ action: "keep", id: k.b.id, why: k.why });
    const out: string[] = [];
    for (const b of due) {
      const why = `idle ${mins(this.now() - b.lastUsed)} (its idle time is ${mins(b.idleMs)})`;
      if (!this.acting(b)) {
        if (!this.decisions.some((d) => d.id === b.id && d.action === "would-unload" && this.now() - d.at < 10 * 60_000)) this.note({ action: "would-unload", id: b.id, why });
        continue;
      }
      const went = await this.d.unload(b, why);
      this.note({ action: went ? "unload" : "keep", id: b.id, why: went ? why : `${why}, but it turned busy` });
      if (went) out.push(b.id);
    }
    return out;
  }
}
