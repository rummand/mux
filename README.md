# mux

The model router and control plane for the LLMs our SaaS agents and assistants run on. A SaaS gets a mux API key and
points its OpenAI or Anthropic SDK at mux; mux picks the model — on one of our machines or a paid cloud API — and
records every call.

## Topology

```
SaaS ──► mux gateway (Railway, MUX_ROLE=gateway)       keys · tenants · routing · metering · USD spend · dashboard
             │
             ├─► node: Mac Studio (mux, MUX_ROLE=all) ── llama-server per model (Qwen3.6, bge-m3, Laya, …)
             │      reached over Tailscale Funnel https://lv426.tail134047.ts.net/mux
             ├─► node: any other machine running mux
             └─► cloud: OpenAI · Anthropic · OpenRouter · Groq · Together · Gemini · Mistral · DeepSeek · custom
```

- **Providers** (Providers page): a *node* is a machine running mux; the gateway becomes a tenant on it, syncs its
  models every 15 s as `<node>/<model>` (with what is loaded and its memory), and manages it through its admin API
  (pick the machine at the top of Models, Advisor, Benchmarks or System). A *cloud API* is an OpenAI-compatible base
  URL with a key; its models are added with a price per million tokens.
- **Routes mix them**: e.g. `agent` = `mac-studio/qwen3.6-35b-a3b`, then `openai/gpt-…`. A node that goes offline
  leaves every route until it is back; `auto` prefers loaded local models and uses paid ones when nothing local fits.
- **Spend**: every call records `cost_usd`; tenants can have a monthly USD budget beside their token budget.
- A bare model name (`qwen3.6-35b-a3b`) finds the node model of that name, so callers need not know the node.
- The Mac also answers directly (Nexus keeps its own path via Caddy and the compat ports).

```
SaaS (OpenAI / Anthropic SDK, curl)          Nexus (Railway → Funnel → Caddy :8091)
        │  Bearer mux-sk-…                            │  its old key, its old ports
        ▼                                             ▼
   mux :7070  ──────────────  compat 127.0.0.1:8090 / 8094 / 8099
   ├─ /v1/chat/completions   OpenAI, streaming, tools, images
   ├─ /v1/messages           Anthropic Messages, streaming, tool_use
   ├─ /v1/embeddings  /v1/rerank
   ├─ /v1/audio/transcriptions  /v1/audio/speech   OpenAI audio: Whisper in; out Piper (Danish) and Kokoro (English, af_heart), by voice
   ├─ /v1/realtime           WebSocket: one person's voice conversation (VAD → STT → the chat route → speech, barge-in; duplex trials; opt-in talking face)
   ├─ /v1/realtime/models    which voice models there are: installed, running, ready, and why not (the orb's choice)
   ├─ /v1/images/generations  /v1/images/edits     OpenAI images: FLUX.2 klein 4B (Q4) through mflux, local
   ├─ /v1/videos/generations  /v1/videos/{id}      async video jobs: Wan2.1-VACE-1.3B (depth control), local
   ├─ /v1/depth  /v1/reconstruct  /v1/reconstruct/{id}   measure: Depth Pro; MapAnything (cameras, metric points), local
   ├─ /v1/backdrops  /v1/backdrops/{id}(/panorama|/depth|/dome)   backdrops: HunyuanWorld 1.0 panorama + MoGe-2 dome, local
   ├─ /v1/scenes/renders  /v1/scenes/renders/{id}(/colour|/depth)   scene renders: Thread's set dressed + Blender Cycles, local
   ├─ /v1/systemone          Jev's System One (Laya / Clef / d3 / d1, or hosted Jev)
   ├─ /v1/search  /v1/read   shared services: web search (SearXNG), the page reader (pages, links, files)
   ├─ /v1/convert            documents to PDF: LibreOffice headless on the Mac, its network denied by the OS
   ├─ /v1/faces/compare  /v1/faces/analyze   faces vs a reference (ArcFace + AdaFace cosine, per-feature shape) and apparent age, opt-in (docs/faces.md)
   ├─ keys · tenants · RPM/TPM · monthly budgets · max parallel
   ├─ router: routes (auto · fast · agent · smart · code · multilingual · vision · embed · rerank · systemone),
   │          fallbacks, cooldowns, context/vision pre-checks, forced-tool guard
   ├─ runtime: one llama-server per model on 127.0.0.1:82xx, loaded on demand, idle-unloaded,
   │           memory budget + macOS pressure guard, pinned models kept warm
   ├─ Hugging Face downloads (resumable), local GGUF import, advisor, benchmarks
   └─ dashboard /  ·  admin API /api/admin  ·  Lens investigations
```

## Using it from a SaaS

```python
from openai import OpenAI
client = OpenAI(base_url="http://<mac-studio>:7070/v1", api_key="mux-sk-…")
client.chat.completions.create(model="auto", messages=[{"role": "user", "content": "Hej!"}])
```

```python
import anthropic
client = anthropic.Anthropic(base_url="http://<mac-studio>:7070", api_key="mux-sk-…")
client.messages.create(model="claude-sonnet-4-5", max_tokens=512, messages=[{"role": "user", "content": "Hej!"}])
```

`model` is a route (`auto`, `fast`, `agent`, `smart`, `code`, `multilingual`, `vision`), a model id, or anything
else (`gpt-4o`, `claude-sonnet-4-5`) — unknown names go to the tenant's default route, and a tenant can alias names.

Optional headers: `x-mux-affinity` (keeps one run's calls on one model; without it, a run's `x-mux-trace-id`, else the conversation's opening, keeps them together), `x-mux-trace-id` (groups an agent run into a trace), `x-mux-agent` (which agent), `x-mux-tags`
(comma list), `x-mux-user` (end user), `x-mux-no-fallback: 1`. Every answer carries `x-mux-request-id`,
`x-mux-model`, `x-mux-route`, `x-mux-fallbacks`, `x-mux-cold-start`; when the tenant has a requests-a-minute limit,
also `x-ratelimit-limit-requests` and `x-ratelimit-remaining-requests` (what is left of this minute, refusals included),
so a caller paces itself instead of meeting 429s (2026-11-14).

A fallback is always said (owner, 2026-12-27): when the first model a request could use was refused (memory, busy, a
chat model that gave way to a video, failing) and another answered, the answer also carries `x-mux-fallback-from` (the
model that could not) and `x-mux-fallback-reason` (`<type>: <sentence>`, ASCII, at most 300 characters, e.g.
`memory_busy: not enough memory for ltx-2.5-22b: it needs about 44 GB …`); `x-mux-model` is the one that answered. An
async job (`POST /v1/videos/generations`, `/v1/images/jobs`) carries the same as `fallback_from` and `fallback_reason` in
its JSON, at creation and in every status, and its `model` says which model runs it. Neither is there when the first
model answered. Thread's Assets record `x-mux-model` (or the job's `model`) as the model in each asset's recipe.

Speed and priority (2026-11-27, `docs/speed.md` "Turn stats and priority"): `x-mux-priority: interactive | normal |
background` (a person waiting, the rest, nobody waiting; without it `settings.priorityRules` decide: Bloom's chat and
voice are interactive, its batch writers and indexers background, Record's live work interactive and its batch work
background, CI background), `x-mux-trace` (this turn's id in the caller's own logs) and `x-mux-stage` (the caller's
own stages before the call, Server-Timing style: `prompt_build;dur=120`). Answers also carry `x-mux-priority` and
`x-mux-queue-ms`. The route `interactive` is the always-hot model with thinking off, for a person's turns.
Every chat, messages and voice turn is a row of turn stats (no words kept, 30 days): the Speed page, and
`GET /api/admin/speed`, `/speed/turns`, `/speed/turns/:id`, `/speed/trace/:trace`, `/speed/live` (admin token).

Waiting (2026-12-23, `docs/cold-storage.md`): models nobody used for a week sit on the Mac's external drive and come
back when asked for. A request that has to wait for that answers 503 with `Retry-After` and `error.wait` (`reason`:
`moving_in`, `storage_offline` or `other_tenant`; `status_url`). `GET /v1/models/{route or model}/status` says whether
it is `ready`, where its weights are (`storage.state`, `progress`, `eta_s`), whether it is loaded, and how many requests
the caller and others (never who) have in flight on it; `GET /v1/status` lists every route and model the key may use.

Operations (2026-12-25, `docs/ops-mcp.md`): `POST /mcp` is an MCP server for coding sessions, opened with an operations
key (`mux-ops-…`, `POST /api/admin/ops/keys`; never a tenant's). A session that pushed a deploy script to main runs it
on the Mac itself (`run_deploy`, after a fast-forward pull) and follows it (`job_status`, `job_log`); secrets are
masked in the log.

## Web search and the page reader

Every product searches and reads the web through mux with its own key, metered and limited like any call (rate,
budgets and `max_parallel`; the reader also takes at most `readerParallel` reads per tenant at once, 8 by default,
a setting). The Services page shows both: calls, errors, latency, tenants, sites, bytes read and what was read.

`POST /v1/search {query, limit?, language?}` → `{object: "search", query, results: [{title, url, snippet, engine, published}]}`.

Where it runs: the SearXNG is a Railway service beside the gateway, on Railway's private network (`MUX_SEARXNG_URL`
there); a general search asks Google CSE, Wikipedia, Wikidata, Brave and DuckDuckGo (the last two often refused: rate limit
and CAPTCHA). The Mac Studio's own mux has no SearXNG and answers 503 `search_unavailable`: products search through
Railway. A result whose link has no host (`http:///go/v1/…`, about a third of them on 2026-11-18) is left out.

`POST /v1/read` (`server/src/router/reader.ts`, route `web.read`, metered as model `reader`):

```
request  { url, max_chars?, links?: boolean, files?: boolean, max_bytes?, robots_txt?: boolean,
           html?: boolean, max_html_chars?, render?: boolean }
answer   { object: "page", url, final_url, status, content_type, fetched_at,
           title, text,
           links?: [{ href, text, rel }],                 // with links: true
           html?, html_truncated?,                        // with html: true, for a web page
           robots?: { meta, x_robots_tag },
           canonical?, lang?,
           redirects: [url…],                              // each hop's address, in order; the last is final_url
           file?: { mime, size, sha256, name, bytes_base64 },   // with files: true, for anything not HTML
           etag?, last_modified?,
           rendered?: true, render?: { ms, requests, blocked, refused, bytes, settled, engine, node? } }   // with render: true
```

- **Old callers** (`{url, max_chars}` → `title`, `text`) get the same answer; the other fields come beside it. `url`
  is the address asked for, `final_url` where the redirects ended. `max_chars` 1000–100 000, default 20 000.
- **Text**: a page's title and main content as headings (`# …`), paragraphs and list items; scripts, menus,
  headers, footers and forms left out. Plain text as it is.
- **Links** (`links: true`): every `<a href>` on the page — menus too — absolute, the fragment stripped, each once
  (`javascript:` and `data:` left out), with its text (an image's alt) and its `rel`; plus `<link rel=canonical|alternate|next|stylesheet>`
  (an alternate's `text` is its title or hreflang). At most 5000.
- **Files** (`files: true`): a PDF, docx/xlsx/pptx, doc/xls/ppt, odt/ods/odp, csv, txt, css, rtf, an image or a zip comes
  back in `file`: the **exact bytes** as base64, their SHA-256 (hex) for the caller to check and keep as a provenance
  artifact, the type (the server's, or from the name and the bytes when it only says octet-stream) and the name
  (Content-Disposition's, else the address's). `text` is extracted where mux does it cheaply (txt, csv, docx, pptx,
  xlsx's strings, OpenDocument), else `""` and the caller extracts it (PDF, the old Office formats, images). Without
  `files: true` anything but HTML and plain text is refused with 415, as before.
- **Markup** (`html: true`): a web page's HTML as it came, decoded (scripts and styles left in as text; nothing is
  run), at most `max_html_chars` characters (1000–2 000 000, default 200 000), with `html_truncated` saying whether it
  was cut. Only for a web page: plain text, robots.txt and files get no `html`. Metered with the text (the characters
  returned). `links` and `file` are unchanged by it.
- **XML and gzip** (`files: true`, 2026-11-14): a sitemap (`application/xml`, `text/xml`, RSS, Atom) and a
  `sitemap.xml.gz` (`application/gzip`, also known by its first bytes) come back as files like any other, the XML's
  words as `text`. Without `files: true` they are refused with 415, as before.
- **Render** (`render: true`, route `web.render`, metered as model `renderer`, 2026-11-14): for a page that builds
  itself in the browser (energinet.dk with Vue gave a title and no words). The page is opened in a headless
  Chromium (playwright-core 1.56.1 and the Chromium it finds on the machine; `MUX_CHROMIUM_PATH` overrides), its
  scripts run until its words stop changing (1.2 s quiet, at most 10 s after load), and the rendered DOM is read
  as any page: `title`, `text`, `links` with `links: true`, the rendered markup with `html: true`. `rendered: true`
  says it happened; `render` says how. Safety: the browser resolves no name and reaches no proxy; **every request
  the page makes** (the page, its scripts, stylesheets, XHR and fetch, each redirect hop) is checked for a public
  address and fetched by mux; a frame's page, pictures, media, fonts, WebSockets, beacons and anything but GET and
  HEAD are refused; a new browser context per page (no cookies or storage kept; Set-Cookie dropped, Cookie and
  Authorization never sent); no downloads, pop-ups or dialogs; 25 s, 15 MB and 150 requests at most; the same
  user agent. A site's public scripts and stylesheets (200, no Set-Cookie, not no-store or private) are kept for 10
  minutes, 64 MB at most, so a thousand pages do not fetch its bundles a thousand times; pages and data never are
  (`render.cached` counts them). A tenant whose `allowed` lists anything must list `web.render`. At most `renderParallel` (2) renders
  per tenant and on the machine at once (429 `too_many_parallel`, `render_busy`). **On a gateway** (Railway) the
  render runs on the first online node (the Mac Studio) through its `/v1/read`, as the gateway's tenant there,
  metered on both; no node online is 503 `render_unavailable`, as is a node that answers without rendering.
- **Size**: `max_bytes` defaults to 25 MB and is capped at 50 MB. Above it: **413** `file_too_large` with the size the
  server gave, never a cut file. Timeout 15 s for a page, 30 s when `files: true`.
- **Redirects**: followed by hand, at most 5 (`502 too_many_redirects`), each new address checked for the public
  web again; a loop is `502 redirect_loop`, naming the hops.
- **Robots**: the page's `<meta name=robots>` and the `X-Robots-Tag` header come back in `robots`. mux does **not**
  decide on robots.txt; the caller does. `robots_txt: true` fetches the site's `/robots.txt` (for `url`'s origin) as
  raw text, at most 512 KB, with its status: a 404 is an answer (`status: 404`, `text: ""`), not an error.
- **Images** (`images: true`, 2026-11-14): the page's `<img>` pictures, `[{src, alt}]`, absolute (a srcset's widest), at
  most 500; also with `render: true`.
- **User agent**: `mux-reader/2.1 (+https://github.com/rummand/mux; <x-mux-agent>)` (2026-11-14; before, it began
  `Mozilla/5.0 (compatible; mux-reader/2.0; …)`, which reads as a browser) — the
  caller's `x-mux-agent` (letters, digits, `.`, `-`, `_`) in the comment, e.g. `bloom-site-reader`.
- **Safety**: public addresses only (loopback, private, link-local, CGNAT and `.local`/`.internal` refused), no
  cookies, no JavaScript run (unless `render: true`, above). A page that is not 2xx is `502 upstream_error` naming its status.

## Documents to PDF: the `convert` route

For bloom for business's Desk, which draws a Word or PowerPoint file's pages (the owner, 19 November 2026: "a small
converter service on the Mac Studio, reached through Mux like the other models, with its network cut off and a time
limit"). `./deploy/convert.sh` installs LibreOffice (Homebrew cask) if it is missing, runs
`server/convert/convert_server.mjs` as launchd agent com.mux.convert on 127.0.0.1:**8318**, registers it as
**`libreoffice`** (kind `document`) on the route **`convert`**, allows the route for bloom's test tenant
`bloom-design-composer-test`, and ends with the network proof (`server/convert/prove.mjs`). `--railway` then deploys
Railway mux from origin/main and points its `convert` route at `mac-studio/libreoffice`.

```
POST /v1/convert {file_b64, filename?, model?}   (JSON, up to 25 MB of file)
  → 200 {object: "conversion", model, input: "docx"|"pptx"|"xlsx"|"odt"|"odp"|"ods", format: "pdf", bytes, sha256, ms, pdf_b64}
  400 invalid_request · 403 permission_denied · 413 file_too_large · 415 unsupported_type
  422 conversion_failed | conversion_timeout · 503 sandbox_unproven | converter_missing | all_models_failed
```

- **Who may**: the tenants in `settings.convertTenants` only (`bloom-for-business`, `bloom-design-composer-test`, and
  `gateway-railway`, the gateway's own tenant on the Mac), beside the tenant's allowed routes: a tenant whose allowed
  list is empty does not get it. Metered per tenant like any call (`document.convert`); the file and the PDF are never
  logged, and only `file_b64` goes on to the converter (not the file's name).
- **The network is denied by the operating system**: every conversion runs under macOS `sandbox-exec` with a profile
  that denies every IP connection, bind and listen, and the name resolver's socket (`/private/var/run/mDNSResponder`);
  local Unix sockets stay (LibreOffice's own pipe). It also denies reading the home folder (keys live in `~/.mux`,
  `~/.bloom`), `/private/tmp` and `/Volumes`, and writing there or into `/Applications`, `/Library`, `/usr/local` and
  `/opt`; only the job's own folder is open. The sandbox matches real paths (`/var` is `/private/var` to it), so the
  profile is built from them.
- **Proven, not assumed**: at start and every 10 minutes the converter runs a probe under the same profile that must be
  refused (EPERM) a TCP connection to a listener it opens (which must see nothing), the resolver's socket and a file in
  the home folder. Until it passes every job is refused (503 `sandbox_unproven`); there is no switch to run without it.
  `prove.mjs` also converts a Word file whose picture is linked to a local listener while `lsof` and `nettop` watch the
  job's LibreOffice processes. On 18 November 2026 (LibreOffice 26.8.3.1): the probe reached the listener outside the
  sandbox and was refused inside it; the conversion showed 0 internet sockets, 0 connections, and the listener saw
  nothing. (This LibreOffice did not fetch the linked picture even without the sandbox, unlike 7.4 on Linux; the denial
  is what is relied on, not that.)
- **Limits**: 30 s per job, then the whole process group is killed (422 `conversion_timeout`); 25 MB; 2 jobs at once and
  6 waiting (429 `busy` past that); a fresh folder per job under `~/.mux/convert/jobs` with its own LibreOffice profile
  and temporary folder, deleted when the job ends (leftovers of a crash swept after 2 minutes); macros never run (the
  job's profile disables macro execution, sets the highest macro security, turns off active content and recalculation
  on load). Files are known by their bytes, never by a name.
- About 1.1–1.7 s a file on the Mac Studio (a fresh profile each time), ~210 MB of memory.

## Routing

- **auto** reads the request (tools, a forced tool, code, reasoning cues, Danish, images, length, JSON) and scores
  every candidate by its capabilities, preferring models already loaded; the reason is recorded on each request.
- **priority** tries candidates in order; **fastest** orders by measured tokens/s; **quality** by quality.
- A model that fails 3 times in a minute cools down for 30 s. A failure before any byte is streamed (unreachable, 5xx,
  out of context) falls through to the next candidate; a model named directly falls back to the tenant's default route.
- **Forced tools** (`tool_choice` naming a function, or `required`) are answered through llama.cpp's JSON-schema
  grammar, ported from Nexus's tool guard: the model cannot answer anything but the tool call.

## Pictures: the `vision` route

On the Mac Studio, `vision` is pinned to the local **`qwen3.6-35b-a3b`** (its `mmproj` projector is loaded with it;
since 2026-11-12). Before that it listed no model, so it took every chat model in list order. On Railway, `vision` is
`mac-studio/qwen3.6-35b-a3b` first, reached over the node. Free and local, but slower when the Mac is busy, and the
presence rules apply as for any local model (polite: only when it is already loaded, which it is, since it is pinned).

A picture goes to `/v1/chat/completions` as an OpenAI `image_url` part (a `data:` URI or an address):

```json
{ "model": "vision", "max_tokens": 800,
  "messages": [{ "role": "user", "content": [
    { "type": "text", "text": "Copy every word in this picture, then describe it in one sentence." },
    { "type": "image_url", "image_url": { "url": "data:image/png;base64,…" } } ] }] }
```

A tenant needs `vision` in its `allowed` list (or an empty list) to name the route. Naming `qwen3.6-35b-a3b` works
too, and is what a tenant allowed only that model must do.

**Thinking:** the Mac runs qwen3.6 with `--reasoning off`, so no tokens go to thinking: the answer has no
`reasoning_content`, and `completion_tokens` is the answer alone. Mux passes the request body through to llama-server,
so a caller can also ask for no thinking per request with `"chat_template_kwargs": {"enable_thinking": false}`. That
matters only if a model's reasoning is ever turned on. `reasoning_effort` is read only as a routing hint on `auto`.

## Runtime and engines

llama.cpp's `llama-server` (Homebrew, 0.8.0) is the engine: one process per model, Metal, GGUF, OpenAI + embeddings +
rerank + native `/v1/systemone` for decision models. Laya also runs on ONNX (`server/laya/worker.mjs`).
Backends: `llamacpp`, `mlx` (mlx-lm server, when `~/.mux/mlx-venv` exists), `laya`, `external` (any
OpenAI-compatible URL — Ollama, LM Studio, omlx, vLLM, a cloud provider, LiteLLM), `jev` (hosted System One).

Memory: each model has an estimate (weights + KV for its context + half its prompt cache). A load must fit the
memory budget (default 48 GB) and leave the headroom macOS reports as available; idle unpinned models are unloaded LRU
to make room, after their keep-alive, and when macOS reports memory pressure. Why these choices, and what else was
considered (MLX/omlx, Ollama, llama-swap, LiteLLM, Rust gateways): `docs/research-local-llm.md` and `docs/decisions.md`.

## The assistant and its brain

The dashboard opens on the **assistant**: a chat that runs mux with mux. It reads the admin API, the logs and the
system on its own, sends test requests, and proposes changes that run only when you approve them. On every other page
it is a panel (⌘J) in the same conversation; conversations are kept on the server, so every device sees them.

The **brain** (after Garry Tan's GBrain) is its memory across conversations: pages of how this mux is set up and why,
decisions, preferences and runbooks (`server/src/brain.ts`, the Brain page, `/api/admin/brain`). Before each answer the
assistant recalls the pages that match the question; it writes new ones (`brain_write`) as it learns, and the doctor
(self-healing) recalls them for an incident and writes a runbook once it knows a cause. Pages are embedded through
mux's own `embed` route, metered as the Assistant tenant; without it, search goes by words.

**Lens** investigates the traffic: rules count what fails, what is slow and what costs (error clusters, retry storms,
truncated and empty answers, full contexts, fallbacks, cold starts, runaway traces, repeats, slow first tokens, spend
hot spots, budgets on pace to run out), and a local model reads samples against the investigation's criteria and the
brain — a tenant on a provider the brain says it must not use is a finding. Each run is compared with the window
before it and with the last run of its scope (new, ongoing, resolved). Watches repeat an investigation on a schedule
(one, every 6 hours, ships enabled) and log a warning for a new serious finding; findings go to the assistant, into the
brain, or are muted.

**GBrain as the brain.** With [GBrain](https://github.com/garrytan/gbrain) installed (`bun install -g
github:garrytan/gbrain#latest-stable`, `gbrain init --pglite --embedding-model litellm:embed --embedding-dimensions 1024`
with `LITELLM_BASE_URL` pointing at mux's `/v1` and a mux key as `LITELLM_API_KEY`) and a token for mux in
`~/.mux/mux.env` (`MUX_GBRAIN_TOKEN`, from `gbrain auth create mux --scopes read,write`), mux runs `gbrain serve --http`
on loopback port 3131 and keeps its brain there (`server/src/gbrain.ts`): pages as `mux/<kind>/<slug>`, facts through
GBrain's `remember` (the assistant's `brain_remember`), recall through its `recall` verb. GBrain embeds through mux's
`embed` route as the GBrain tenant, so nothing leaves the Mac. Without the token, the brain is mux's own SQLite one.

GBrain runs entirely on mux: embeddings (`litellm:embed`, bge-m3), reranking (`llama-server-reranker:qwen3-reranker-0.6b`
through mux's `/v1/rerank`), and its chat work through the `ollama` provider pointed at mux (`provider_base_urls.ollama`):
utility and fact extraction on `agent`, reasoning and deep on `smart`, query expansion on `fast`. Search mode
`balanced`. The GBrain tenant's key lives in `~/.gbrain/mux.env` (`LITELLM_API_KEY`, `LLAMA_SERVER_RERANKER_API_KEY`,
`OLLAMA_BASE_URL`, `OLLAMA_API_KEY`), which mux hands every GBrain process it starts. Do not configure GBrain's `openai`
provider with a mux key: its chat calls ignore `provider_base_urls.openai` and go to api.openai.com. mux runs
`gbrain sweep --once` every 30 minutes (links, timelines, facts), which `gbrain serve --http` does not do itself.

The dashboard is installable as an app (Chrome/Edge "Install mux", Safari "Add to Dock", iOS "Add to Home Screen"),
which opens straight on the assistant.

## The fleet: Macs and PCs that also have people at them

A node can be a machine someone works at: a MacBook, an iMac, a Windows PC. Each node has a **presence**
(`server/src/presence.ts`), recomputed every 5 s and read by the gateway every 5 s:

- **free** — nobody there for 10 minutes, or its owner made it *available* (a server): loads anything that fits.
- **polite** — someone is there, it runs on battery, or "I'm using this Mac" is on: only models already loaded, one
  request at a time.
- **busy** — a fullscreen app, a game or a call (on a machine that works only when nobody is there): nothing new; idle
  models are unloaded after a minute.
- **away** — turned off by its owner, or a battery under 20%: out of every route.

The owner says when a machine takes work: **available** (the default — the Mac Studio is unchanged), **only when
nobody is there**, or **off**. A Mac reads its own idle time, battery, heat and memory pressure, and the menu bar app
adds a fullscreen app and the microphone in use (a call); a Windows PC gets them from a helper in the user's session,
which reports with a token that can do nothing else. The router skips busy and
away nodes, lets polite ones serve only what they have loaded, and prefers a server to a desktop to a laptop. The node
enforces its state too, so a gateway that has not caught up cannot overrule it.

**Data borders** (`server/src/router/border.ts`): a tenant may run **anywhere**, on **our machines** only (this one,
our nodes and model servers on our own network — never a cloud API, not even as a fallback), or on **our servers**
only (not a desktop or laptop someone works at). The router enforces it for every kind of request, also for a model
named outright (403 `data_border`); Lens reports traffic that ran outside a border. A request still passes through the
gateway that routes it.

**Burst**: a model whose slots are all taken counts its queue against it (nodes report their queues every 5 s), so
past a couple of waiting requests another node — or a paid API, where the tenant's border allows — answers first.

Joining: from the menu bar on a Mac (Machines → Cluster → Join the cluster), with `deploy/join-node.sh`, or on Windows
with `deploy/windows/install.ps1` (untested so far: see `deploy/windows/README.md`).

## In the menu bar

`mac/` is Mux.app, a native menu bar app for any Mac: an M in the top bar whose dot says how mux is (red: a problem
or unreachable, orange: something wants a look or a change waits for approval, blue: working, purple: the agent is
thinking). Its panel opens on the **agent** — the same assistant as the dashboard's, conversations shared — with the
machines (memory, pressure, loaded models with Unload; on a gateway, every node) and what needs attention (incidents,
new Lens findings, nodes down, each with Ask). It notifies about new incidents, Lens findings and nodes going down.

It finds this Mac's mux (`~/.mux/mux.env`) and the gateway (`~/.mux/railway.env`) on its own; any other mux — another
Mac in the house, over Tailscale or the internet — is added by URL and admin token (kept in the keychain).

```sh
./mac/build.sh --install     # builds mac/build/Mux.app, copies it to ~/Applications and opens it
```

## Running it

Gateway on Railway (project `mux`, service `mux`, volume at `/data`): `railway up --service mux` builds the
`Dockerfile` (role gateway). Its admin token and URL are in `~/.mux/railway.env` on the Mac Studio.
Join a node to it: publish the node (`tailscale funnel --bg --https=443 --set-path=/mux http://127.0.0.1:7070`),
then `./deploy/join-node.sh`.

On a machine that runs models:

```
./deploy/install.sh          # build, ~/.mux/mux.env (admin token), launchd agent com.mux.server on :7070
node deploy/migrate-nexus.mjs  # once: Nexus's Qwen3.6 + bge-m3 (linked), tenants nexus + lan with their old keys
./deploy/cutover.sh          # stop Nexus's model servers; mux answers their ports (8090, 8094, 8099)
./deploy/rollback.sh         # give Nexus its servers back
```

Speech: `./deploy/audio.sh` installs whisper.cpp (large-v3-turbo, `whisper` on route `transcribe`, :8310) and Piper
with the Danish voice da_DK-talesyntese-medium (`piper-da` on route `speak`, :8311, `server/tts/piper_server.py`) as
launchd agents com.mux.whisper and com.mux.tts, and registers them; the gateway gets them as `mac-studio/…` on its
next sync. Callers use OpenAI's audio API on mux; audio is never logged.

English speech (2026-11-18, the owner: "only an English voice is added to Mux's speak route. No new Danish voice"):
Kokoro-82M's `af_heart`, the voice of bloom for business's films, served by Nexus's audio service (`com.nexus.audio`,
mlx_audio on :8093) and registered as `bloom-kokoro-en`, sits on `speak` after Piper. A request names its voice
(`voice`), and the route sends it to the model whose `caps.voices` lists it (`byVoice` in `router/audio.ts`): `af_heart`
to Kokoro, `da_DK-talesyntese-medium` to Piper; a model that lists other voices is left out, so Piper is never asked
for an English voice (that failed and put Danish speech in cooldown). No voice, or one no model lists, keeps the
route's order. `./deploy/speech-en.sh` sets the voices, keeps both on `speak`, allows `speak` for bloom's test tenant
and speaks a sentence; `--railway` deploys the gateway, which gets the voices on its next sync.

Talking to Bloom (2026-11-27, the owner: "cascade first with duplex as a trial; WebSocket first; everything hosted on
mux; English only now; one voice session per person"): **WebSocket `/v1/realtime`** holds one person's voice
conversation — hearing (an energy VAD, or the hear sidecar: Silero VAD + Smart Turn v3 + parakeet-mlx), words (the
`transcribe` route), Bloom's LLM through the chat route with its tools passed through (`tool.call` → `tool.result`),
speech through the `speak` route one sentence at a time, barge-in that stops the LLM and the speech at once, and
per-turn `metrics`. Allowed for `settings.realtimeTenants` only; one session per person; on Railway the gateway relays
the socket to the Mac and meters it. `./deploy/realtime.sh` installs the sidecar and measures p50/p90
(`deploy/realtime-measure.mjs`); `./deploy/haru.sh` and `./deploy/minicpm-o.sh` add the duplex trials `haru-4b` and
`minicpm-o-4.5` (kind `realtime`), watched by the healer. `GET /v1/realtime/models` (and `session.created.models`)
lists every voice model with `installed`, `running`, `ready` and, when not ready, `why` (measured on the Mac) and a
`hint`; every failure on the socket is `{type:"error", code, model, why, hint}` (`model_silent` when a duplex model lets
a turn pass with no voice, with what it did). Protocol, pipeline, latency budget and licences: `docs/realtime.md`.

Bloom's face (2026-11-27, Talking to Bloom Phase 4a; the owner: "an agent that really looks and feels just as real as"
Nuance Labs' Emma, "for now the animation, the face later"): a session that sends `session.start {face: true}` also
gets **`face.frame`** events, JPEG or WebP pictures of one synthetic face (Bloom's own, made once with mux's `image`
route), lip-synced to Bloom's speech by **MuseTalk 1.5 on MLX** and tagged with the answer's audio clock, so the
client shows each frame when its audio plays; between answers the face idles (blinks, a small sway) and, while the
person talks, listens (small nods, a glance aside). Barge-in drops the answer's frames at once; `face.metrics` gives
the first frame's delay, the frame rate kept and how far the frames came behind their audio. Opt-in only; a session
whose face cannot start goes on with voice alone (`error face_unavailable`). The face server is
`server/realtime/face_server.py` (launchd `com.mux.face`, :8324, kind and route `face`, model `musetalk-1.5-mlx`);
`./deploy/face.sh` installs it and makes the face, `--measure` prints its fps and first-frame latency on the Mac.
Protocol, identity, licences and what is unproven: `docs/face.md`.

Images: `./deploy/images.sh` first unloads every loaded model that is neither pinned nor first on `agent` (`--keep`
skips that; nothing is deleted), then installs mflux in `~/.mux/images-venv`, fetches FLUX.2 [klein] 4B (Apache-2.0,
~16 GB, into `~/.mux/models/hf`) and runs `server/images/image_server.py` as launchd agent com.mux.images (:8312). It
becomes `flux2-klein-4b` on the routes `image` and `image-edit`, the names LBS Studio's ComfyUI nodes ask for. The
model loads on the first request (~9 GB at 8-bit) and is let go after 10 idle minutes. MLX's buffer cache is capped at
`MUX_IMAGES_CACHE_GB` (2) and emptied after every request and when a pipeline is let go: uncapped, freed buffers of
other sizes piled up until the server held 67–71 GB (2026-11-17; five varied requests took it from 9.5 to 41.8 GB,
with the cap it stays at 2.1–2.6 GB between requests at the same speed). Each request logs its active, cached and peak
GB (no prompt). An edit takes one or more
images (`image` or `image[]`); without a `size` it keeps the first image's shape at about a megapixel. Images and their
prompts are never logged. The script ends with a test image in `~/.mux/logs/images-test.png`.

On a Mac short of disk, `./deploy/images.sh --q4` installs the same model pre-quantised to 4 bits
(`mflux-community/flux2-klein-4b-mflux-q4` at a pinned revision, Apache-2.0, 4.6 GB in
`~/.mux/models/flux2-klein-4b-mflux-q4`, 15 GB free wanted) as **`flux2-klein-4b-q4`** on the same routes. This is what
the Mac Studio runs (2026-11-12): 512×512 in ~4 s warm, ~7 s cold; the same `seed` gives the same PNG. The answer names
the model (`model` in the JSON, `x-mux-model`). Contract: `POST /v1/images/generations {model: "image", prompt, size
("512x512", "768x768", "1024x1024"; sides are rounded down to a multiple of 16, 256–2048), n (1–4), seed,
response_format: "b64_json"}` → `{created, model, data: [{b64_json}]}` (PNG; `url` is not offered).

**Qwen-Image-2.1** (2026-12-17, `docs/qwen-image.md`; Qwen Research License: research and evaluation only) is the image
server's third model: `./deploy/qwen-image.sh` fetches Osaurus's 8-bit mflux export (18.5 GB, pinned, SHA-256 checked)
into `~/.mux/models/qwen-image-2.1-mflux-q8`, checks the licence and writes the NOTICE beside it, and `deploy/images.sh`
then adds the model **`qwen-image-2.1-q8`** on the routes **`image-qwen`** (text to image) and **`image-edit-qwen`**
(edits, up to 10 references; the first image is the person or the picture being edited). 40 steps by default; sides
are multiples of 32. One model in memory at a time as for FLUX 3; a Qwen request while another image is being made is
a 503 at once, and loading it needs `MUX_IMAGE_QWEN_MIN_FREE_GB` free. The routes list Qwen only: a try of this model
never gets another model's picture in its place. It takes 6–8 minutes an image, so through a gateway it runs as an
**async job**: `POST /v1/images/jobs` → 202 with an id, `GET /v1/images/jobs/{id}` (progress by step), `/content`,
`/cancel` (`docs/qwen-image.md`). `--measure` compares it with FLUX 3 Image Klein, `--railway` opens it on Railway mux.

**Presence** covers the image service like the models mux runs (`isLocalService` in `runtime/manager.ts`): busy or
away, nothing new; **polite** (someone at the Mac, or "I'm using this Mac"), only if its model is already loaded, one
request at a time — a cold image load does not start while the owner is using the Mac (503 `all_models_failed`, the
reason naming polite; no cooldown counted). Free: anything.

All of it at once — this Mac, the Railway gateway and LBS Studio — is `./deploy/setup-images.sh` (it hands itself to
launchd, so Ask mux can start it although it restarts mux; follow `~/.mux/logs/setup-images.log`).

Video (2026-11-17, `docs/video.md`): `./deploy/video.sh` installs PyTorch and diffusers in `~/.mux/video-venv`, fetches
**Wan2.1-VACE-1.3B** (Apache-2.0, ~19 GB at a pinned revision, into `~/.mux/models/wan2.1-vace-1.3b-diffusers`) and runs
`server/video/video_server.py` as launchd agent com.mux.video (:8313, MPS, one job at a time, loaded on the first job
with 24 GB free, let go after 10 idle minutes). It becomes `wan2.1-vace-1.3b` on the routes `video` and `video-depth`
(Thread's Sets: a grey 3D take's depth pass becomes footage), and ends with a 2 s test clip in
`~/.mux/logs/video-test.mp4`. Async jobs: `POST /v1/videos/generations {model, prompt, seconds 1–10, fps 8–24, size
"832x480" | "1280x720", control?: {type: "depth", video_b64, format: "mp4" | "png16-zip"}, image_b64?}` → 202 `{id}`;
poll `GET /v1/videos/{id}`, fetch `GET /v1/videos/{id}/content` (mp4, kept an hour), `POST /v1/videos/{id}/cancel`. Body
up to 200 MB. Each mux in the way gives its own id, per tenant; polls are not metered; prompts and media are never
logged; presence applies as for images. This Mac, the Railway gateway and Thread's tenant at once:
`./deploy/setup-video.sh` (follow `~/.mux/logs/setup-video.log`).

Camera video (2026-11-17, `docs/video-camera.md`; Thread's long takes): `./deploy/video-camera.sh` ports
**LingBot-World v2 1.3B causal-fast** (Robbyant, **CC BY-NC-SA 4.0**: non-commercial, credit Robbyant, share-alike —
allowed, we are research) to PyTorch MPS in `~/.mux/video-camera-venv`, with code and weights pinned and SHA-256 checked
(the Wan2.1 VAE from Wan-AI, umT5 shared with Wan2.1-VACE), and runs `server/video/camera_server.py` as launchd agent
com.mux.video-camera (:8315). It becomes `lingbot-world-v2-1.3b` on the route `video-camera` (kind `video-camera`, so it
and Wan never stand in for each other). Same job API as video, with `model: "video-camera"`, `seconds` 1–60,
`image_b64` (the first frame) and `camera: {convention: "sets", sensorMm, aspect, frames: [{t, pos, quat, focalMm}]}`
(Sets' metres, y up, looking down −z), `anchors?`; the take is made a second at a time with a KV cache, and the status
carries `notes` and `stats` (seconds per chunk, peak memory, a drift record). One video job at a time on the Mac across
both video servers (`~/.mux/run/video-gpu.lock`). `--measure 30` times a 30 s take; `--railway` puts it on the gateway.

High-quality video (2026-12-18, `docs/video-hq.md`): `./deploy/video-hq.sh` installs **LTX-2.3 22B** (Lightricks,
**LTX-2.x Community License**: free under USD 10 M revenue, Attachment A's use rules, AI disclosures kept) distilled int8
in MLX through **dgrauet/ltx-2-mlx v0.18.0** (MIT) in `~/.mux/video-hq-venv`, with Gemma 3 12B 4-bit as its text encoder
and Lightricks' Union-Control IC-LoRA (depth, pose, edges), all pinned (~37 GB), and runs `server/video/hq_server.py` as
launchd agent com.mux.video-hq (:8330, one `ltx-2-mlx` process per job, nothing held between jobs, 32 GB free to start).
It becomes `ltx-2.3-22b` on the route `video-hq` (kind `video`, **opt-in**: a tenant needs `+video-hq`). Same job API,
with `model: "video-hq"`, `seconds` 1–8, `fps` 24, `size` up to `"1344x768"`, `image_b64` (the first frame),
`control?: {type: "depth" | "pose" | "edges", video_b64}`; the AI label is burned into every frame and cannot be turned
off.

LTX-2.5 (2026-12-25, `docs/video-hq-25.md`): `./deploy/video-hq-25.sh` runs the same `hq_server.py` a second time
(MUX_HQ_LTX=2.5, launchd com.mux.video-hq-25, :8340) on **LTX-2.5 22B** distilled int8 (`dgrauet/ltx-2.5-mlx-q8`, its own
Gemma 4 text encoder, 45 GB) through **ltx-2-mlx v0.19.1** in its own venv, as `ltx-2.5-22b` on the opt-in route
`video-hq-25`: 768x448 to 1344x768 and portrait, plus 1920x1088 / 1088x1920 (≤ 5 s), a first frame, and
`control: {type: "layout"}` (Lightricks' Layout-To-Render IC-LoRA). The 2.5 repos are gated: the script checks the
Mac's token first and names the URL to accept; `--mirror REPO@REV` takes a byte-identical community copy instead.
Its weights are downloaded to the external drive and come in when used. `--railway` opens it to Thread.

LoRAs (2026-12-23, `docs/loras.md`; phases 1 and 2 of Thread's proposal): a library in `~/.mux/loras/<family>/` —
safetensors only, the header read and never run, ≤ 2.5 GB, SHA-256 kept and checked — fed from huggingface.co, civitai.com
or an upload, with likeness, illegal and adult LoRAs refused. `GET/POST/DELETE /v1/loras` (a tenant's own LoRAs and the
shared ones on its routes) and `/api/admin/loras`; on Railway they go on to the Mac, uploads streamed. Image generations
and edits and video jobs take `loras: [{id, scale}]` (≤ 3, scale 0–2): FLUX.2 klein 4B LoRAs on `image`/`image-edit`
and FLUX 3 Klein's on `image-edit-hq` through mflux 0.24's `lora_paths`, LTX-2.3 LoRAs on `video-hq` through ltx-2-mlx's
`--lora` (beside the Union-Control IC-LoRA); a LoRA of another family is `lora_family_mismatch`, and answers carry
`loras_applied`. Built in: Lightricks' seven camera LoRAs (`ltx-camera-*`, made for LTX-2 19B, a trial on LTX-2.3).
`./deploy/loras.sh` sets it up on the Mac and makes camera clips side by side to judge.

Measure (2026-11-17, `docs/measure.md`; Thread's Reference Build, stage 2): `./deploy/measure.sh` installs PyTorch,
Apple's **Depth Pro** and Meta's **MapAnything** in `~/.mux/measure-venv`, fetches the weights at pinned revisions
(Depth Pro's 2024 checkpoint from Apple's CDN, SHA-256 checked, under the repo's permissive licence — *not* the
research-only Hugging Face checkpoint; `facebook/map-anything-apache`, Apache-2.0) and runs
`server/measure/measure_server.py` as launchd agent com.mux.measure (:8314, MPS, fp32, one piece of work at a time, each
model loaded on first use and let go after 10 idle minutes). It becomes `depth-pro` on the route `depth` and
`mapanything-apache` on the route `reconstruct` (kinds of the same names), and ends by measuring a rendered sample house
of known size, with the times. `POST /v1/depth {image_b64, focal_px?}` → `{width, height, focal_px, focal_source,
depth_png16_b64 (mm)}`; `POST /v1/reconstruct {images_b64: 2–12, known?: {intrinsics?, one_measurement?: {photo, p1, p2,
metres}}, max_points?}` → 202 `{id}`; poll `GET /v1/reconstruct/{id}` (the result — cameras `K, R, t` in photo 0's frame,
a binary PLY, `scale_source`, confidence — comes with `succeeded`, kept an hour), `POST /v1/reconstruct/{id}/cancel`.
Bodies up to 50 / 150 MB; per-tenant job ids; photos never logged; presence as for images, each model judged apart.
`--vggt` swaps in VGGT-1B-Commercial (gated, not metric). This Mac, the Railway gateway and Thread's tenant at once:
`./deploy/setup-measure.sh` (follow `~/.mux/logs/setup-measure.log`).

Backdrops (2026-11-17, `docs/backdrop.md`; Thread's Sets, a world beyond the set's edge): `./deploy/backdrop.sh`
installs PyTorch and diffusers 0.34 in `~/.mux/backdrop-venv`, clones **HunyuanWorld 1.0** (Tencent) at a pinned commit
for its panorama step, fetches **FLUX.1-dev** (gated: accept its non-commercial licence and `hf auth login` first), the
PanoDiT LoRA and **MoGe-2** (MIT) at pinned revisions (SHA-256 checked), and runs `server/backdrop/backdrop_server.py`
as launchd agent com.mux.backdrop (:8316, MPS, bf16, one job at a time). It becomes `hunyuanworld-pano-moge2` on the
route `backdrop` (kind `backdrop`) and ends with a test backdrop through this Mac's mux, timed. `POST /v1/backdrops
{prompt, image_b64?, seed?, size?: "1920x960"}` → 202 `{id, status, model: "backdrop"}`; poll `GET /v1/backdrops/{id}`
(`meta: {horizon, groundDepth?, depthScale}` once succeeded); `/panorama` (PNG 1920 × 960), `/depth` (16-bit PNG, mm or
relative), `/dome` (GLB: y up, −z the centre column, horizon at 100 units, floor at y = −1.6); `/cancel`. Kept an hour.
It needs ~30 GB free to load: mux lets its idle models go first (`roomForService`), else 503 `all_models_failed` says
why. Licences: Tencent's community licence (its territory excludes the EU, where this Mac is: an accepted risk under
the owner's rule; outputs never train other models) and FLUX.1 [dev] Non-Commercial. `--image` adds FLUX.1-Fill-dev for
backdrops from a photo. This Mac, the Railway gateway and Thread's tenant at once: `./deploy/setup-backdrop.sh`.

Scene renders (2026-12-16, `docs/scene-render.md`; Thread's Sets, the hidden builder): `./deploy/scene-render.sh` checks
**Blender 5.3** (GPL-2.0-or-later, run as a program) in /Applications, fetches ~375 MB of **CC0 Poly Haven** textures,
plants and two sky HDRIs once (pinned by Poly Haven's hash, MD5-checked) and makes them a plant library, and runs
`server/scene/scene_server.py` (system python3, standard library) as launchd agent com.mux.scene-render (:8319, one
headless Blender per render, nothing held between). It becomes `blender` on the route `scene-render` (kind
`scene-render`). `POST /v1/scenes/renders {glb_b64, cameras, size, sky, dress, quality, passes}` → 202 `{id, status,
model: "scene-render"}`; poll `GET /v1/scenes/renders/{id}` (`stats: {seconds, peak_gb, samples, …}`); `/colour?camera=`
(PNG) and `/depth?camera=` (16-bit PNG, Z in mm); `/cancel`. Kept an hour. Every slot of Thread's sets and its words
become PBR materials, a ground, a physical sky, metered exposure and CC0 plants; Cycles on Metal. The house: 4 s draft,
13 s final for two 1600 × 900 cameras, ~6 GB. `--measure` for the numbers, `--railway` for the gateway and `thread`.

Body fit (2026-12-26, `docs/body-fit.md`; Thread's body sculpt and fit): MakeHuman's dials fitted to one to four photos (outline and joints, then a dial search on a numpy copy of MakeHuman checked against MPFB), and `face-rig.sh --export-body` with a body job exports the shaped Performer with live `dial:` and `target:` morphs. Adults only: age under 18 is refused.

Performer renders (2026-12-26, `docs/performer-render.md`; Thread's Character and performance): the same scene server
renders a take `{fps, seconds, tracks}` of the grey MakeHuman Performer (52 ARKit face units, head yaw/pitch/roll, gaze)
with Eevee as an mp4: `POST /v1/scenes/performances` → 202, `GET …/{id}`, `…/{id}/video`, `POST …/{id}/cancel`, on the
route `scene-render`. `./deploy/performer-render.sh` reloads it and renders a 5 s test take.

Motions (2026-12-26, `docs/motion.md`; Thread's Character Studio): body motion clips for the Performer from the CMU
motion capture database (searchable by words: catwalk, strut, walk…) or learned from a video or a YouTube segment
(MediaPipe's 3D landmarks; the video is deleted at once, only the movement is kept), retargeted onto the MakeHuman
body. `GET /v1/scenes/motions?q=`, `GET /v1/scenes/motions/{id}`, `POST /v1/scenes/motions/learn` (a job),
`POST /v1/scenes/motions/youtube-search`; a take with `body: {motion}` renders the whole Performer walking.
`./deploy/motion.sh --setup` installs the video side; `--walk cmu-142_18` renders a CMU walk on the Performer.

The Mac for Ask mux: `./deploy/computer.sh` installs Peekaboo (CLI and the signed Peekaboo.app, whose Bridge holds
the Screen Recording and Accessibility grants) so Ask mux can look at the screen and apps (`computer_look`,
`computer_list`, at once) and act in them (`computer_act`, each action approved in the dashboard). Only the owner's Ask
mux gets these tools. A longer job (`computer_task`) is approved once as a whole and carried out by Peekaboo's agent on
this mux's own models (tenant `computer`, kept on our machines), at most 60 turns and 30 minutes.

Danish speech: `./deploy/speech-da.sh` registers Record's Danish engines on this Mac (Record's `speech-da` service,
:8798) as `roest-v3` (CoRal's Røst v3, a Danish Whisper large-v3), `hviske-v5` and `whisper-turbo`, and the route
`transcribe-da` (Røst first, whisper.cpp last). The model is read from `?model=` or, as OpenAI's clients send it, from
the form's `model` field.

Logs: `~/.mux/logs/mux.log`, one per model in `~/.mux/logs/models/`. Data: `~/.mux/mux.db` (SQLite).
Models: `~/.mux/models/` (downloads; `imported/` holds links to files elsewhere).

Development: `npm run dev -w server` (tsx watch) and `npm run dev -w web` (Vite, proxied to the server).
# timestamp: 1795278756
