import { db } from "./db.js";

/**
 * A LoRA training holds the Mac's gpu lane while it runs (docs/lora-training.md): an ops job in the gpu or exclusive
 * lane is refused while one does (ops.ts startJob), and a training waits while such a job runs (lora-training.ts). Read
 * from the database, so it holds across a restart of mux (the trainer outlives it).
 */
export function trainingHold(): { id: string; name: string; status: string } | null {
  try {
    return (db.prepare("SELECT id, name, status FROM lora_trainings WHERE status IN ('checking', 'captioning', 'training', 'registering') ORDER BY started_at LIMIT 1")
      .get() as { id: string; name: string; status: string } | undefined) ?? null;
  } catch { return null; }   // no table yet: nothing trains
}
