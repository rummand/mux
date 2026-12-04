import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "mux-named-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
process.env.MUX_PORT = "1";
const { decide } = await import("../src/router/select.js");
const { upsertModel, upsertRoute } = await import("../src/models.js");
const { getTenant, upsertTenant } = await import("../src/tenants.js");

// 2026-12-04: the IDE asked for `whisper` by name; its server was down and nothing stood behind it (503), because the
// backup route was looked up as "transcription" while the route is called `transcribe`.
test("a speech model named outright has its kind's route behind it", () => {
  upsertModel({ id: "whisper", backend: "external", kind: "transcription", base_url: "http://127.0.0.1:8310/v1" });
  upsertModel({ id: "whisper-turbo", backend: "external", kind: "transcription", base_url: "http://127.0.0.1:9/v1" });
  upsertModel({ id: "roest-v3", backend: "external", kind: "transcription", base_url: "http://127.0.0.1:9/v1" });
  upsertRoute({ name: "transcribe", kind: "transcription", strategy: "priority", candidates: ["whisper-turbo", "roest-v3", "whisper"] });
  upsertModel({ id: "piper-da", backend: "external", kind: "speech", base_url: "http://127.0.0.1:8311/v1" });
  upsertModel({ id: "kokoro", backend: "external", kind: "speech", base_url: "http://127.0.0.1:9/v1" });
  upsertRoute({ name: "speak", kind: "speech", strategy: "priority", candidates: ["piper-da", "kokoro"] });
  upsertTenant({ id: "ide", name: "IDE" } as never);
  const t = getTenant("ide")!;
  assert.deepEqual(decide(t, "whisper", "transcription", null).candidates.map((m) => m.id), ["whisper", "whisper-turbo", "roest-v3"]);
  assert.deepEqual(decide(t, "kokoro", "speech", null).candidates.map((m) => m.id), ["kokoro", "piper-da"]);
});
