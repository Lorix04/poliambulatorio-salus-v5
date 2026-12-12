// C05.1 FE-69: the Doctor worklists ask the server for exactly the rows they show (date/status/order filters, real
// pagination) instead of downloading every assigned encounter and filtering in the browser.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { accessesQuery, todayWorklistQuery } from "../frontend/v2/js/doctor-logic.mjs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";

test("FE-69: today's worklist asks for the Rome local day, open statuses, start order", () => {
  // 23:30 UTC on 31 Oct 2026 is already 1 Nov in Rome (CET, UTC+1): the local day decides.
  assert.deepEqual(todayWorklistQuery(new Date("2026-10-31T23:30:00Z")),
    { local_date: "2026-11-01", status: ["PLANNED", "IN_PROGRESS"], order: "starts_at" });
  assert.equal(todayWorklistQuery(new Date("2026-08-31T21:59:00Z")).local_date, "2026-08-31");  // 23:59 CEST
  assert.equal(todayWorklistQuery(new Date("2026-08-31T22:00:00Z")).local_date, "2026-09-01");  // 00:00 CEST
});

test("FE-69: the accesses list is paginated by the server, most recent first", () => {
  assert.deepEqual(accessesQuery(), { order: "-starts_at" });
});

test("FE-69: the api client repeats the status parameter and keeps the legacy call unchanged", async () => {
  const urls = [];
  const api = createApiClient({ getCsrfToken: () => "c", fetchImpl: async (url) => { urls.push(url); return { ok: true, status: 200, headers: new Headers(), json: async () => ({ items: [], total: 0 }) }; } });
  await api.listEncounters(2, 25, { local_date: "2026-11-01", status: ["PLANNED", "IN_PROGRESS"], order: "starts_at" });
  await api.listEncounters(1, 100);
  assert.equal(urls[0], "/api/v2/encounters?page=2&page_size=25&local_date=2026-11-01&status=PLANNED&status=IN_PROGRESS&order=starts_at");
  assert.equal(urls[1], "/api/v2/encounters?page=1&page_size=100");
});

test("FE-69: the Doctor today and accesses pages no longer collect every encounter page", async () => {
  const source = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  const today = source.slice(source.indexOf("export function doctorTodayPage"), source.indexOf("export function doctorAccessesPage"));
  assert.doesNotMatch(today, /collectAllPages\(\(page, size\) => api\.listEncounters\(page, size\)\)/);
  assert.match(today, /todayWorklistQuery\(/);
  assert.match(today, /accessesQuery\(/);
  assert.match(today, /pagination\(/);
});
