/**
 * Video yield (owner, 2026-12-26: when a big video job arrives, mux switches the chat model off and back on after the
 * job, so the video servers get the memory they need). docs/memory.md says how to run it.
 *
 * A video job on this Mac that needs at least `videoYieldMinGb` and would not fit beside the models in
 * `videoYieldModels` (as they are now, or after a chat request loaded one back) takes a *hold*: each of those models is
 * switched off (`enabled: false`, so its routes use their next candidate and nothing loads it back), its requests in
 * flight are waited for (`videoYieldDrainS`; none new start; past it the model is switched on again and kept), and it is
 * unloaded, pinned or not. Then the freed memory is waited for (`videoYieldWaitS`) before the job goes on: macOS shows
 * a big process's memory as free some seconds late, and the video servers check vm_stat themselves before a clip.
 *
 * The hold ends when its job ends (succeeded, failed, cancelled, gone: its status is asked every tick), when the job was
 * never accepted, or after `videoYieldMaxMin`. When no hold is left, every yielded model is switched on again and
 * loaded if it was loaded before (the idle video server is asked to let go first, so it fits).
 *
 * What it yielded is written to the database before a model is switched off, so a crash never leaves one off: mux's
 * start switches every one in the table back on. A model the owner switched off himself is never touched, and when the
 * owner (or a deploy script's --free-memory) sets `enabled` on a yielded model while a hold is on, mux lets go of it:
 * the owner's word stands, and it is not switched on again by the yield.
 *
 * This file is the bookkeeping and the order of steps; the runtime (manager.ts) gives it the I/O, so tests can stand in.
 */
import { randomBytes } from "node:crypto";
import { db, event, settings } from "../db.js";
import { getModel, upsertModel, type Model } from "../models.js";

db.exec(`CREATE TABLE IF NOT EXISTS video_yield (
  model_id TEXT PRIMARY KEY, at INTEGER NOT NULL, for_model TEXT NOT NULL, was_loaded INTEGER NOT NULL DEFAULT 0, held_gb REAL NOT NULL DEFAULT 0)`);

interface Row { model_id: string; at: number; for_model: string; was_loaded: number; held_gb: number }

/** The video model a chat model is switched off for, when the video yield has it off (else null). */
export function yieldedFor(id: string): string | null {
  const r = db.prepare("SELECT for_model FROM video_yield WHERE model_id = ?").get(id) as { for_model: string } | undefined;
  return r?.for_model ?? null;
}

export interface YieldJob { url: string; headers: Record<string, string> }
interface Hold { token: string; model: string; since: number; needGb: number; job: YieldJob | null; checkedAt: number }

export interface YieldDeps {
  /** Whether mux runs this model itself (a llama-server, MLX): only those are yielded. */
  isLocal: (m: Model) => boolean;
  /** A request in flight, a load under way: never unloaded then. */
  busy: (id: string) => boolean;
  loaded: (id: string) => boolean;
  /** What it holds when loaded (GB), or would hold when loaded. */
  sizeGb: (id: string) => number;
  unload: (id: string, why: string) => Promise<boolean>;
  load: (id: string) => Promise<void>;
  meter: () => Promise<number>;
  /** A job's status from the video server: "running" (queued, running) or "ended"; null when it could not be asked. */
  jobState: (job: YieldJob) => Promise<"running" | "ended" | null>;
  /** Before the yielded models load again: let the idle video servers of these models go. */
  freeVideo: (models: string[]) => Promise<void>;
  note: (action: "unload" | "keep" | "load" | "room", id: string, why: string) => void;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
}

const gb = (n: number) => `${n.toFixed(n < 10 ? 1 : 0)} GB`;

export class VideoYield {
  private holds = new Map<string, Hold>();
  /** Holds taken while acquiring a video model, waiting for its job to be accepted (by model id). */
  private unclaimed = new Map<string, string[]>();
  private restoring: Promise<void> | null = null;
  readonly log: { at: number; what: string }[] = [];
  constructor(private d: YieldDeps) {}

  private now() { return (this.d.now ?? Date.now)(); }
  private sleep(ms: number) { return (this.d.sleep ?? ((t) => new Promise((r) => setTimeout(r, t))))(ms); }
  private say(what: string, level: "info" | "warn" = "info") {
    this.log.push({ at: this.now(), what });
    if (this.log.length > 50) this.log.splice(0, this.log.length - 50);
    event(level, "memory", `video yield: ${what}`);
  }
  rows = (): Row[] => db.prepare("SELECT * FROM video_yield ORDER BY at").all() as Row[];
  private row = (id: string) => db.prepare("SELECT * FROM video_yield WHERE model_id = ?").get(id) as Row | undefined;
  private setEnabled(id: string, on: boolean) {
    const m = getModel(id);
    if (m && m.enabled !== on) upsertModel({ ...m, enabled: on });
  }

  /**
   * A video job for `target` needing `needGb`, with `freeGb` free and `marginGb` kept: yield what must go, and wait for
   * the memory. Returns the hold's token, or null when nothing was needed (or nothing could go).
   */
  async yieldFor(target: Model, needGb: number, freeGb: number, marginGb: number): Promise<string | null> {
    const s = settings();
    const ids = (s.videoYieldModels ?? []).filter((id) => id !== target.id);
    if (!ids.length || !(needGb >= s.videoYieldMinGb)) return null;
    const ours = new Set(this.rows().map((r) => r.model_id));
    const candidates = ids.map((id) => getModel(id)).filter((m): m is Model => !!m && this.d.isLocal(m) && (m.enabled || ours.has(m.id)));
    for (const id of ids) {
      const m = getModel(id);
      if (m && !m.enabled && !ours.has(id)) this.say(`${id} left alone for ${target.id}: switched off by the owner`);
    }
    if (!candidates.length) return null;
    // Would the job fit if the chat models were loaded (now, or by a request while the job runs)? Already yielded ones
    // hold nothing and stay off.
    const couldReturn = candidates.filter((m) => !ours.has(m.id) && !this.d.loaded(m.id)).reduce((a, m) => a + this.d.sizeGb(m.id), 0);
    if (freeGb >= needGb + marginGb + couldReturn && !candidates.some((m) => ours.has(m.id))) return null;
    if (freeGb >= needGb + marginGb + couldReturn) {
      // Already yielded for another job, and this one fits beside the rest: share the hold
      return this.take(target.id, needGb);
    }
    const token = this.take(target.id, needGb);
    let freed = 0;
    const yielded: string[] = [];
    for (const m of candidates) {
      if (ours.has(m.id)) continue;   // another hold has it off already
      const wasLoaded = this.d.loaded(m.id) || this.d.busy(m.id);
      // Written before it is switched off: a crash between the two still finds it at the next start
      db.prepare("INSERT OR REPLACE INTO video_yield(model_id, at, for_model, was_loaded, held_gb) VALUES(?, ?, ?, ?, ?)")
        .run(m.id, this.now(), target.id, wasLoaded ? 1 : 0, wasLoaded ? this.d.sizeGb(m.id) : 0);
      this.setEnabled(m.id, false);
      // Its requests in flight finish (none new start: it is off); a model still busy after the wait is kept
      const until = this.now() + s.videoYieldDrainS * 1000;
      while (this.d.busy(m.id) && this.now() < until) await this.sleep(500);
      if (this.d.busy(m.id) && settings().videoYieldForce) {
        // The owner's word (2026-12-27): the chat model gives way to the video; what still runs on it is cut
        this.d.note("unload", m.id, `requests still in flight after ${s.videoYieldDrainS} s: unloaded anyway for ${target.id} (videoYieldForce)`);
        this.say(`${m.id} still busy after ${s.videoYieldDrainS} s: unloaded anyway for ${target.id}; its requests in flight end with an error`, "warn");
      } else if (this.d.busy(m.id)) {
        db.prepare("DELETE FROM video_yield WHERE model_id = ?").run(m.id);
        this.setEnabled(m.id, true);
        this.d.note("keep", m.id, `not yielded to ${target.id}: requests still in flight after ${s.videoYieldDrainS} s`);
        this.say(`${m.id} kept for ${target.id}: requests still in flight after ${s.videoYieldDrainS} s`, "warn");
        continue;
      }
      if (this.d.loaded(m.id)) {
        const held = this.d.sizeGb(m.id);
        const went = await this.d.unload(m.id, `switched off and unloaded for ${target.id} (video yield, ~${gb(needGb)})`);
        if (went) freed += held;
      }
      yielded.push(m.id);
      this.d.note("unload", m.id, `switched off${wasLoaded ? " and unloaded" : ""} for ${target.id} (~${gb(needGb)}, ${gb(freeGb)} free): back on when its job ends`);
    }
    if (!yielded.length && !this.rows().length) { this.drop(token, "nothing could be yielded"); return null; }
    this.say(`switched off ${yielded.join(", ") || "nothing new"} for ${target.id} (needs ~${gb(needGb)}, ${gb(freeGb)} free, ${gb(freed)} unloaded)`);
    // macOS shows the freed memory some seconds late: wait for most of it (or for enough) before the job goes on
    if (freed > 0) {
      const until = this.now() + s.videoYieldWaitS * 1000;
      for (;;) {
        const free = await this.d.meter();
        if (free >= freeGb + freed * 0.7 || free >= needGb + marginGb) break;
        if (this.now() >= until) { this.say(`${gb(free)} free after unloading ${gb(freed)} for ${target.id} (waited ${s.videoYieldWaitS} s)`, "warn"); break; }
        await this.sleep(1000);
      }
    }
    return token;
  }

  private take(model: string, needGb: number): string {
    const token = randomBytes(6).toString("hex");
    this.holds.set(token, { token, model, since: this.now(), needGb, job: null, checkedAt: 0 });
    this.unclaimed.set(model, [...(this.unclaimed.get(model) ?? []), token]);
    return token;
  }

  /** The job path takes the hold its acquire made for this model (undefined: none). */
  claim(model: string): string | undefined {
    const list = this.unclaimed.get(model);
    const t = list?.shift();
    if (list && !list.length) this.unclaimed.delete(model);
    return t;
  }

  /** The job was accepted: the hold lasts until it ends. */
  attach(token: string, job: YieldJob) {
    const h = this.holds.get(token);
    if (h) h.job = job;
  }

  /** A hold ends (the job ended, failed, or was never accepted); the last one switches the models back on. */
  drop(token: string, why: string) {
    const h = this.holds.get(token);
    if (!h) return;
    this.holds.delete(token);
    const list = this.unclaimed.get(h.model);
    if (list) { const i = list.indexOf(token); if (i >= 0) list.splice(i, 1); if (!list.length) this.unclaimed.delete(h.model); }
    this.say(`hold for ${h.model} ended: ${why}`);
    if (!this.holds.size) void this.restore([h.model], why);
  }

  /** The owner (or a deploy script) set `enabled` on a model: if it was yielded, it is his now, not restored by mux. */
  ownerSet(id: string) {
    if (!this.row(id)) return;
    db.prepare("DELETE FROM video_yield WHERE model_id = ?").run(id);
    this.say(`${id}: the owner set it by hand during a hold; the yield lets go of it`);
  }

  /** Switch every yielded model back on, and load again the ones that were loaded. */
  restore(videoModels: string[] = [], why = "restore"): Promise<void> {
    if (this.restoring) return this.restoring;
    const run = (async () => {
      {
        const rows = this.rows();
        if (!rows.length) return;
        for (const r of rows) {
          db.prepare("DELETE FROM video_yield WHERE model_id = ?").run(r.model_id);
          this.setEnabled(r.model_id, true);
          this.d.note("load", r.model_id, `switched on again (${why})`);
        }
        this.say(`switched on again: ${rows.map((r) => r.model_id).join(", ")} (${why})`);
        const reload = rows.filter((r) => r.was_loaded || getModel(r.model_id)?.pinned).map((r) => r.model_id);
        if (!reload.length) return;
        await this.d.freeVideo([...new Set([...videoModels, ...rows.map((r) => r.for_model)])]).catch(() => undefined);
        for (const id of reload) {
          if (this.holds.size) break;   // a new big job came meanwhile
          try { await this.d.load(id); this.say(`${id} loaded again`); }
          catch (e) { this.say(`${id} is on but did not load again: ${(e as Error).message.split("\n")[0]} (its next request loads it)`, "warn"); }
        }
      }
    })();
    // Cleared once it settles (an async body with no await runs to its end before this line)
    const p: Promise<void> = run.finally(() => { if (this.restoring === p) this.restoring = null; });
    this.restoring = p;
    return p;
  }

  /** mux's start: nothing yielded survives a crash or a restart. Synchronous: before pinned models are warmed. */
  restoreAtStart() {
    const rows = this.rows();
    for (const r of rows) {
      db.prepare("DELETE FROM video_yield WHERE model_id = ?").run(r.model_id);
      this.setEnabled(r.model_id, true);
    }
    if (rows.length) this.say(`switched on again at start (left off by an earlier mux): ${rows.map((r) => r.model_id).join(", ")}`, "warn");
  }

  /** Every tick: end the holds whose job ended, that never got a job, or that ran past the limit. */
  async tick() {
    const s = settings(), t = this.now();
    for (const h of [...this.holds.values()]) {
      if (t - h.since > s.videoYieldMaxMin * 60_000) { this.drop(h.token, `held ${s.videoYieldMaxMin} min, the limit`); continue; }
      if (!h.job) { if (t - h.since > 120_000) this.drop(h.token, "its job was never accepted"); continue; }
      const st = await this.d.jobState(h.job);
      h.checkedAt = this.now();
      if (st === "ended") this.drop(h.token, "its job ended");
    }
    // A table row with no hold (the owner's restore of mux's memory, a hold lost): switched back on
    if (!this.holds.size && this.rows().length && !this.restoring) await this.restore([], "no video job holds it");
  }

  report() {
    const s = settings();
    return {
      models: s.videoYieldModels, minGb: s.videoYieldMinGb, drainS: s.videoYieldDrainS, waitS: s.videoYieldWaitS, maxMin: s.videoYieldMaxMin,
      yielded: this.rows().map((r) => ({ model: r.model_id, since: r.at, for: r.for_model, wasLoaded: !!r.was_loaded, heldGb: r.held_gb })),
      holds: [...this.holds.values()].map((h) => ({ for: h.model, since: h.since, needGb: h.needGb, job: !!h.job, checkedAt: h.checkedAt || null })),
      log: this.log.slice(-20).reverse(),
    };
  }
}
