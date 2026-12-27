import { homedir } from "node:os";
import { join } from "node:path";
import { mkdirSync } from "node:fs";

const env = process.env;
const home = env.MUX_HOME ?? join(homedir(), ".mux");

export const config = {
  home,
  /** all: gateway and models on this machine; gateway: routes only (Railway), no model processes; node: a provider for gateways. */
  role: (env.MUX_ROLE ?? "all") as "all" | "gateway" | "node",
  /** How this mux names itself to the nodes it joins. */
  name: env.MUX_NAME ?? env.RAILWAY_SERVICE_NAME ?? "local",
  port: Number(env.MUX_PORT ?? env.PORT ?? 7070),
  host: env.MUX_HOST ?? "0.0.0.0",
  /** The dashboard's bearer token. install.sh writes one into ~/.mux/mux.env; dev falls back to "dev". */
  adminToken: env.MUX_ADMIN_TOKEN ?? "dev",
  /**
   * A token that may only report presence (POST /api/admin/presence/signals): the session helper on a Windows PC runs
   * as the person at it, who should not hold the node's admin token. Unset: only the admin token reports.
   */
  presenceToken: env.MUX_PRESENCE_TOKEN ?? "",
  /** GBrain as mux's brain (gbrain.ts): its token turns it on; mux runs `gbrain serve --http` on this port. */
  gbrainToken: env.MUX_GBRAIN_TOKEN ?? "",
  gbrainBin: env.MUX_GBRAIN_BIN ?? join(homedir(), ".bun/bin/gbrain"),
  gbrainPort: Number(env.MUX_GBRAIN_PORT ?? 3131),
  /** KEY=value lines for GBrain's processes: where mux is, and GBrain's mux key (embed, rerank and chat through mux). */
  gbrainEnvFile: env.MUX_GBRAIN_ENV ?? join(homedir(), ".gbrain/mux.env"),
  dbPath: env.MUX_DB ?? join(home, "mux.db"),
  modelsDir: env.MUX_MODELS_DIR ?? join(home, "models"),
  logsDir: join(home, "logs"),
  webDir: env.MUX_WEB_DIR ?? new URL("../../web/dist", import.meta.url).pathname,
  llamaServer: env.MUX_LLAMA_SERVER ?? "/opt/homebrew/bin/llama-server",
  /** A python with mlx-lm installed; MLX models are offered only when it exists. */
  mlxPython: env.MUX_MLX_PYTHON ?? join(home, "mlx-venv/bin/python"),
  /** Ports mux hands its own model servers; all bound to 127.0.0.1. */
  portRange: [Number(env.MUX_PORT_MIN ?? 8200), Number(env.MUX_PORT_MAX ?? 8299)] as const,
  /** Where already-downloaded GGUFs may be found and imported (symlinked, never copied). */
  scanDirs: (env.MUX_SCAN_DIRS ?? [join(homedir(), ".nexus/models/hf/hub"), join(homedir(), ".cache/huggingface/hub"), join(homedir(), ".cache/llama.cpp"), join(homedir(), ".lmstudio/models")].join(":")).split(":"),
  hfToken: env.HF_TOKEN ?? "",
  /** The SearXNG beside mux (Railway's private network): /v1/search asks it; unset, search answers 503. */
  searxngUrl: env.MUX_SEARXNG_URL ?? "",
};

/** Defaults for settings the dashboard can change; stored rows in `settings` win. */
export const defaultSettings = {
  memoryBudgetGb: Number(env.MUX_MEMORY_BUDGET_GB ?? 48),
  /** Free memory the Mac keeps for everything else; a load that would go below it is refused. */
  memoryHeadroomGb: 10,
  diskReserveGb: 25,
  /** GB the external drive keeps free: a folder goes out only if the drive has its size and this left (2026-12-26: the
   *  drive was at 96 GB free with 160 GB of idle folders queued to go out while Wan 2.2 converted on it). */
  coldDriveReserveGb: 30,
  /**
   * Catalog ids the owner removed: the autopilot never downloads them again (LFM2.5 24B came back on 2026-12-16, eight
   * days after the owner had it deleted, because nothing remembered that). Removing a model adds its catalog id; to let
   * the autopilot have one again, take it out with PATCH /settings. A download asked for by hand is not stopped.
   */
  retiredCatalog: [] as string[],
  /** Idle minutes before a model is unloaded, unless its keep_alive_min says otherwise (owner, 2026-12-19: 10 min for every model but the pinned planner). */
  keepAliveMin: 10,
  maxLoaded: 4,
  /**
   * The memory governor (runtime/governor.ts, docs/memory.md), over the llama-servers mux runs and the Python model
   * servers beside it. "observe": the model servers are only watched (what it would unload is logged); "idle": they are
   * also unloaded past their idle time, in-process (POST /admin/unload), never busy, never pinned; "swap": besides, an
   * idle model server may be unloaded to make room for another model, least recently used first. The llama-servers are
   * unloaded for idleness and for room in every mode, as before, under the same rules.
   */
  governorMode: "idle" as "observe" | "idle" | "swap",
  /**
   * Cold storage (storage.ts, docs/cold-storage.md): model folders nobody has asked for in `coldAfterH` hours go to this
   * folder on the external drive and come back when a model of theirs is asked for. Below `coldMinFreeGb` free on the
   * internal disk, folders idle `coldPressureIdleH` hours go too. A move in expected to take `coldWaitInlineS` or less is
   * waited for; a longer one answers 503 model_moving_in with Retry-After and a status URL. `coldKeepInternal`: model
   * ids never sent out (pinned models never are either).
   */
  coldStorageDir: env.MUX_COLD_DIR ?? "/Volumes/PortableSSD/mux-cold",
  coldStorageAuto: true,
  /** Owner, 2026-12-25: "All models that are not in use reside on the external drive": out after an hour unused. */
  coldAfterH: 1,
  coldMinFreeGb: 100,
  coldPressureIdleH: 24,
  coldWaitInlineS: 20,
  coldKeepInternal: [] as string[],
  /** A model hot for less than this is never unloaded to make room (no thrash). */
  governorMinHotSec: 120,
  /** A model loaded this often in the last hour is kept hot rather than unloaded again (0: no limit). */
  governorMaxLoadsPerHour: 6,
  /** A model server's idle time when its model sets no keep_alive_min (their own *_IDLE_MIN stays as a backstop). */
  governorServiceIdleMin: 10,
  /**
   * What counts as free memory when making room: "macos" (memory_pressure's figure, as mux has always used) or "pages"
   * (only what needs no compressing or swapping first: runtime/system.ts pagesAvailGb). With swap 90% full or more,
   * the margin kept free doubles in either.
   */
  governorMeter: "macos" as "macos" | "pages",
  /**
   * Video yield (runtime/videoYield.ts, docs/memory.md; owner, 2026-12-26): a video job on this Mac that needs at least
   * `videoYieldMinGb` and does not fit beside these models (as they are, or loaded back by a chat request) switches them
   * off and unloads them first (pinned or not, never with a request in flight, never one the owner switched off), and
   * switches them back on and loads them again when the job ends or fails. Their routes use their next candidate
   * meanwhile. `videoYieldDrainS`: how long a model's requests in flight are waited for (none new start); past it the
   * model is kept, unless `videoYieldForce` (owner, 2026-12-27: "Yes, Qwen gives way"): then it is unloaded anyway and
   * the requests still running on it end with an error (their callers retry or take the route's next model).
   * `videoYieldWaitS`: how long the freed memory is waited for before the job goes on. A hold lasts at
   * most `videoYieldMaxMin`. [] turns it off.
   */
  videoYieldModels: ["qwen3.6-35b-a3b"] as string[],
  videoYieldMinGb: 40,
  videoYieldDrainS: 60,
  videoYieldForce: true,
  videoYieldWaitS: 30,
  videoYieldMaxMin: 180,
  retentionDays: 90,
  /** Unload idle models when macOS reports memory pressure (warn or critical). */
  pressureGuard: true,
  /** Keep request/response bodies (truncated) for every request, not only failed ones. */
  logBodies: false,
  /** The route or model the dashboard's assistant thinks with. */
  assistantModel: "auto",
  /** The healer repairs what it finds: restarts, reloads, unloads, prunes, re-joins. */
  selfHeal: true,
  /** What the healer cannot fix goes to the doctor (the assistant, headless), who may make safe changes itself. */
  selfHealAi: true,
  /**
   * When this machine takes work (see presence.ts): "available" — always, as a server does; "away-only" — only while
   * nobody is at it (someone there: only what is already loaded, one at a time); "off" — out of the cluster.
   */
  presenceMode: (env.MUX_PRESENCE_MODE ?? "available") as "available" | "away-only" | "off",
  /** "I'm using this Mac": polite until turned off, or until nobody has been at the machine for 30 minutes. */
  presenceUsing: false,
  /** always-on | desktop | laptop, or auto: a laptop if it has a battery, else always-on when available, else a desktop. */
  nodeClass: "auto" as "auto" | "always-on" | "desktop" | "laptop",
  /** On a gateway: the node whose brain mux uses (its GBrain), so mux has one brain wherever it is asked. "" = the first online node. */
  brainNode: "",
  /** mux runs experiments itself: picks challengers from what it measures and the catalog, splits live traffic, promotes winners (experiments.ts). */
  autoExperiments: true,
  /**
   * Free tiers as a rescue: when every model of a route fails or is out (a node down, all busy), free cloud models of
   * the same kind answer, last — inside the tenant's data border, within their quotas, and only from providers that do
   * not train on free-tier prompts unless freeRescueTraining allows those too.
   */
  freeRescue: false, // owner, 2026-12-27: no cloud fallbacks ("everything hosted on mux"); deploy/no-cloud.sh
  freeRescueTraining: false,
  /**
   * Intent routing on "auto" routes: the model that reads a conversation and picks the route for it (Arch-Router):
   * "arch-router" on the Mac, "mac-studio/arch-router" on a gateway; "" leaves it to the auto route's own scoring.
   */
  intentRouterModel: "",
  /** The page reader (/v1/read): how many reads one tenant may have in flight at once, beside its max_parallel. */
  readerParallel: 8,
  /** The page reader's render mode (/v1/read {render: true}): pages one tenant may render at once, and this machine's browser takes at once. */
  renderParallel: 2,
  /**
   * The tenants that may convert documents (POST /v1/convert), beside their allowed routes: the route is open to these
   * only, even for a tenant whose allowed list is empty (all routes). bloom for business on the gateway, its test tenant
   * on the Mac, and the gateway's own tenant on the Mac (Railway's calls arrive as it). The owner, 19 November 2026.
   */
  convertTenants: ["bloom-for-business", "bloom-design-composer-test", "gateway-railway"] as string[],
  /**
   * The tenants that may open a voice session (WebSocket /v1/realtime, docs/realtime.md): bloom for business on the
   * gateway, its test tenant on the Mac, and the gateway's own tenant on the Mac (Railway's sessions arrive as it).
   * The owner, 27 November 2026: Talking to Bloom, the bloom tenant only at first.
   */
  realtimeTenants: ["bloom-for-business", "bloom-design-composer-test", "gateway-railway"] as string[],
  /** Voice sessions this mux holds at once (each holds a hearing, an LLM stream and speech on the Mac); then 503 realtime_busy. */
  realtimeMaxSessions: 4,
  /** A voice session ends after this many minutes (session.ended reason "time limit"). */
  realtimeMaxMinutes: 30,
  /** The hear sidecar (Silero VAD + Smart Turn v3 + parakeet-mlx, server/realtime/hear_server.py); "" = the energy VAD and whisper only. */
  realtimeHearUrl: "ws://127.0.0.1:8326/hear",
  /** The voice a session speaks with when session.start names none: Kokoro's af_heart (bloom's English voice). */
  realtimeVoice: "af_heart",
  /**
   * What was last measured on this Mac about each voice model (GET /v1/realtime/models, docs/realtime.md "Which voice
   * models"): {id: {date, what, speaks}}. The measure commands write it (deploy/duplex-speaks.mjs --save); an entry here
   * replaces the one written in voices.ts. `speaks: false` keeps a model ready:false with `what` as its why.
   */
  realtimeMeasured: {} as Record<string, { date: string; what: string; speaks: boolean }>,
  /** A duplex turn that has not begun to answer this long after the caller's turn ended is reported (error model_silent). */
  realtimeSilentMs: 8000,
  /**
   * Priority for a person waiting (owner, 27 November 2026: "yes, give Bloom's live answers priority"; server/src/priority.ts,
   * runtime/slots.ts). Off: every local model admits first come, first served (still measured), for before/after numbers.
   * Off by default: a node turns it on (deploy/speed.sh) once its gateway sends x-mux-priority, or the gateway's calls
   * would all arrive here as `normal` and share what is left beside the reserved slot.
   */
  priorityEnabled: false,
  /** Slots of a local model with 2+ slots that only `interactive` requests may take (a person never waits behind a batch). */
  priorityReserveSlots: 1,
  /** A `background` request yields to interactive turns on its model for at most this long, then runs as `normal`. */
  priorityBackgroundMaxWaitMs: 60_000,
  /** A request waiting this long for a slot is refused (503 queue_timeout) and the route's next model is tried. */
  priorityQueueTimeoutMs: 600_000,
  /**
   * How a request without `x-mux-priority` is classed: the first rule whose every given field matches (each a regular
   * expression, whole value; `tag` matches any one of the request's tags), else `normal`. Checked against Bloom's and
   * Record's own code (2026-11-27): Bloom calls as tenant bloom-for-business with `x-mux-agent` naming the part of Bloom
   * (its batch writers and indexers by name); Record calls with `x-mux-agent: record` and `x-mux-tags: record,<purpose>`.
   */
  priorityRules: [
    { endpoint: "realtime\\..*", priority: "interactive" },
    { model: "interactive|(mac-studio/)?interactive", priority: "interactive" },
    { tag: "ci|build|batch|index|background", priority: "background" },
    { agent: "bloom-(note-writer|library-index|library-sorter|site-reader|document-reader|document-pictures|story-near|story-judge|composer-judge|composer-check)(-\\d+)?", priority: "background" },
    { agent: "(bloom-desk-)?research|bloom-research-matrix", priority: "normal" },
    { agent: "record", tag: "live-.*|ask|dictate|delegate", priority: "interactive" },
    { agent: "record", priority: "background" },
    { tenant: "bloom-for-business|bloom-design-composer-test", endpoint: "openai\\.chat|anthropic\\.messages", priority: "interactive" },
  ] as { tenant?: string; endpoint?: string; agent?: string; tag?: string; model?: string; priority: "interactive" | "normal" | "background" }[],
  /** The build keeper pauses CI steps on this Mac while a voice session is open, as it does for Record's live work. */
  pauseCiForVoice: true,
  /** Interactive requests to a local reasoning model ask it not to think (chat_template_kwargs.enable_thinking false), unless the caller says otherwise. */
  interactiveNoThinking: true,
  /** Turn stats (server/src/speed.ts) are kept this many days. */
  speedRetentionDays: 30,
};
export type Settings = typeof defaultSettings;

for (const d of [home, config.modelsDir, config.logsDir, join(config.logsDir, "models")]) mkdirSync(d, { recursive: true });
