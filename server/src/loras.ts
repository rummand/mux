import { createHash, randomBytes } from "node:crypto";
import { closeSync, copyFileSync, createReadStream, createWriteStream, existsSync, mkdirSync, openSync, readFileSync, readSync, renameSync, rmSync, statSync } from "node:fs";
import { join } from "node:path";
import type { Readable } from "node:stream";
import { config } from "./config.js";
import { db, event, json, now } from "./db.js";
import { getRoute, routeOptIn, type Model } from "./models.js";
import { MuxError } from "./router/errors.js";
import { mayUse, type Tenant } from "./tenants.js";

/**
 * The LoRA library (docs/loras.md; the contract with Thread is in that doc). A LoRA is one `.safetensors` file in
 * `~/.mux/loras/<family>/<id>.safetensors` with a row in `loras`. Only the file's header is ever read here (8 bytes of
 * length, then JSON): no pickle, no code, nothing executed. The SHA-256 is kept and checked again before a request uses
 * the file. Files come from Hugging Face or Civitai (https only) or as an upload; they live on the machine that runs the
 * models (the Mac). A gateway (Railway) has no library: it passes /v1/loras and the `loras` field on to its node.
 *
 * Who owns what: a LoRA a tenant added is that tenant's (its `owner`); built-ins and the admin's are shared (`owner`
 * null), optionally to a list of tenants. A gateway's own tenant on the node (`gateway-…`, made by joinNode) says which
 * of its tenants is asking with `x-mux-lora-tenant`, and the node keeps that tenant's LoRAs apart as
 * `gateway-railway:thread`; from anyone else the header is ignored.
 */

export type LoraFamily = "flux2" | "flux2-9b" | "flux3" | "ltx2" | "wan22" | "hunyuan15";
export type LoraKind = "style" | "character" | "camera" | "speed" | "other";
/** `adult`: the families an adult LoRA may be for (owner, 2026-12-25; LTX-2.3 too: "We don't care we are in development
 * mode", against Lightricks' Acceptable Use Policy, which bars sexually explicit output: docs/video-hq.md). */
export const LORA_FAMILIES: Record<LoraFamily, { name: string; routes: string[]; adult?: boolean }> = {
  // FLUX.2 klein 4B takes adult LoRAs since 2026-12-27 (owner: "an adult LoRA for klein, run alongside her own LoRA"):
  // the image server burns the AI label into every picture made with one, and an edit needs `image_source` (docs/adult-loras.md)
  flux2: { name: "FLUX.2 [klein] 4B", routes: ["image", "image-edit"], adult: true },
  // FLUX.2 klein 9B (2026-12-28, for LoRAs trained on its Base: docs/lora-training.md): the distilled 9B at 8 bits on the
  // image server, routes image-9b / image-edit-9b. FLUX Non-Commercial License v2.1 (allowed: we are research). No adult LoRAs.
  "flux2-9b": { name: "FLUX.2 [klein] 9B", routes: ["image-9b", "image-edit-9b"] },
  flux3: { name: "FLUX 3 Image Klein", routes: ["image-edit-hq"] },
  ltx2: { name: "LTX-2.3", routes: ["video-hq"], adult: true },
  wan22: { name: "Wan 2.2 A14B", routes: ["video-wan"], adult: true },
  hunyuan15: { name: "HunyuanVideo 1.5", routes: ["video-hunyuan"], adult: true },
};
const KINDS: LoraKind[] = ["style", "character", "camera", "speed", "other"];
/** 2.5 GB (owner, 2026-12-23: Lightricks' jib and static camera LoRAs are 2.2 GB). */
export const MAX_LORA_BYTES = 2.5 * 1024 ** 3;
const CAP = "2.5 GB";
export const MAX_LORAS = 3;
export const MAX_SCALE = 2;
/** safetensors' own limit on the header (its reference implementation refuses more). */
const MAX_HEADER = 100 * 1024 * 1024;
export const LORA_TENANT_HEADER = "x-mux-lora-tenant";
/**
 * Adult LoRAs (docs/loras.md): only the admin adds them (`adult: true`, for a family that takes them; a tenant's adult
 * LoRA is still refused), and only a tenant whose `allowed` names "+adult-loras" sees or uses them. The Mac decides: a
 * gateway's caller needs the gateway to say it is opted in (this header, from Railway's own list) AND this Mac's
 * `gateway-…` tenant to name it, "+adult-loras:<tenant>" (or "+adult-loras" for all its opted-in tenants, as before).
 * The header alone never opens them.
 */
export const ADULT_LORAS = "adult-loras";
export const LORA_ADULT_HEADER = "x-mux-lora-adult";
export const mayUseAdultLoras = (t: Pick<Tenant, "allowed"> | null | undefined) => mayUse(t, ADULT_LORAS, true);

export const loraDir = () => join(config.home, "loras");

db.exec(`CREATE TABLE IF NOT EXISTS loras (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, family TEXT NOT NULL DEFAULT '', routes TEXT NOT NULL DEFAULT '[]',
  kind TEXT NOT NULL DEFAULT 'other', licence TEXT NOT NULL DEFAULT '', credit TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '',
  revision TEXT, trigger_words TEXT NOT NULL DEFAULT '[]', default_scale REAL NOT NULL DEFAULT 1, size_bytes INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '', owner TEXT, tenants TEXT, status TEXT NOT NULL DEFAULT 'ready', error TEXT, added_at INTEGER NOT NULL, notes TEXT NOT NULL DEFAULT '')`);
// 2026-12-25: adult LoRAs (video-wan), behind "+adult-loras"
try { db.exec("ALTER TABLE loras ADD COLUMN adult INTEGER NOT NULL DEFAULT 0"); } catch { /* there already */ }
// 2026-12-26: notes came with the CREATE above, so a table made before it lacked the column ("table loras has no column
// named notes" on the Mac when the wan-adult set was added)
try { db.exec("ALTER TABLE loras ADD COLUMN notes TEXT NOT NULL DEFAULT ''"); } catch { /* there already */ }

export interface Lora {
  id: string; name: string; family: LoraFamily; routes: string[]; kind: LoraKind; licence: string; credit: string; source_url: string;
  revision?: string; trigger_words: string[]; default_scale: number; size_bytes: number; sha256: string;
  /** The tenant that added it (as its caller knows it), or null: built-in or shared. */
  owner_tenant: string | null; added_at: number; status: "fetching" | "ready" | "failed"; error?: string;
  /** What a caller should know: e.g. a built-in trained for another base model and served as a trial. */
  notes: string;
  /** Adult content (admin-added only; seen only by tenants opted in to "+adult-loras"). */
  adult: boolean;
}
interface Row {
  id: string; name: string; family: string; routes: string; kind: string; licence: string; credit: string; source_url: string; revision: string | null;
  trigger_words: string; default_scale: number; size_bytes: number; sha256: string; owner: string | null; tenants: string | null;
  status: Lora["status"]; error: string | null; added_at: number; notes: string; adult?: number;
}

/** The caller as the library sees it: the key its LoRAs are kept under, the name it is shown, and its tenant's routes. */
export interface LoraCaller { owner: string; shownAs: string; tenant: Pick<Tenant, "id" | "allowed"> | null; admin?: boolean; adult?: boolean }

/** Who is asking: a tenant, or one of a gateway's tenants when the gateway says so (only `gateway-…` tenants may). */
export function loraCaller(tenant: Pick<Tenant, "id" | "allowed">, onBehalf?: string | null, adultHeader?: string | null): LoraCaller {
  const sub = (onBehalf ?? "").trim();
  const gw = tenant.id.startsWith("gateway-");
  const named = gw && /^[\w.-]{1,64}$/.test(sub);
  // Adult LoRAs: the tenant opted in; a gateway's caller also needs the gateway to say so and this Mac to name it
  const adult = gw
    ? adultHeader === "1" && (mayUseAdultLoras(tenant) || (named && mayUse(tenant, `${ADULT_LORAS}:${sub}`, true)))
    : mayUseAdultLoras(tenant);
  if (named) return { owner: `${tenant.id}:${sub}`, shownAs: sub, tenant, adult };
  return { owner: tenant.id, shownAs: tenant.id, tenant, adult };
}
export const ADMIN_CALLER: LoraCaller = { owner: "", shownAs: "admin", tenant: null, admin: true };

const toLora = (r: Row, caller: LoraCaller): Lora => ({
  id: r.id, name: r.name, family: r.family as LoraFamily, routes: json(r.routes, []), kind: r.kind as LoraKind, licence: r.licence, credit: r.credit,
  source_url: r.source_url, ...(r.revision ? { revision: r.revision } : {}), trigger_words: json(r.trigger_words, []), default_scale: r.default_scale,
  size_bytes: r.size_bytes, sha256: r.sha256, added_at: r.added_at, notes: r.notes ?? "", adult: !!r.adult, status: r.status, ...(r.error ? { error: r.error } : {}),
  owner_tenant: r.owner === null ? null : caller.admin ? r.owner : r.owner === caller.owner ? caller.shownAs : r.owner,
});

const routeOpen = (t: LoraCaller["tenant"], name: string) => { const r = getRoute(name); return mayUse(t, name, r ? routeOptIn(r) : false); };

/** May this caller see and use this LoRA: its own, or a shared one for it, on a route its tenant may use. */
function visible(r: Row, c: LoraCaller): boolean {
  if (c.admin) return true;
  if (r.adult && !c.adult) return false;
  if (r.owner !== null && r.owner !== c.owner) return false;
  if (r.owner !== null && r.status !== "ready") return true;   // its own, still fetching or failed: no family or routes yet
  if (r.owner === null) {
    const only = json<string[] | null>(r.tenants, null);
    if (only && !only.includes(c.owner) && !only.includes(c.shownAs) && !only.includes(c.tenant?.id ?? "")) return false;
  }
  return json<string[]>(r.routes, []).some((n) => routeOpen(c.tenant, n));
}

export function listLoras(c: LoraCaller): Lora[] {
  return (db.prepare("SELECT * FROM loras ORDER BY added_at DESC").all() as Row[]).filter((r) => visible(r, c)).map((r) => toLora(r, c));
}
export function getLora(c: LoraCaller, id: string): Lora | null {
  const r = db.prepare("SELECT * FROM loras WHERE id = ?").get(id) as Row | undefined;
  return r && visible(r, c) ? toLora(r, c) : null;
}
const rowOf = (id: string) => db.prepare("SELECT * FROM loras WHERE id = ?").get(id) as Row | undefined;
export const loraPath = (family: string, id: string) => join(loraDir(), family, `${id}.safetensors`);

/** DELETE: the tenant that added it, or the admin. Another tenant's LoRA is "not found" (its existence is not told). */
export function deleteLora(c: LoraCaller, id: string): void {
  const r = rowOf(id);
  if (!r || !visible(r, c)) throw new MuxError(404, "lora_not_found", `no LoRA ${id} for this key`);
  if (!c.admin && r.owner !== c.owner) throw new MuxError(403, "forbidden", `${id} is shared (built in or the admin's): only the admin can delete it`);
  if (inUse.get(id)) throw new MuxError(409, "lora_in_use", `${id} is being used by a request right now: try again when it is done`);
  rmSync(loraPath(r.family, r.id), { force: true });
  db.prepare("DELETE FROM loras WHERE id = ?").run(id);
}

/** PATCH (admin): who it belongs to and which tenants see a shared one. */
export function patchLora(id: string, p: { owner_tenant?: string | null; tenants?: string[] | null; name?: string; licence?: string; credit?: string; kind?: string; default_scale?: number; trigger_words?: string[] }): Lora {
  const r = rowOf(id);
  if (!r) throw new MuxError(404, "lora_not_found", `no LoRA ${id}`);
  const next: Row = { ...r };
  if (p.owner_tenant !== undefined) next.owner = p.owner_tenant === null || p.owner_tenant === "" ? null : String(p.owner_tenant);
  if (p.tenants !== undefined) next.tenants = p.tenants === null ? null : JSON.stringify(p.tenants.map(String));
  if (typeof p.name === "string" && p.name.trim()) next.name = p.name.trim().slice(0, 200);
  if (typeof p.licence === "string") next.licence = p.licence.slice(0, 2000);
  if (typeof p.credit === "string") next.credit = p.credit.slice(0, 500);
  if (typeof p.kind === "string" && (KINDS as string[]).includes(p.kind)) next.kind = p.kind;
  if (p.default_scale !== undefined) next.default_scale = checkScale(p.default_scale, "default_scale");
  if (Array.isArray(p.trigger_words)) next.trigger_words = JSON.stringify(p.trigger_words.map(String).slice(0, 20));
  if (p.name || p.trigger_words) screen([next.name, ...json<string[]>(next.trigger_words, [])], {}, { allowAdult: !!r.adult });
  db.prepare("UPDATE loras SET owner=@owner, tenants=@tenants, name=@name, licence=@licence, credit=@credit, kind=@kind, default_scale=@default_scale, trigger_words=@trigger_words WHERE id=@id").run(next);
  return toLora(next, ADMIN_CALLER);
}

// ── The header: read, never run ─────────────────────────────────────────────────────────────────────────────────

export interface SafetensorsHeader { tensors: Record<string, { dtype: string; shape: number[] }>; metadata: Record<string, string> }

const refuse = (type: string, message: string) => new MuxError(400, type, message);

/** Parse a safetensors header from its first bytes (8-byte little-endian length, then that much JSON). */
export function parseHeader(head: Buffer, fileSize: number): SafetensorsHeader {
  if (head.length < 8 || fileSize < 10) throw refuse("not_safetensors", "not a safetensors file: too short");
  const n = Number(head.readBigUInt64LE(0));
  if (n < 2 || n > MAX_HEADER || n > fileSize - 8) throw refuse("not_safetensors", "not a safetensors file: its header length is impossible");
  if (head.length < 8 + n) throw refuse("not_safetensors", "not a safetensors file: the header is cut off");
  let raw: unknown;
  try { raw = JSON.parse(head.subarray(8, 8 + n).toString("utf8")); } catch { throw refuse("not_safetensors", "not a safetensors file: its header is not JSON"); }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw refuse("not_safetensors", "not a safetensors file: its header is not a JSON object");
  const tensors: SafetensorsHeader["tensors"] = {};
  let metadata: Record<string, string> = {};
  const dataLen = fileSize - 8 - n;
  for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
    if (k === "__metadata__") {
      if (v && typeof v === "object" && !Array.isArray(v)) metadata = Object.fromEntries(Object.entries(v as Record<string, unknown>).map(([a, b]) => [a, String(b)]));
      continue;
    }
    const t = v as { dtype?: unknown; shape?: unknown; data_offsets?: unknown };
    const off = t?.data_offsets;
    if (!t || typeof t.dtype !== "string" || !Array.isArray(t.shape) || !t.shape.every((d) => Number.isInteger(d) && (d as number) >= 0)
      || !Array.isArray(off) || off.length !== 2 || !off.every((d) => Number.isInteger(d)) || (off[0] as number) < 0 || (off[0] as number) > (off[1] as number) || (off[1] as number) > dataLen) {
      throw refuse("not_safetensors", `not a valid safetensors file: tensor ${k.slice(0, 80)} is malformed`);
    }
    tensors[k] = { dtype: t.dtype, shape: t.shape as number[] };
  }
  if (!Object.keys(tensors).length) throw refuse("not_safetensors", "the file holds no tensors");
  return { tensors, metadata };
}

/** The header of a file on disk: its first 8 bytes, then the header alone. */
export function readHeader(path: string): SafetensorsHeader {
  const size = statSync(path).size;
  const fd = openSync(path, "r");
  try {
    const len = Buffer.alloc(8);
    if (readSync(fd, len, 0, 8, 0) < 8) throw refuse("not_safetensors", "not a safetensors file: too short");
    const n = Number(len.readBigUInt64LE(0));
    if (n < 2 || n > MAX_HEADER || n > size - 8) throw refuse("not_safetensors", "not a safetensors file: its header length is impossible");
    const head = Buffer.alloc(8 + n);
    len.copy(head);
    readSync(fd, head, 8, n, 8);
    return parseHeader(head, size);
  } finally { closeSync(fd); }
}

/**
 * Which model a LoRA is for, from its tensor names and shapes and its metadata (checked against published LoRAs on
 * Hugging Face, 2026-12-23; docs/loras.md):
 * - FLUX 3 Image Klein: `mode_blocks.*` / `content_mode_blocks.*` / `txt_mode_blocks.*`, 28 single blocks, width 3072.
 * - LTX-2.3: `transformer_blocks.N.attn1|attn2|ff.net…` (48 blocks, width 4096); metadata `model_version` 2.3.x when
 *   given (another version is refused).
 * - FLUX.2 [klein] 4B: double (`double_blocks` / `transformer_blocks`, at most 5) and single blocks (`single_blocks` /
 *   `single_transformer_blocks`, at most 20), width 3072, and something only FLUX.2 has (`to_qkv_mlp_proj`, the
 *   `double_stream_modulation_*`, an MLP 18432 wide, a 7680-wide text input) or metadata naming it. FLUX.1 (19 and 38
 *   blocks, MLP 12288) and FLUX.2 dev (6144 wide) are refused: mux does not serve them.
 * - FLUX.2 [klein] 9B (since 2026-12-28): the same names, width 4096, at most 8 double and 24 single blocks, an MLP
 *   24576 wide, a 12288-wide text input (mflux 0.24's flux2-klein-9b config).
 */
export function detectFamily(h: SafetensorsHeader): LoraFamily {
  const keys = Object.keys(h.tensors).map((k) => k.replace(/^(base_model\.model\.|model\.diffusion_model\.|diffusion_model\.|transformer\.|lora_unet_|lycoris_)/, ""));
  const norm = keys.map((k) => k.replace(/_(\d+)_/g, ".$1.").replace(/_(?=(attn|mlp|mod|proj|qkv|linear|norm|ff|to)[._])/g, "."));
  const hint = ["ss_base_model_version", "base_model", "modelspec.architecture", "model_version", "ss_sd_model_name", "baseModel"]
    .map((k) => h.metadata[k] ?? "").join(" ").toLowerCase();
  const maxIndex = (re: RegExp) => norm.reduce((m, k) => { const x = re.exec(k); return x ? Math.max(m, Number(x[1])) : m; }, -1) + 1;
  // The model's width: the input of its query/key/value projections (an output projection's input is wider), the most common
  const widthCount = new Map<number, number>();
  const outs = new Set<number>();
  for (const [k, t] of Object.entries(h.tensors)) {
    if (/(lora_A|lora_down)(\.default)?\.weight$/.test(k) && t.shape.length === 2 && /(attn1?\.to_[qkv]|img_attn[._]qkv|to_qkv_mlp_proj|linear1|attn[._]qkv)[._]/.test(k)) widthCount.set(t.shape[1], (widthCount.get(t.shape[1]) ?? 0) + 1);
    if (/(lora_B|lora_up)(\.default)?\.weight$/.test(k) && t.shape.length === 2 && /mlp\.0|linear_in/.test(k)) outs.add(t.shape[0]);
  }
  const width = [...widthCount].sort((x, y) => y[1] - x[1])[0]?.[0] ?? null;
  const unsupported = (what: string) => refuse("family_unsupported", `${what}; mux serves LoRAs for ${Object.values(LORA_FAMILIES).map((f) => f.name).join(", ")}`);

  // HunyuanVideo 1.5 (54 double-stream blocks, 2048 wide; docs/video-hunyuan.md): Tencent's / ComfyUI's / musubi's names
  // (`double_blocks.N.img_attn_q` — q, k and v apart, which no FLUX or HunyuanVideo 1.0 LoRA has — `img_mlp.fc1`,
  // `img_mod.linear`, the same with txt_; kohya's with underscores), or diffusers' (`transformer_blocks.N.attn.to_q`,
  // `add_q_proj`, `ff.net` …) 2048 wide with no single blocks. Checked on the shapes of HunyuanVideo15Transformer3DModel
  // (diffusers 0.42.1) and Tencent's original names (diffusers' scripts/convert_hunyuan_video1_5_to_diffusers.py).
  const hvOrig = keys.some((k) => /(^|[._])double_blocks[._]\d+[._](img|txt)_(attn_[qkv]|attn_proj|mlp[._]fc[12]|mod[._]linear)[._]/.test(k));
  const hvDiff = keys.some((k) => /^transformer_blocks\.\d+\.(attn\.(to_[qkv]|add_[qkv]_proj|to_out\.0|to_add_out)|ff(_context)?\.net\.|norm1(_context)?\.linear)/.test(k))
    && !keys.some((k) => /(^|[._])single_(transformer_)?blocks[._]/.test(k));
  if (hvOrig || hvDiff) {
    const hvWidths = new Map<number, number>();
    for (const [k, t] of Object.entries(h.tensors)) {
      if (/(lora_A|lora_down)(\.default)?\.weight$/.test(k) && t.shape.length === 2 && /((img|txt)_attn_[qkv]|attn\.(to_[qkv]|add_[qkv]_proj))[._]/.test(k)) hvWidths.set(t.shape[1], (hvWidths.get(t.shape[1]) ?? 0) + 1);
    }
    const hvWidth = [...hvWidths].sort((x, y) => y[1] - x[1])[0]?.[0] ?? null;
    const blocks = Math.max(maxIndex(/^(?:double_blocks|transformer_blocks)\.(\d+)\./), maxIndex(/double_blocks[._](\d+)[._]/));
    if (hvOrig || hvWidth === 2048) {
      if (hvWidth !== null && hvWidth !== 2048) throw unsupported(`a HunyuanVideo LoRA ${hvWidth} wide (HunyuanVideo 1.5 is 2048; 1.0 is 3072 and is not served)`);
      if (blocks > 54) throw unsupported(`a HunyuanVideo LoRA for ${blocks} blocks (HunyuanVideo 1.5 has 54)`);
      return "hunyuan15";
    }
  }
  // Wan 2.2 A14B (and Wan 2.1 14B, the same transformer): `blocks.N.self_attn|cross_attn.q|k|v|o` and `blocks.N.ffn.0|2`,
  // 40 blocks, 5120 wide (lightx2v's Lightning and the general NSFW LoRA, read 2026-12-25). mlx-video reads only these
  // dotted names; kohya's `lora_unet_blocks_0_self_attn_q` would load as nothing, so it is refused in words
  if (keys.some((k) => /^blocks\.\d+\.((self|cross)_attn\.[qkvo]|ffn\.[02])\./.test(k))) {
    const ws = Object.entries(h.tensors).filter(([k, t]) => /\.self_attn\.q\.(lora_A|lora_down)\.weight$/.test(k) && t.shape.length === 2).map(([, t]) => t.shape[1]);
    const w = ws[0] ?? null;
    if (w !== null && w !== 5120) throw unsupported(`a Wan LoRA ${w} wide (Wan 2.2 A14B is 5120; 1.3B and 5B are not served)`);
    if (maxIndex(/^blocks\.(\d+)\./) > 40) throw unsupported("a Wan LoRA for more blocks than Wan 2.2 A14B has (40)");
    return "wan22";
  }
  if (keys.some((k) => /^blocks_\d+_((self|cross)_attn|ffn)/.test(k))) throw unsupported("a Wan LoRA in kohya names (lora_unet_blocks_…): mlx-video reads only diffusers/ComfyUI names (diffusion_model.blocks.N.self_attn.q…)");
  if (norm.some((k) => /(^|\.)(content_)?(txt_)?mode_blocks\./.test(k)) || /flux[-_.]?3/.test(hint)) {
    if (width !== null && width !== 3072) throw unsupported(`a FLUX 3 LoRA ${width} wide (FLUX 3 Image Klein is 3072)`);
    if (maxIndex(/single_(?:transformer_)?blocks\.(\d+)\./) > 28) throw unsupported("a FLUX 3 LoRA for more single blocks than FLUX 3 Image Klein has (28)");
    return "flux3";
  }
  if (norm.some((k) => /^transformer_blocks\.\d+\.(attn1|attn2|audio_attn1|audio_attn2|video_to_audio_attn|audio_to_video_attn)\./.test(k))) {
    const version = (h.metadata.model_version ?? "").trim();
    if (version && !version.startsWith("2.3")) throw unsupported(`an LTX LoRA for model version ${version.slice(0, 20)} (mux serves LTX-2.3)`);
    if (width !== null && width !== 4096) throw unsupported(`an LTX LoRA ${width} wide (LTX-2.3 is 4096)`);
    if (maxIndex(/^transformer_blocks\.(\d+)\./) > 48) throw unsupported("an LTX LoRA for more blocks than LTX-2.3 has (48)");
    return "ltx2";
  }
  const doubles = maxIndex(/^(?:double_blocks|transformer_blocks)\.(\d+)\./);
  const singles = maxIndex(/^single_(?:transformer_)?blocks\.(\d+)\./);
  if (doubles > 0 || singles > 0) {
    const flux2Mark = [...keys, ...norm].some((k) => /to_qkv_mlp_proj|double_stream_modulation|single_stream_modulation|linear_in|linear_out/.test(k))
      || outs.has(18432) || Object.entries(h.tensors).some(([k, t]) => /context_embedder|txt_in/.test(k) && /lora_A|lora_down/.test(k) && t.shape[1] === 7680)
      || /flux[-_.]?2|klein/.test(hint);
    if (/flux[-_.]?1|flux[-_.]?dev|flux[-_.]?schnell/.test(hint) || (outs.has(12288) && width !== 4096)) throw unsupported("a FLUX.1 LoRA");
    const flux2Mark9 = flux2Mark || outs.has(24576) || Object.entries(h.tensors).some(([k, t]) => /context_embedder|txt_in/.test(k) && /lora_A|lora_down/.test(k) && t.shape[1] === 12288);
    if (width === 4096) {
      if (doubles > 8 || singles > 24) throw unsupported(`a FLUX.2 LoRA 4096 wide for ${doubles} double and ${singles} single blocks (klein 9B has 8 and 24)`);
      if (!flux2Mark9) throw unsupported("a FLUX LoRA 4096 wide with nothing that says FLUX.2 (no FLUX.2-only layer, no metadata naming it)");
      return "flux2-9b";
    }
    if (width !== null && width !== 3072) throw unsupported(`a FLUX.2 LoRA ${width} wide (dev is not served; klein 4B is 3072, klein 9B 4096)`);
    if (doubles > 5 || singles > 20) throw unsupported(`a FLUX LoRA for ${doubles} double and ${singles} single blocks (FLUX.2 klein 4B has 5 and 20; FLUX.1 has 19 and 38)`);
    if (!flux2Mark && /9b/.test(hint)) throw unsupported("a FLUX.2 klein 9B LoRA with no width to check");
    if (!flux2Mark) throw unsupported("a FLUX LoRA with nothing that says FLUX.2 (no FLUX.2-only layer, no metadata naming it)");
    return "flux2";
  }
  throw unsupported("tensor names of no model mux knows");
}

// ── Refusals: likeness, illegal, adult ──────────────────────────────────────────────────────────────────────────

const ILLEGAL = ["loli", "lolicon", "shota", "shotacon", "underage", "preteen", "pre-teen", "csam", "jailbait", "child porn", "childporn", "rape", "raped",
  "bestiality", "zoophilia", "snuff", "necrophilia", "non-consensual", "nonconsensual", "noncon", "pedo", "pedophile", "paedophile"];
const ADULT = ["nsfw", "nude", "nudes", "nudity", "naked", "porn", "porno", "pornographic", "pornstar", "hentai", "sex", "sexy", "sexual", "explicit", "erotic",
  "erotica", "xxx", "lewd", "nipple", "nipples", "genitals", "genital", "penis", "vagina", "pussy", "boobs", "breasts", "topless", "bottomless", "bdsm",
  "fetish", "18+", "r18", "r-18", "not-for-all-audiences", "ahegao", "cum", "futanari", "futa", "onlyfans", "lingerie", "undressed", "uncensored"];
const LIKENESS = ["celebrity", "celebrities", "celeb", "real person", "real people", "real human", "likeness", "lookalike", "look-alike", "deepfake",
  "deep fake", "faceswap", "face swap", "public figure", "politician", "politicians", "influencer", "instagram model", "tiktoker", "youtuber",
  "streamer", "actress", "actor", "famous person", "person of interest"];
const MINOR = ["child", "children", "kid", "kids", "minor", "minors", "teen", "teens", "teenage", "young girl", "young boy", "schoolgirl", "schoolboy"];

/** Words of a text, lower case, on any non-letter (so "Essex" holds no "sex"), with the two-word phrases. */
function phrases(text: string): Set<string> {
  const words = text.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9+-]+/).filter(Boolean);
  const out = new Set<string>();
  for (const [i, w] of words.entries()) {
    out.add(w);
    if (words[i + 1]) { out.add(`${w} ${words[i + 1]}`); out.add(`${w}${words[i + 1]}`); }
    for (const part of w.split("-")) out.add(part);
  }
  return out;
}

/**
 * Refuse a LoRA whose name, tags, trigger words or metadata name a real person, illegal content, or adult content
 * (there is no adult LoRA route). A source's own flags count too: Civitai's `poi` (a real person) and `nsfw`, Hugging
 * Face's `not-for-all-audiences`. Words only: a name that is a real person's and says nothing else gets through, which
 * is why likeness is also the Attachment A / Acceptable Use rule the tenant agreed to (docs/loras.md).
 */
export function screen(texts: string[], flags: { poi?: boolean; nsfw?: boolean } = {}, opts: { allowAdult?: boolean } = {}): void {
  const words = phrases(texts.filter(Boolean).join(" \n "));
  const hit = (list: string[]) => list.find((w) => words.has(w));
  const ill = hit(ILLEGAL);
  const adult = hit(ADULT);
  if (ill) throw refuse("refused_content", `refused: "${ill}" describes content mux never makes`);
  if (adult && hit(MINOR)) throw refuse("refused_content", "refused: adult words beside words about minors");
  if (flags.poi) throw refuse("likeness", "refused: its source marks it as a real person's likeness");
  const like = hit(LIKENESS);
  if (like) throw refuse("likeness", `refused: "${like}" says it is a real person's likeness`);
  if (opts.allowAdult) return;   // the admin's adult LoRA (video-wan): illegal, minors and likeness are still refused above
  if (flags.nsfw || adult) throw refuse("adult", `refused: ${adult ? `"${adult}"` : "its source's adult flag"} marks adult content, and no adult LoRA route is open`);
}

const PROMPT_REFUSED_WITH_ADULT = ["teenager", "little girl", "little boy", "unconscious", "asleep", "drugged", "forced"];
/** A prompt for an adult LoRA: words about minors (ILLEGAL, MINOR) or non-consent are refused (refused_content). */
export function screenAdultPrompt(text: string): void {
  const words = phrases(text);
  const hit = [...ILLEGAL, ...MINOR, ...PROMPT_REFUSED_WITH_ADULT].find((w) => words.has(w));
  if (hit) throw refuse("refused_content", `refused: "${hit}" — with an adult LoRA, mux makes fictional adults only, and nothing without consent`);
}

/** The metadata worth reading for the refusals: titles, trigger words and the training captions' tags (kohya). */
function metadataTexts(m: Record<string, string>): string[] {
  const out: string[] = [];
  for (const k of ["name", "ss_output_name", "modelspec.title", "modelspec.tags", "trigger", "trigger_words", "ss_training_comment", "modelspec.description"]) if (m[k]) out.push(m[k].slice(0, 4000));
  for (const k of ["ss_tag_frequency", "ss_dataset_dirs"]) {
    try {
      const j = JSON.parse(m[k] ?? "{}") as Record<string, unknown>;
      for (const [dir, tags] of Object.entries(j)) { out.push(dir); if (tags && typeof tags === "object") out.push(Object.keys(tags as object).slice(0, 2000).join(", ")); }
    } catch { /* not JSON: nothing to read */ }
  }
  return out;
}

// ── Adding one: a fetch or an upload ────────────────────────────────────────────────────────────────────────────

export interface AddFields { adult?: boolean; name?: string; licence?: string; credit?: string; trigger_words?: string[] | string; default_scale?: number | string; kind?: string; file?: string; revision?: string; sha256?: string; id?: string; tenants?: string[]; notes?: string }

function checkScale(v: unknown, what = "scale"): number {
  const n = typeof v === "string" && v.trim() !== "" ? Number(v) : v;
  if (typeof n !== "number" || !Number.isFinite(n) || n < 0 || n > MAX_SCALE) throw new MuxError(400, "invalid_request", `${what} must be a number from 0 to ${MAX_SCALE}`);
  return n;
}
const words = (v: unknown): string[] => (Array.isArray(v) ? v : typeof v === "string" && v.trim() ? (v.trim().startsWith("[") ? json<string[]>(v, []) : v.split(",")) : [])
  .map((x) => String(x).trim()).filter(Boolean).slice(0, 20).map((x) => x.slice(0, 100));
const newId = () => `lora_${randomBytes(8).toString("hex")}`;

/** Tenants may not pick an id; the admin may (built-ins: `ltx-camera-dolly-in`). */
function idFor(c: LoraCaller, f: AddFields): string {
  if (!c.admin || !f.id) return newId();
  if (!/^[a-z0-9][a-z0-9._-]{1,63}$/.test(f.id)) throw new MuxError(400, "invalid_request", "id: lower-case letters, digits, . _ - (2–64)");
  return f.id;
}

/** A file on disk (fetched or uploaded) checked and moved into the library; the row becomes ready. Refusals delete it. */
function admit(tmp: string, size: number, sha256: string, row: Row, extraTexts: string[], flags: { poi?: boolean; nsfw?: boolean }, expectSha?: string): Row {
  try {
    if (size > MAX_LORA_BYTES) throw refuse("too_large", `the file is ${(size / 1024 ** 3).toFixed(2)} GB; at most ${CAP}`);
    if (expectSha && expectSha.toLowerCase() !== sha256) throw refuse("sha256_mismatch", `the file's SHA-256 is ${sha256}, not the pinned ${expectSha.toLowerCase()}`);
    const h = readHeader(tmp);
    const family = detectFamily(h);
    // an adult LoRA only for a family that takes them (LORA_FAMILIES[…].adult): for any other it is screened as any LoRA
    screen([row.name, ...json<string[]>(row.trigger_words, []), ...extraTexts, ...metadataTexts(h.metadata)], flags, { allowAdult: !!row.adult && !!LORA_FAMILIES[family].adult });
    const meta = h.metadata;
    const ready: Row = {
      ...row, family, routes: JSON.stringify(LORA_FAMILIES[family].routes), size_bytes: size, sha256, status: "ready", error: null,
      licence: row.licence || meta.license?.split("\n").map((l) => l.trim()).find(Boolean)?.slice(0, 200) || "",
    };
    mkdirSync(join(loraDir(), family), { recursive: true });
    renameSync(tmp, loraPath(family, row.id));
    verified.set(loraPath(family, row.id), stamp(loraPath(family, row.id), sha256));
    return ready;
  } catch (e) {
    rmSync(tmp, { force: true });
    throw e;
  }
}

function insert(r: Row) {
  db.prepare(`INSERT INTO loras(id, name, family, routes, kind, licence, credit, source_url, revision, trigger_words, default_scale, size_bytes, sha256, owner, tenants, status, error, added_at, notes, adult)
    VALUES(@id, @name, @family, @routes, @kind, @licence, @credit, @source_url, @revision, @trigger_words, @default_scale, @size_bytes, @sha256, @owner, @tenants, @status, @error, @added_at, @notes, @adult)
    ON CONFLICT(id) DO UPDATE SET name=excluded.name, family=excluded.family, routes=excluded.routes, kind=excluded.kind, licence=excluded.licence, credit=excluded.credit,
      source_url=excluded.source_url, revision=excluded.revision, trigger_words=excluded.trigger_words, default_scale=excluded.default_scale, size_bytes=excluded.size_bytes,
      sha256=excluded.sha256, owner=excluded.owner, tenants=excluded.tenants, status=excluded.status, error=excluded.error, notes=excluded.notes, adult=excluded.adult`).run({ ...r, adult: r.adult ? 1 : 0 });
}

function baseRow(c: LoraCaller, f: AddFields, source: string): Row {
  const kind = typeof f.kind === "string" && (KINDS as string[]).includes(f.kind) ? f.kind : "other";
  const id = idFor(c, f);
  if (rowOf(id) && !c.admin) throw new MuxError(409, "lora_exists", `${id} exists`);
  return {
    id, name: (f.name ?? "").trim().slice(0, 200) || id, family: "", routes: "[]", kind, licence: (f.licence ?? "").slice(0, 2000), credit: (f.credit ?? "").slice(0, 500),
    source_url: source, revision: f.revision ?? null, notes: c.admin ? (f.notes ?? "").slice(0, 2000) : "", trigger_words: JSON.stringify(words(f.trigger_words)),
    default_scale: f.default_scale === undefined || f.default_scale === "" ? 1 : checkScale(f.default_scale, "default_scale"), size_bytes: 0, sha256: "",
    owner: c.admin ? null : c.owner, tenants: c.admin && Array.isArray(f.tenants) ? JSON.stringify(f.tenants.map(String)) : null, status: "fetching", error: null, added_at: now(),
    adult: c.admin && f.adult === true ? 1 : 0,   // only the admin adds an adult LoRA; a tenant's is refused as before
  };
}

/** An upload, already written to `tmp` by the caller (its size and SHA-256 counted on the way). 201 with the LoRA. */
export function addUpload(c: LoraCaller, tmp: string, size: number, sha256: string, filename: string, f: AddFields): Lora {
  if (!/\.safetensors$/i.test(filename)) { rmSync(tmp, { force: true }); throw refuse("not_safetensors", "only .safetensors files are taken"); }
  let row: Row;
  try { row = baseRow(c, { ...f, name: f.name || filename.replace(/\.safetensors$/i, "") }, `upload:${filename.slice(0, 200)}`); } catch (e) { rmSync(tmp, { force: true }); throw e; }
  const ready = admit(tmp, size, sha256, row, [filename], {}, f.sha256);
  insert(ready);
  event("info", "loras", `${ready.id} (${ready.family}) uploaded by ${c.shownAs}, ${(size / 1024 ** 2).toFixed(0)} MB`);
  return toLora(ready, c);
}

/**
 * A LoRA mux trained itself (lora-training.ts): the trainer's file, hashed here, checked like any upload (header,
 * family, the refusals) and kept as the caller's own. Unlike an upload, notes and the source are mux's own words.
 */
export function addTrained(c: LoraCaller, file: string, f: AddFields & { source: string }): Lora {
  const h = createHash("sha256");
  const fd = openSync(file, "r");
  try { const buf = Buffer.alloc(1 << 20); let n: number; while ((n = readSync(fd, buf, 0, buf.length, null)) > 0) h.update(buf.subarray(0, n)); } finally { closeSync(fd); }
  const size = statSync(file).size;
  const row: Row = { ...baseRow(c, f, f.source.slice(0, 200)), notes: (f.notes ?? "").slice(0, 2000) };
  const tmp = join(loraDir(), "tmp", `trained-${row.id}.part`);
  mkdirSync(join(loraDir(), "tmp"), { recursive: true });
  renameOrCopy(file, tmp);
  const ready = admit(tmp, size, h.digest("hex"), row, [], {});
  insert(ready);
  event("info", "loras", `${ready.id} (${ready.family}) trained for ${c.shownAs}, ${(size / 1024 ** 2).toFixed(0)} MB`);
  return toLora(ready, c);
}
/** The library may be on another volume (the external drive, linked back): rename, else copy and delete. */
function renameOrCopy(from: string, to: string) {
  try { renameSync(from, to); } catch (e) {
    if ((e as NodeJS.ErrnoException).code !== "EXDEV") throw e;
    copyFileSync(from, to); rmSync(from, { force: true });
  }
}

// Where a fetch may go. The first URL must be huggingface.co or civitai.com; their downloads redirect to their own
// storage (Hugging Face's CDN and Xet bridge, Civitai's delivery bucket on Cloudflare R2), so the hops may go there.
const START_HOSTS = ["huggingface.co", "civitai.com"];
const HOP_HOSTS: Record<string, RegExp> = {
  "huggingface.co": /(^|\.)(huggingface\.co|hf\.co)$/,
  "civitai.com": /(^|\.)(civitai\.com|r2\.cloudflarestorage\.com|civitai\.red|civitai-delivery-worker-prod\.[a-z0-9.-]+)$/,
};

export interface Source { download: string; site: "huggingface.co" | "civitai.com"; texts: string[]; flags: { poi?: boolean; nsfw?: boolean }; licence?: string; credit?: string; revision?: string; name?: string; expectSha?: string; filename: string }

type Fetcher = typeof fetch;
let fetcher: Fetcher = (...a) => fetch(...a);
/** Tests stand in for Hugging Face and Civitai. */
export function setLoraFetcher(f: Fetcher | null) { fetcher = f ?? ((...a) => fetch(...a)); }

async function getJson<T>(url: string, headers: Record<string, string>): Promise<T> {
  const r = await fetcher(url, { headers, signal: AbortSignal.timeout(20_000) });
  if (!r.ok) throw new MuxError(400, "fetch_failed", `${new URL(url).host} answered ${r.status} for ${new URL(url).pathname.slice(0, 120)}`);
  return (await r.json()) as T;
}
const hfHeaders = (): Record<string, string> => (config.hfToken ? { authorization: `Bearer ${config.hfToken}` } : {});
// The Civitai key: ~/.mux/civitai.env (CIVITAI_TOKEN=…) if it is there, read on each use so the owner need not restart
// mux; else the environment (mux.env). Never logged.
export function civitaiToken(): string | undefined {
  try {
    const m = /^CIVITAI_TOKEN=["']?([^"'\s]+)/m.exec(readFileSync(join(config.home, "civitai.env"), "utf8"));
    if (m) return m[1];
  } catch { /* no file */ }
  return process.env.CIVITAI_TOKEN || undefined;
}
const civitaiHeaders = (): Record<string, string> => { const t = civitaiToken(); return t ? { authorization: `Bearer ${t}` } : {}; };

/** What a URL names, from the source's own API: the file to fetch, a pinned revision, and the words the refusals read. */
export async function resolveSource(url: string, f: AddFields): Promise<Source> {
  let u: URL;
  try { u = new URL(url); } catch { throw new MuxError(400, "invalid_request", "url is not a URL"); }
  if (u.protocol !== "https:") throw new MuxError(400, "source_refused", "only https URLs");
  const host = u.hostname.replace(/^www\./, "");
  if (!START_HOSTS.includes(host) || u.port || u.username || u.password) throw new MuxError(400, "source_refused", "LoRAs come only from huggingface.co or civitai.com (or an upload)");
  if (host === "huggingface.co") {
    // org/repo/resolve|blob/<rev>/<path>, or org/repo with `file` (and `revision`) beside it
    const m = /^\/([\w.-]+)\/([\w.-]+)(?:\/(?:resolve|blob)\/([^/]+)\/(.+))?\/?$/.exec(u.pathname);
    if (!m || ["api", "datasets", "spaces"].includes(m[1])) throw new MuxError(400, "invalid_request", "a Hugging Face model file: https://huggingface.co/<org>/<repo>/resolve/<revision>/<file>.safetensors, or the repo with `file`");
    const repo = `${m[1]}/${m[2]}`;
    const file = m[4] ? decodeURIComponent(m[4]) : f.file;
    if (!file) throw new MuxError(400, "invalid_request", "name the file in the repo: `file`");
    if (!/\.safetensors$/i.test(file) || file.includes("..")) throw refuse("not_safetensors", "only .safetensors files are taken");
    const rev = m[3] ? decodeURIComponent(m[3]) : f.revision || "main";
    const info = await getJson<{ sha?: string; tags?: string[]; gated?: unknown; cardData?: { license?: string; license_name?: string; tags?: string[] }; author?: string; siblings?: { rfilename: string; lfs?: { sha256?: string } }[] }>(
      `https://huggingface.co/api/models/${repo}/revision/${encodeURIComponent(rev)}?blobs=true`, hfHeaders());
    const sha = info.sha ?? rev;
    const sib = info.siblings?.find((s) => s.rfilename === file);
    if (info.siblings && !sib) throw new MuxError(400, "fetch_failed", `${repo} has no ${file} at ${rev}`);
    const tags = [...(info.tags ?? []), ...(info.cardData?.tags ?? [])];
    return {
      site: "huggingface.co", download: `https://huggingface.co/${repo}/resolve/${sha}/${file.split("/").map(encodeURIComponent).join("/")}`,
      texts: [repo, file, ...tags], flags: { nsfw: tags.includes("not-for-all-audiences") },
      licence: info.cardData?.license_name ?? info.cardData?.license, credit: `${info.author ?? m[1]} (huggingface.co/${repo})`, revision: sha,
      name: file.split("/").pop()!.replace(/\.safetensors$/i, ""), expectSha: sib?.lfs?.sha256, filename: file,
    };
  }
  // Civitai: /api/download/models/<versionId>, or /models/<modelId>?modelVersionId=<versionId>
  const v = /^\/api\/download\/models\/(\d+)/.exec(u.pathname)?.[1] ?? u.searchParams.get("modelVersionId");
  if (!v || !/^\d+$/.test(v)) throw new MuxError(400, "invalid_request", "a Civitai model version: https://civitai.com/api/download/models/<versionId>, or a model page with ?modelVersionId=");
  const ver = await getJson<{ id: number; name?: string; modelId: number; baseModel?: string; trainedWords?: string[]; nsfwLevel?: number;
    model?: { name?: string; type?: string; nsfw?: boolean; poi?: boolean }; files?: { name: string; primary?: boolean; type?: string; hashes?: { SHA256?: string }; metadata?: { format?: string } }[] }>(
    `https://civitai.com/api/v1/model-versions/${v}`, civitaiHeaders());
  let model: { name?: string; tags?: string[]; nsfw?: boolean; poi?: boolean; creator?: { username?: string }; allowCommercialUse?: unknown; allowDerivatives?: boolean; allowNoCredit?: boolean } = {};
  try { model = await getJson(`https://civitai.com/api/v1/models/${ver.modelId}`, civitaiHeaders()); } catch {
    // The model's flags (a real person, adult) are what the refusals need: without them, nothing is fetched
    throw refuse("refused_content", "Civitai's model data could not be read, so its likeness and adult flags could not be checked");
  }
  const file = ver.files?.find((x) => x.primary && /\.safetensors$/i.test(x.name)) ?? ver.files?.find((x) => /\.safetensors$/i.test(x.name));
  if (!file) throw refuse("not_safetensors", "this Civitai version has no .safetensors file");
  if (ver.model?.type && ver.model.type.toLowerCase() !== "lora" && ver.model.type.toLowerCase() !== "locon") throw refuse("family_unsupported", `a Civitai ${ver.model.type}, not a LoRA`);
  return {
    site: "civitai.com", download: `https://civitai.com/api/download/models/${v}?type=Model&format=SafeTensor`,
    texts: [ver.model?.name ?? "", model.name ?? "", ver.name ?? "", file.name, ...(model.tags ?? []), ...(ver.trainedWords ?? [])],
    flags: { poi: !!(ver.model?.poi || model.poi), nsfw: !!(ver.model?.nsfw || model.nsfw || (ver.nsfwLevel ?? 0) >= 4) },
    licence: `Civitai model licence (commercial use: ${JSON.stringify(model.allowCommercialUse ?? "unknown")}; derivatives: ${model.allowDerivatives ?? "unknown"}; credit required: ${model.allowNoCredit === false ? "yes" : model.allowNoCredit === true ? "no" : "unknown"}) — see the model page`,
    credit: `${model.creator?.username ?? "unknown"} (civitai.com/models/${ver.modelId})`, revision: `version ${v}`, name: ver.model?.name ?? model.name,
    expectSha: file.hashes?.SHA256?.toLowerCase(), filename: file.name,
  };
}

/** Stream a download into `dest`, following redirects by hand: https only, each hop on the source's own hosts, ≤ 2.5 GB. */
export async function download(src: Pick<Source, "download" | "site">, dest: string): Promise<{ size: number; sha256: string }> {
  let url = src.download;
  for (let hop = 0; hop < 6; hop++) {
    const u = new URL(url);
    if (u.protocol !== "https:" || !HOP_HOSTS[src.site].test(u.hostname)) throw new MuxError(400, "source_refused", `the download went to ${u.hostname}, outside ${src.site}`);
    // A token goes only to the site it is for, never to a storage host it redirects to
    const headers = u.hostname === "huggingface.co" ? hfHeaders() : u.hostname.replace(/^www\./, "") === "civitai.com" ? civitaiHeaders() : {};
    const r = await fetcher(url, { headers, redirect: "manual", signal: AbortSignal.timeout(3_600_000) });
    if (r.status >= 300 && r.status < 400 && r.headers.get("location")) { url = new URL(r.headers.get("location")!, url).toString(); continue; }
    if (!r.ok || !r.body) throw new MuxError(400, "fetch_failed", `${u.hostname} answered ${r.status}`);
    const len = Number(r.headers.get("content-length"));
    if (Number.isFinite(len) && len > MAX_LORA_BYTES) throw refuse("too_large", `the file is ${(len / 1024 ** 3).toFixed(2)} GB; at most ${CAP}`);
    return await toFile(r.body as unknown as AsyncIterable<Uint8Array>, dest);
  }
  throw new MuxError(400, "fetch_failed", "too many redirects");
}

/** Write a stream to a file, counting and hashing it; past 2.5 GB it stops and the file goes. */
export async function toFile(body: AsyncIterable<Uint8Array>, dest: string, limit = MAX_LORA_BYTES): Promise<{ size: number; sha256: string }> {
  const hash = createHash("sha256");
  const out = createWriteStream(dest);
  let size = 0;
  try {
    for await (const chunk of body) {
      size += chunk.length;
      if (size > limit) throw refuse("too_large", `the file is over ${CAP}`);
      hash.update(chunk);
      if (!out.write(chunk)) await new Promise<void>((r) => out.once("drain", () => r()));
    }
    await new Promise<void>((res, rej) => out.end((e?: Error | null) => (e ? rej(e) : res())));
  } catch (e) {
    out.destroy();
    rmSync(dest, { force: true });
    throw e;
  }
  return { size, sha256: hash.digest("hex") };
}

const fetching = new Map<string, Promise<void>>();
/** POST with a URL: checks what it can at once (host, the source's flags), then 202 while the file comes. */
export async function addFromUrl(c: LoraCaller, url: string, f: AddFields): Promise<{ id: string; status: "fetching" }> {
  const src = await resolveSource(url, f);
  const row = baseRow(c, { ...f, name: f.name || src.name, revision: src.revision }, src.download);
  screen([f.name ?? "", ...words(f.trigger_words), ...src.texts], src.flags, { allowAdult: !!row.adult });
  row.licence ||= (src.licence ?? "").slice(0, 2000);
  row.credit ||= (src.credit ?? "").slice(0, 500);
  insert(row);
  mkdirSync(join(loraDir(), "tmp"), { recursive: true });
  const tmp = join(loraDir(), "tmp", `${row.id}.${randomBytes(4).toString("hex")}.part`);
  const job = (async () => {
    try {
      const got = await download(src, tmp);
      const ready = admit(tmp, got.size, got.sha256, row, src.texts, src.flags, f.sha256 ?? src.expectSha);
      insert(ready);
      event("info", "loras", `${ready.id} (${ready.family}) fetched from ${src.site} for ${c.shownAs}, ${(got.size / 1024 ** 2).toFixed(0)} MB`);
    } catch (e) {
      rmSync(tmp, { force: true });
      const err = e instanceof MuxError ? `${e.type}: ${e.message}` : (e as Error).message;
      insert({ ...row, status: "failed", error: err.slice(0, 500) });
    } finally { fetching.delete(row.id); }
  })();
  fetching.set(row.id, job);
  return { id: row.id, status: "fetching" };
}
/** Tests wait for a fetch. */
export const fetched = (id: string) => fetching.get(id) ?? Promise.resolve();

// ── Using LoRAs on a request ────────────────────────────────────────────────────────────────────────────────────

export interface LoraUse { id: string; scale?: number }
export interface LoraResolved { id: string; scale: number; sha256: string; path: string; adult?: true }

/** The `loras` field: null when absent; otherwise at most 3 of {id, scale 0–2}. A JSON string (a multipart form) is read. */
export function parseLoraField(v: unknown): LoraUse[] | null {
  if (v === undefined || v === null || v === "") return null;
  if (typeof v === "string") { try { v = JSON.parse(v); } catch { throw new MuxError(400, "invalid_request", "loras must be a JSON array of {id, scale}"); } }
  if (!Array.isArray(v)) throw new MuxError(400, "invalid_request", "loras must be an array of {id, scale}");
  if (v.length > MAX_LORAS) throw new MuxError(400, "invalid_request", `at most ${MAX_LORAS} LoRAs on one request`);
  return v.map((x, i) => {
    const o = x as { id?: unknown; scale?: unknown };
    if (!o || typeof o !== "object" || typeof o.id !== "string" || !o.id.trim()) throw new MuxError(400, "invalid_request", `loras[${i}].id is required`);
    return { id: o.id.trim(), ...(o.scale === undefined || o.scale === null ? {} : { scale: checkScale(o.scale, `loras[${i}].scale`) }) };
  });
}

/** Which LoRA family a model takes: `caps.lora_family`, else from its name (flux2-klein-4b…, flux3-image-klein…, ltx-2.3…). */
export function modelLoraFamily(m: Pick<Model, "id" | "upstream_model" | "caps">): LoraFamily | null {
  const c = (m.caps as { lora_family?: unknown } | null)?.lora_family;
  if (typeof c === "string" && c in LORA_FAMILIES) return c as LoraFamily;
  const n = (m.upstream_model || m.id).replace(/^.*\//, "").toLowerCase();
  if (/^flux2-klein-4b/.test(n)) return "flux2";
  if (/^flux2-klein-9b/.test(n)) return "flux2-9b";
  if (/^flux3-image-klein/.test(n)) return "flux3";
  if (/^ltx-2\.3/.test(n)) return "ltx2";
  if (/^wan2\.2-a14b/.test(n)) return "wan22";
  if (/^hunyuanvideo-1\.5/.test(n)) return "hunyuan15";
  return null;
}

// The SHA-256 is checked before a file is used, once per (size, mtime) of the file: a changed file is hashed again.
const verified = new Map<string, string>();
const stamp = (path: string, sha: string) => { const s = statSync(path); return `${s.size}:${s.mtimeMs}:${sha}`; };
async function hashFile(path: string): Promise<string> {
  const h = createHash("sha256");
  for await (const chunk of createReadStream(path) as Readable) h.update(chunk as Buffer);
  return h.digest("hex");
}
async function checkFile(r: Row): Promise<string> {
  const p = loraPath(r.family, r.id);
  if (!existsSync(p)) throw new MuxError(500, "lora_missing", `${r.id}'s file is gone from the library`);
  if (verified.get(p) === stamp(p, r.sha256)) return p;
  const sha = await hashFile(p);
  if (sha !== r.sha256) throw new MuxError(500, "lora_corrupt", `${r.id}'s file no longer has the SHA-256 it was added with`);
  verified.set(p, stamp(p, r.sha256));
  return p;
}

/** LoRAs held by a running request: not deleted under it. */
const inUse = new Map<string, number>();

export interface LoraPlan<M> {
  candidates: M[];
  /** The value of `loras` for this upstream: ids for a node (it resolves them), files for a model server here. */
  forUpstream(m: M): unknown;
  release(): void;
  /** On a gateway: a node's `lora_family_mismatch` means "try the next model", not "fail". */
  gateway: boolean;
  /** An adult LoRA is on this request (here, on the Mac; a gateway cannot know and says false). */
  adult?: boolean;
}

/**
 * Check a request's LoRAs against the library and the route's models. Here (the Mac): each id must be one this caller
 * may use (else `lora_not_found`), all of one family, and the route's models are narrowed to those of that family (none:
 * `lora_family_mismatch`). On a gateway, which has no library: the route's models are narrowed to the nodes' models that
 * take LoRAs at all, and the node checks the rest.
 */
export async function planLoras<M extends Pick<Model, "id" | "upstream_model" | "caps" | "backend">>(c: LoraCaller, uses: LoraUse[], candidates: M[], routeName: string | null | undefined, prompt?: unknown): Promise<LoraPlan<M>> {
  if (config.role === "gateway") {
    const ok = candidates.filter((m) => m.backend === "node" && modelLoraFamily(m));
    if (!ok.length) throw new MuxError(400, "lora_family_mismatch", `no model on ${routeName ?? "this route"} takes LoRAs (LoRAs run on ${Object.entries(LORA_FAMILIES).map(([, f]) => `${f.routes.join("/")}`).join(", ")})`);
    return { candidates: ok, forUpstream: () => uses, release: () => {}, gateway: true };
  }
  const rows = uses.map((u) => {
    const r = rowOf(u.id);
    if (!r || r.status !== "ready" || !visible(r, c)) throw new MuxError(400, "lora_not_found", `no LoRA ${u.id} for this key${r && r.status !== "ready" && visible(r, c) ? ` (it is ${r.status})` : ""}`);
    return r;
  });
  // A Wan 2.2 LoRA is a file per expert, `<id>-high` and `<id>-low`: asking for one brings its partner, at the same scale
  for (const [i, r] of [...rows.entries()]) {
    const m = r.family === "wan22" ? /^(.*)-(high|low)$/.exec(r.id) : null;
    if (!m) continue;
    const other = rowOf(`${m[1]}-${m[2] === "high" ? "low" : "high"}`);
    if (other && other.status === "ready" && visible(other, c) && !rows.some((x) => x.id === other.id)) { rows.push(other); uses.push({ id: other.id, ...(uses[i].scale === undefined ? {} : { scale: uses[i].scale }) }); }
  }
  // With an adult LoRA, fictional adults only and nothing without consent: the prompt is read for the same words as a LoRA
  if (rows.some((r) => r.adult)) screenAdultPrompt(typeof prompt === "string" ? prompt : "");
  const fams = [...new Set(rows.map((r) => r.family))];
  if (fams.length > 1) throw new MuxError(400, "lora_family_mismatch", `these LoRAs are for different models (${fams.join(", ")}): one request takes one family`);
  const fam = fams[0] as LoraFamily;
  const ok = candidates.filter((m) => modelLoraFamily(m) === fam);
  if (!ok.length) {
    const have = [...new Set(candidates.map((m) => modelLoraFamily(m) ?? m.id))].join(", ");
    throw new MuxError(400, "lora_family_mismatch", `${rows[0].id} is a ${LORA_FAMILIES[fam].name} LoRA (routes ${LORA_FAMILIES[fam].routes.join(", ")}); ${routeName ?? "this route"} runs ${have || "nothing"}`);
  }
  const resolved: LoraResolved[] = [];
  for (const [i, r] of rows.entries()) resolved.push({ id: r.id, scale: uses[i].scale ?? r.default_scale, sha256: r.sha256, path: await checkFile(r), ...(r.adult ? { adult: true as const } : {}) });
  for (const r of rows) inUse.set(r.id, (inUse.get(r.id) ?? 0) + 1);
  let done = false;
  return {
    candidates: ok, gateway: false, adult: rows.some((r) => !!r.adult),
    forUpstream: (m) => (m.backend === "node" ? uses : resolved),
    release: () => { if (done) return; done = true; for (const r of rows) { const n = (inUse.get(r.id) ?? 1) - 1; if (n > 0) inUse.set(r.id, n); else inUse.delete(r.id); } },
  };
}

/** A `lora_*` error from an upstream (a node's mux or a model server), with its type kept. */
export function loraErrorOf(text: string): { type: string; message: string } | null {
  try {
    const e = (JSON.parse(text) as { error?: { type?: unknown; message?: unknown } }).error;
    if (typeof e?.type === "string" && e.type.startsWith("lora_")) return { type: e.type, message: String(e.message ?? "") };
  } catch { /* not JSON */ }
  return null;
}

// ── Built-ins: Lightricks' camera LoRAs for video-hq ─────────────────────────────────────────────────────────────

/**
 * The built-in camera LoRAs (contract ids). Lightricks has published camera-control LoRAs for LTX-2 19B only; the owner
 * said on 2026-12-23 "Yes try the LTX-2 camera LoRAs": they run on LTX-2.3 as a trial (same tensor names and shapes,
 * another base model). Pinned to a commit, checked by SHA-256 (the Hub's LFS hash, read 2026-12-23). docs/loras.md.
 */
const LTX2_19B_NOTE = "Trained by Lightricks for LTX-2 19B, not LTX-2.3: served on video-hq (LTX-2.3) as a trial (owner, 2026-12-23). Its tensors fit LTX-2.3; how well the move comes through is being judged. Prompt the destination of the move.";
const CAMERA: [string, string, string, string, number][] = [
  ["dolly-in", "Dolly-In", "da9310669a50dd6224149eab903e0ce586936fc4", "0da937d528ea619c95859ad0c5cab012c7213fe058b7cb289e2a513ec351f237", 327309208],
  ["dolly-out", "Dolly-Out", "5e5fba47ca3c7aa7e8058490cfdbe3b67a115049", "554c30e64fa57b6c98e059f1b3ccabc50ad85195aab0911aed317b714f8d644d", 327309208],
  ["dolly-left", "Dolly-Left", "9259da7cb8283cf416eb8f79df55a434b0f9618b", "fdd28ee1a53e5413d74b90064c7ec0fe98b78457b5da06c0c9c4ea5810d1f5f6", 327309208],
  ["dolly-right", "Dolly-Right", "4494707e3b7f67fc574792b09aeb0a26a372823e", "ee1a3a34dc21c6b61a4c5775756dd0fab8700e06dd35658c852c0127202aa5dd", 327309208],
  ["jib-up", "Jib-Up", "e3d0e1565a6cc8a02424868edc935411013ae5ce", "c4e8bd628238caf20079515ba2bce5770fa1108e6ed8c1d403a3179a68dce77f", 2214978664],
  ["jib-down", "Jib-Down", "65341c5c5e3722e73a413ddadde71b0202ed785f", "5a2f72b231841f998a46b949271fa0bcec21012d4238a53e7eb4762bc828bee3", 2214978664],
  ["static", "Static", "502972f4be629c6067a5f520371fa893c8756a56", "6b79aad7ecdd60aef07f39177d1ac225a6608806086af94848436fec432e2d0d", 2214978664],
];
export const BUILTIN_SETS = ["ltx-camera", "wan-adult", "hunyuan-adult", "ltx-adult", "klein-adult"] as const;
export interface Builtin { set: typeof BUILTIN_SETS[number]; id: string; name: string; kind: LoraKind; size: number; url: string; revision: string; sha256: string; licence: string; credit: string; notes: string; adult?: boolean; trigger_words?: string[]; default_scale?: number; tenants?: string[] }
export const BUILTIN_LORAS: Builtin[] = CAMERA.map(([move, Repo, rev, sha256, size]) => {
  const repo = `Lightricks/LTX-2-19b-LoRA-Camera-Control-${Repo}`;
  return {
    set: "ltx-camera" as const, id: `ltx-camera-${move}`, name: `Camera: ${move.replace("-", " ")} (LTX-2 19B, trial on LTX-2.3)`, kind: "camera" as const, size,
    url: `https://huggingface.co/${repo}/resolve/${rev}/ltx-2-19b-lora-camera-control-${move}.safetensors`, revision: rev, sha256,
    licence: "LTX-2 Community License Agreement (2026-01-05; github.com/Lightricks/LTX-2/blob/main/LICENSE-2): free under USD 10M annual revenue, Attachment A use restrictions, keep AI disclosures",
    credit: `Lightricks (huggingface.co/${repo})`, notes: LTX2_19B_NOTE,
  };
});

/**
 * The adult Wan 2.2 A14B LoRAs (owner, 2026-12-25: "ADD these Wan and Hunyuan have community adult add-ons"), each a
 * high/low pair, chosen and read on 2026-12-25 by the rules in docs/video-wan.md (general adult content of fictional
 * adults; nothing trained on a real person, nothing minor-coded, no non-consent; why each passed is written there).
 * Pinned by SHA-256 (the Hub's LFS hash; Civitai's own SHA256). Seen only by tenants with "+adult-loras".
 */
const CUBEY = "lopi999/Wan2.2-I2V_General-NSFW-LoRA";
const CUBEY_REV = "9fe7b18187b02e4bd403f353e5aeea130b471111";
const CUBEY_LICENCE = "Hugging Face mirror: MIT (its card). Original on Civitai (civitai.com/models/1307155) by CubeyAI: derivatives allowed, credit not required, commercial use: rent on Civitai only. Adult content: fictional adults only.";
const DREAM_LICENCE = "Civitai model licence (civitai.com/models/1811313) by c0ur4ge and ERA5ER (DR34MSC4PE): derivatives not allowed (we publish none), credit not required, commercial use: rent on Civitai only. Adult content: fictional adults only.";
BUILTIN_LORAS.push(
  ...(["high", "low"] as const).map((e) => ({
    set: "wan-adult" as const, id: `wan-general-nsfw-${e}`, name: `Wan 2.2 General NSFW v0.08a (${e}-noise expert)`, kind: "style" as const, size: 613516752,
    url: `https://huggingface.co/${CUBEY}/resolve/${CUBEY_REV}/NSFW-22-${e === "high" ? "H" : "L"}-e8.safetensors`, revision: CUBEY_REV,
    sha256: e === "high" ? "34e2144d3cd65360f97d09ccbe03e1c39a096df6c9234af5fe3899d1b63cda39" : "d6b783742f4d5fd63a0223ae1d5bf64fc995a6b408480ac2a00528ae0d4146db",
    licence: CUBEY_LICENCE, credit: `CubeyAI (civitai.com/models/1307155), mirrored by lopi999 (huggingface.co/${CUBEY})`, adult: true,
    trigger_words: ["nsfwsks"], default_scale: 0.9,
    notes: "Trained on Wan 2.2 I2V-A14B (its creator: 'experimental', 'can be loaded as T2V or I2V'); on T2V a trial. Its pair is added by mux. Describe the scene plainly; strength 0.9.",
  })),
  ...(["high", "low"] as const).map((e) => ({
    set: "wan-adult" as const, id: `wan-dr34ml4y-${e}`, name: `DR34ML4Y All-In-One NSFW v2 (Wan 2.2 I2V, ${e}-noise expert)`, kind: "style" as const, size: 307 * 1024 ** 2,
    url: `https://civitai.com/api/download/models/${e === "high" ? "2553151" : "2553271"}`, revision: `version ${e === "high" ? "2553151" : "2553271"}`,
    sha256: e === "high" ? "d9931756c202bd8d4946c0d163c1269231a6352b51bb4235f6a19894c9ad8c68" : "066ee4bfafb685c85f08174c8283cd11bc6d36f4845347f20d633ab44581601f",
    licence: DREAM_LICENCE, credit: "c0ur4ge and ERA5ER (DR34MSC4PE), civitai.com/models/1811313", adult: true,
    trigger_words: ["m15510n4ry", "bl0wj0b", "d0ubl3_bj", "d0gg1e", "c0wg1rl"], default_scale: 1,
    notes: "Trained on Wan 2.2 I2V-A14B; on T2V a trial. Civitai asks for a key to download: CIVITAI_TOKEN in ~/.mux/civitai.env (or mux.env). Its pair is added by mux. Name the position with its trigger word.",
  })),
);

/**
 * Community adult LoRAs for HunyuanVideo 1.5 (owner, 2026-12-25), read and chosen on 2026-12-25 (docs/video-hunyuan.md,
 * "Adult LoRAs": why each passed): MrReclusive666's "HyV 1.5" set on Civitai, trained on 1.5 720p T2V, general adult
 * anatomy and motion for invented adults (poi: false, minor: false; tags and trained words read; no non-consent theme).
 * Pinned to a Civitai version and its SHA-256. Civitai asks for a key: civitaiToken().
 */
const HV15_LICENCE = "Civitai model licence (MrReclusive666): commercial use Image, RentCivit, Rent, Sell, SellMerge; derivatives allowed; no credit required (credited anyway); used with HunyuanVideo 1.5's Tencent Hunyuan Community License (docs/video-hunyuan.md). Adult content: fictional adults only.";
const HV15_NOTE = "Community adult LoRA (v0.5, work in progress) trained on HunyuanVideo 1.5 720p T2V; its author says it works poorly on the distilled models and wants CFG >= 2 and >= 24 steps: size 1280x720, guidance_scale >= 2. Recommended strength 0.25 each. Fictional adults only.";
BUILTIN_LORAS.push(...([
  ["hv15-nsfw-core", "HyV 1.5 NSFW Core v0.5", 2525374, "519da4d4c247e28b28e174f18d5b0a0d2e6a63699e70faf167f5f8af239ac2e2", 2243295, 837],
  ["hv15-nsfw-refiner", "HyV 1.5 NSFW Refiner v0.5", 2525402, "cf955c68ac8442dbda6063c2a86b1725f79d04697597560f225f3df933af38af", 2243295, 419],
  ["hv15-male-anatomy", "HyV 1.5 Male Enhancement v0.5", 2481792, "e1d1dba0d63b5cfc80d39dcbac94185932e188dca934d46b53338488fb7a2caf", 2204203, 419],
] as const).map(([id, name, v, sha256, model, mb]) => ({
  set: "hunyuan-adult" as const, id, name, kind: "style" as const, size: mb * 1024 ** 2, url: `https://civitai.com/api/download/models/${v}`, revision: `version ${v}`, sha256,
  licence: HV15_LICENCE, credit: `MrReclusive666 (civitai.com/models/${model}, version ${v})`, adult: true, default_scale: 0.25, notes: HV15_NOTE,
})));
/**
 * DR34ML4Y's LTX-2.3 version (owner, 2026-12-25: adult LoRAs on LTX too, "We don't care we are in development mode",
 * although Lightricks' Acceptable Use Policy bars sexually explicit output: docs/video-hq.md; raise it again before any
 * public or paid use). Civitai model 1811313, version 3082662 "DR34ML4Y_LT3X_v3" (base model LTXV 2.3), SHA-256 Civitai's.
 */
BUILTIN_LORAS.push({
  set: "ltx-adult", id: "ltx-dr34ml4y", name: "DR34ML4Y All-In-One NSFW v3 (LTX-2.3)", kind: "style", size: 1940553800,
  url: "https://civitai.com/api/download/models/3082662", revision: "version 3082662", sha256: "79aa47aafc9079dfac59bf1ddef722bc1878f775e19887e67c534d7615347efc",
  licence: DREAM_LICENCE + " Used with LTX-2.3's LTX-2 Community License, whose Acceptable Use Policy bars sexually explicit output: the owner's development-mode decision, docs/video-hq.md.",
  credit: "c0ur4ge and ERA5ER (DR34MSC4PE), civitai.com/models/1811313 (version 3082662)", adult: true,
  trigger_words: ["m15510n4ry", "bl0wj0b", "d0ubl3_bj", "d0gg1e", "c0wg1rl", "r3v3rs3_c0wg1rl"], default_scale: 1,
  notes: "LTX-2.3 adult LoRA (v3; its makers: fine-tuning continues). Name the position with its trigger word. Fictional adults only. Lightricks' AUP bars sexually explicit output: development use by the owner's decision (2026-12-25).",
});

/**
 * Adult LoRAs for FLUX.2 [klein] 4B (owner, 2026-12-27: "an adult LoRA for klein, run alongside her own LoRA"), read and
 * chosen on 2026-12-27 (docs/adult-loras.md: the candidates, why these, their licences). Both are trained for klein 4B
 * itself (a 9B or [dev] LoRA does not load on 4B; Party Time's header says ss_base_model_version flux2_klein_4b, 5 double
 * and 20 single blocks, 3072 wide). General female nudity and anatomy of invented adults: Civitai poi false, minor false,
 * no person, no "young" styling. Shared to the tenant `owner` only (KLEIN_ADULT_TENANTS), and that tenant must also
 * name +adult-loras: no other tenant, Thread included, sees them; the Railway gateway never sends the adult header on
 * an image route. Pinned to a Civitai version and its SHA-256; Civitai asks for a key: civitaiToken().
 */
export const KLEIN_ADULT_TENANTS = ["owner"];
BUILTIN_LORAS.push({
  set: "klein-adult", id: "klein-party-time", name: "Party Time v2.1 — female nudity (FLUX.2 klein 4B)", kind: "style", size: 369644360,
  url: "https://civitai.com/api/download/models/3373883", revision: "version 3373883", sha256: "3a281e338b72e5219d6ffcea6ca8700d436ecb83abbd9c1124814a622f68fa51",
  licence: "Civitai model licence (civitai.com/models/2458332) by whoforscuba: commercial use Image, RentCivit, Rent, Sell, SellMerge; derivatives allowed; credit not required (credited anyway); other licence allowed. Used with FLUX.2 klein 4B (Apache-2.0). Adult content: fictional adults only.",
  credit: "whoforscuba (civitai.com/models/2458332, version 3373883)", adult: true, default_scale: 0.8, tenants: KLEIN_ADULT_TENANTS,
  notes: "Trained on klein 4B base with ai-toolkit (rank 128), works on the distilled klein 4B. No trigger word: say nude / naked / topless in plain words. Its author: strength 0.7-1.0 on klein 4B; at 1.0 it can make side characters nude or show through thin clothes, so 0.8 is the default. Female nudity (soft male anatomy only). Fictional adults only; the AI label is burned in.",
}, {
  set: "klein-adult", id: "klein-nsfw-fixes", name: "Klein Fixes (NSFW) 4B — female anatomy", kind: "style", size: 184832184,
  url: "https://civitai.com/api/download/models/2802658", revision: "version 2802658", sha256: "fd8b9455ad344ed6c8017dbc9eefd34a4851a33e7bbb0c8d2d9a4c3632ba0320",
  licence: "Civitai model licence (civitai.com/models/2482439) by Felldude: commercial use Image, RentCivit; derivatives not allowed (we publish none); credit not required (credited anyway). Used with FLUX.2 klein 4B (Apache-2.0). Adult content: fictional adults only.",
  credit: "Felldude (civitai.com/models/2482439, version 2802658)", adult: true, default_scale: 0.6, tenants: KLEIN_ADULT_TENANTS,
  trigger_words: ["breast size", "breast shape", "vulva", "anus"],
  notes: "An anatomy fixer for klein 4B (breast size and shape, vulva, pubic hair): stack it under Party Time at 0.4-0.7 when anatomy comes out wrong. Fictional adults only; the AI label is burned in.",
});

/** Fetch every built-in of a set that is not here at its pinned hash (admin); answers which were started and which are ready. */
export async function installBuiltins(set: Builtin["set"] = "ltx-camera"): Promise<{ id: string; status: string }[]> {
  if (!(BUILTIN_SETS as readonly string[]).includes(set)) throw new MuxError(400, "invalid_request", `set must be one of ${BUILTIN_SETS.join(", ")}`);
  const out: { id: string; status: string }[] = [];
  for (const b of BUILTIN_LORAS.filter((x) => x.set === set)) {
    if (b.url.startsWith("https://civitai.com/") && !civitaiToken()) { out.push({ id: b.id, status: "needs_civitai_token" }); continue; }
    const r = rowOf(b.id);
    if (r && r.status === "ready" && r.sha256 === b.sha256 && existsSync(loraPath(r.family, r.id))) { out.push({ id: b.id, status: "ready" }); continue; }
    if (r?.status === "fetching" && fetching.has(b.id)) { out.push({ id: b.id, status: "fetching" }); continue; }
    const got = await addFromUrl(ADMIN_CALLER, b.url, { id: b.id, name: b.name, kind: b.kind, sha256: b.sha256, licence: b.licence, credit: b.credit, notes: b.notes, revision: b.revision,
      ...(b.adult ? { adult: true } : {}), ...(b.tenants ? { tenants: b.tenants } : {}), ...(b.trigger_words ? { trigger_words: b.trigger_words } : {}), ...(b.default_scale !== undefined ? { default_scale: b.default_scale } : {}) });
    out.push({ id: got.id, status: got.status });
  }
  return out;
}
