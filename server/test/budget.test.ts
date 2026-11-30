import { test } from "node:test";
import assert from "node:assert/strict";

test("budgets: a daily USD cap refuses once today's paid spend reaches it; yesterday's spend does not count", async () => {
  const { db } = await import("../src/db.js");
  const { upsertTenant, createKey, getTenant } = await import("../src/tenants.js");
  const { check, LimitError, resetSpendCache } = await import("../src/router/limits.js");
  upsertTenant({ id: "daily-cap", name: "daily cap", daily_usd_budget: 2, monthly_usd_budget: 100 });
  const t = getTenant("daily-cap")!;
  assert.equal(t.daily_usd_budget, 2);
  const { record: key } = createKey("daily-cap", "k");
  const put = db.prepare("INSERT INTO requests(id, ts, tenant_id, endpoint, status, cost_usd) VALUES(?, ?, ?, 'openai.chat', 200, ?)");
  const today = new Date(); today.setHours(0, 30, 0, 0);
  const yesterday = new Date(today.getTime() - 86_400_000);

  put.run("r-yesterday", yesterday.getTime(), "daily-cap", 5); // over the cap, but yesterday
  resetSpendCache();
  assert.doesNotThrow(() => check(t, key));

  put.run("r-today-1", today.getTime(), "daily-cap", 1.5);
  resetSpendCache();
  assert.doesNotThrow(() => check(t, key));

  put.run("r-today-2", today.getTime() + 1000, "daily-cap", 0.6); // 2.1 today
  resetSpendCache();
  assert.throws(() => check(t, key), (e: unknown) => e instanceof LimitError && e.type === "budget_exceeded" && /a day/.test(e.message) && e.retryAfterS >= 60);

  // No daily cap: the monthly one still holds, and 7.1 this month is under 100
  upsertTenant({ id: "daily-cap", daily_usd_budget: 0 });
  resetSpendCache();
  assert.doesNotThrow(() => check(getTenant("daily-cap")!, key));
});
