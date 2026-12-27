import type { FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { config } from "../config.js";
import { opsKey, type OpsKey } from "../ops.js";

/**
 * mux's MCP server for coding sessions (owner, 2026-12-25: "Make the mcp so a coding session can do this"): POST /mcp,
 * Streamable HTTP without sessions (each request answered as JSON), opened with an operations key (`mux-ops-…`, from
 * POST /api/admin/ops/keys; never a tenant's). Its tools run deploy scripts on the Mac and follow them (ops.ts); on
 * Railway they reach the Mac through its admin API. Every tool calls mux's own /api/admin/ops, so both roles answer
 * alike. Docs: docs/ops-mcp.md.
 */

const PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"];

const TOOLS = [
  { name: "mac_status", description: "The Mac Studio before a deploy: where main is on it (behind/ahead of origin), free disk (internal, cold-storage drive), memory (available: what the gpu floor reads), the models loaded, the job running (job: the newest) and each lane with its job (lanes).",
    inputSchema: { type: "object", properties: {} } },
  { name: "list_deploy_scripts", description: "The scripts in deploy/ on main that run_deploy can run, each with its header comment (what it does, its flags and environment variables) and its lane (lane, lane_modes: flags that run in another lane).",
    inputSchema: { type: "object", properties: {} } },
  { name: "run_deploy", description: "Run deploy/<script> on the Mac Studio: the script as it is on origin/main (push your commit to main before) with your args and env, in the background. Lanes run side by side, one job each: download (fetches to the drive), gpu (installs, renders, tests, restarts; the default; needs the free-memory floor), light (quick jobs that leave the Mac's tree and servers alone), exclusive (alone). The script's header says its lane (`# mux-lane: download`, per flag `# mux-lane: gpu; --download-only=download`). gpu and exclusive run in the Mac's own tree after `git pull --ff-only`; download and light in a fresh worktree of origin/main. Returns the job (with its lane); follow it with job_status (minutes to hours for model downloads). Secrets in its output are masked.",
    inputSchema: { type: "object", required: ["script"], properties: {
      script: { type: "string", description: "File name in deploy/, e.g. video-h3.sh" },
      args: { type: "array", items: { type: "string" }, description: "Arguments, e.g. [\"--railway\"]" },
      env: { type: "object", additionalProperties: { type: "string" }, description: "Environment variables for the script, e.g. {\"H3_TENANTS\": \"thread\"}. Not PATH, HOME, MUX_*, GIT_*, DYLD_*." },
      min_free_gb: { type: "number", description: "gpu lane only: GB of free memory needed to start, instead of the floor (default 16, or the script's `# mux-min-free-gb`); 0 skips the check, for a script that frees memory itself" } } } },
  { name: "job_status", description: "A job's state (running, succeeded, failed, cancelled, lost), exit code, and the last lines of its log. Without id: the latest job.",
    inputSchema: { type: "object", properties: { id: { type: "string" }, lines: { type: "number", description: "Last lines of the log (default 60, at most 400)" } } } },
  { name: "job_log", description: "A job's log from a byte offset, up to 64 kB at a time; returns the next offset. For reading a whole log in order.",
    inputSchema: { type: "object", required: ["id"], properties: { id: { type: "string" }, offset: { type: "number", description: "Byte offset (default 0)" } } } },
  { name: "list_jobs", description: "Recent jobs, newest first, each with its lane (download, gpu, light, exclusive) and tree (main or worktree).", inputSchema: { type: "object", properties: { limit: { type: "number" } } } },
  { name: "storage_status", description: "Cold storage on the Mac: free GB on the internal disk and the external drive, every model folder mux knows (where it is, its size, last use), moves under way (progress, ETA), and what the automatic policy would send to the drive next.",
    inputSchema: { type: "object", properties: {} } },
  { name: "make_room", description: "Make room on the internal disk before a big install: idle model folders go to the external drive, least recently used first, until free_gb would be free (above the disk reserve). Never models kept internal, in use, or used within min_idle_h. Copies are checked before the internal copy is deleted, and a model on the drive comes back by itself when a request asks for it. Returns what was queued; follow it with storage_status (about 400 MB/s). dry_run: only say what would go.",
    inputSchema: { type: "object", required: ["free_gb"], properties: {
      free_gb: { type: "number", description: "GB that should be free on the internal disk, e.g. 80 for a 71 GB download" },
      min_idle_h: { type: "number", description: "Only folders unused for at least this many hours (default 1)" },
      dry_run: { type: "boolean" } } } },
  { name: "move_model", description: "Move one model's folders to the external drive (to: drive) or back to the internal disk (to: internal), now. Follow it with storage_status.",
    inputSchema: { type: "object", required: ["model", "to"], properties: { model: { type: "string", description: "mux model id, e.g. ltx-2.3-22b" }, to: { type: "string", enum: ["drive", "internal"] } } } },
  { name: "cancel_job", description: "Stop a running job (its whole process group: SIGTERM, then SIGKILL after 10 s).",
    inputSchema: { type: "object", required: ["id"], properties: { id: { type: "string" } } } },
];

const INSTRUCTIONS = `mux operations on the owner's Mac Studio. To install or change something there: commit the deploy script to mux's main (fast-forward only) and push, then mac_status, run_deploy, and job_status until it ends. Short of disk for a download: make_room first (storage_status shows the moves) (poll every minute or so; a model download takes long). Read a failure's log before you change anything. One job per lane (download, gpu, light; exclusive runs alone): a busy lane answers 409 with the job in it, so wait for it (job_status); do not cancel someone else's job unless it is plainly stuck.`;

type Rpc = { jsonrpc?: string; id?: string | number | null; method?: string; params?: Record<string, unknown> };

export function registerMcp(app: FastifyInstance) {
  // mux's own admin API, as the tools see it: the node's job runner, or on Railway the forward to it.
  const admin = async (method: string, path: string, body?: unknown) => {
    const r = await app.inject({ method: method as "GET", url: `/api/admin${path}`, headers: { authorization: `Bearer ${config.adminToken}` }, ...(body !== undefined ? { payload: body as object } : {}) });
    let json: unknown; try { json = r.json(); } catch { json = { error: r.body }; }
    return { ok: r.statusCode < 400, json };
  };
  const enc = encodeURIComponent;

  async function call(name: string, a: Record<string, unknown>, key: OpsKey) {
    const by = `ops key ${key.prefix} (${key.name})`;
    switch (name) {
      case "mac_status": return admin("GET", "/ops/mac");
      case "list_deploy_scripts": return admin("GET", "/ops/scripts");
      case "run_deploy": return admin("POST", "/ops/jobs", { script: a.script, args: a.args, env: a.env, min_free_gb: a.min_free_gb, by });
      case "job_status": {
        const j = await admin("GET", a.id ? `/ops/jobs/${enc(String(a.id))}` : "/ops/jobs/latest");
        if (!j.ok) return j;
        const log = await admin("GET", `/ops/jobs/${enc((j.json as { id: string }).id)}/log?lines=${Number(a.lines ?? 60) || 60}`);
        return { ok: true, json: { ...(j.json as object), log: log.ok ? (log.json as { text: string }).text : null } };
      }
      case "job_log": return admin("GET", `/ops/jobs/${enc(String(a.id ?? ""))}/log?offset=${Number(a.offset ?? 0) || 0}`);
      case "list_jobs": return admin("GET", `/ops/jobs?limit=${Number(a.limit ?? 20) || 20}`);
      case "storage_status": return admin("GET", "/ops/storage");
      case "make_room": return admin("POST", "/ops/storage/make-room", { free_gb: a.free_gb, min_idle_h: a.min_idle_h, dry_run: a.dry_run, by });
      case "move_model": {
        const dir = a.to === "drive" ? "out" : a.to === "internal" ? "in" : null;
        if (!dir) return { ok: false, json: { error: "to: drive or internal" } };
        return admin("POST", `/ops/storage/models/${enc(String(a.model ?? ""))}/${dir}`, { by });
      }
      case "cancel_job": return admin("POST", `/ops/jobs/${enc(String(a.id ?? ""))}/cancel`, { by });
      default: return null;
    }
  }

  async function handle(m: Rpc, key: OpsKey): Promise<object | null> {
    const ok = (result: unknown) => ({ jsonrpc: "2.0", id: m.id ?? null, result });
    const err = (code: number, message: string) => ({ jsonrpc: "2.0", id: m.id ?? null, error: { code, message } });
    if (m.id === undefined) return null; // a notification (notifications/initialized, cancelled): nothing to answer
    switch (m.method) {
      case "initialize": {
        const asked = String(m.params?.protocolVersion ?? "");
        return ok({ protocolVersion: PROTOCOLS.includes(asked) ? asked : PROTOCOLS[0], capabilities: { tools: { listChanged: false } },
          serverInfo: { name: "mux-ops", title: "mux operations (Mac Studio)", version: "1" }, instructions: INSTRUCTIONS });
      }
      case "ping": return ok({});
      case "tools/list": return ok({ tools: TOOLS });
      case "tools/call": {
        const name = String(m.params?.name ?? "");
        const r = await call(name, (m.params?.arguments ?? {}) as Record<string, unknown>, key).catch((e) => ({ ok: false, json: { error: (e as Error).message } }));
        if (!r) return err(-32602, `unknown tool ${name}`);
        return ok({ content: [{ type: "text", text: JSON.stringify(r.json, null, 2) }], isError: !r.ok });
      }
      default: return err(-32601, `method not found: ${m.method}`);
    }
  }

  app.post("/mcp", async (req: FastifyRequest, reply: FastifyReply) => {
    const key = opsKey((req.headers.authorization ?? "").replace(/^Bearer\s+/i, ""));
    if (!key) return reply.code(401).header("www-authenticate", 'Bearer realm="mux-ops"').send({ error: "an operations key (mux-ops-…) is required: the owner makes one with POST /api/admin/ops/keys" });
    const body = req.body as Rpc | Rpc[];
    if (!body || typeof body !== "object") return reply.code(400).send({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } });
    if (Array.isArray(body)) {
      const out = (await Promise.all(body.map((m) => handle(m, key)))).filter(Boolean);
      return out.length ? reply.send(out) : reply.code(202).send();
    }
    const out = await handle(body, key);
    return out ? reply.send(out) : reply.code(202).send();
  });
  // No server-sent stream and no sessions: GET and DELETE are not offered (the spec allows 405).
  app.get("/mcp", async (req, reply) => reply.code(405).header("allow", "POST").send({ error: "POST JSON-RPC to /mcp" }));
  app.delete("/mcp", async (req, reply) => reply.code(405).header("allow", "POST").send({ error: "no sessions" }));
}
