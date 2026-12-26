import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import Database from "better-sqlite3";

// A LoRA table made before `adult` and `notes` existed (the Mac's, 2026-12-26: adding the wan-adult set failed with
// "table loras has no column named notes"): loading the library adds both, and the old rows keep their values.
const dir = mkdtempSync(join(tmpdir(), "mux-loras-old-"));
process.env.MUX_HOME = dir;
process.env.MUX_DB = join(dir, "mux.db");
const old = new Database(process.env.MUX_DB);
old.exec(`CREATE TABLE loras (id TEXT PRIMARY KEY, name TEXT NOT NULL, family TEXT NOT NULL DEFAULT '', routes TEXT NOT NULL DEFAULT '[]',
  kind TEXT NOT NULL DEFAULT 'other', licence TEXT NOT NULL DEFAULT '', credit TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '',
  revision TEXT, trigger_words TEXT NOT NULL DEFAULT '[]', default_scale REAL NOT NULL DEFAULT 1, size_bytes INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '', owner TEXT, tenants TEXT, status TEXT NOT NULL DEFAULT 'ready', error TEXT, added_at INTEGER NOT NULL)`);
old.prepare("INSERT INTO loras (id, name, added_at) VALUES ('camera-dolly', 'Dolly', 1)").run();
old.close();

test("an older loras table gets adult and notes, and keeps its rows", async () => {
  await import("../src/loras.js");
  const db = new Database(process.env.MUX_DB!);
  const cols = (db.prepare("PRAGMA table_info(loras)").all() as { name: string }[]).map((c) => c.name);
  assert.ok(cols.includes("notes") && cols.includes("adult"), cols.join(","));
  assert.deepEqual(db.prepare("SELECT name, notes, adult FROM loras WHERE id = 'camera-dolly'").get(), { name: "Dolly", notes: "", adult: 0 });
});
