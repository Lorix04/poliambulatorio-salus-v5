// C11 calendar (owner design 2026-12-20): month grid logic of date-picker.mjs and its use in the Reception booking.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { calendarMonth, monthTitle, shiftDate, stripDayLabel } from "../frontend/v2/js/date-picker.mjs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");

test("calendar: the month title is «Gennaio 2027», capitalised", () => {
  assert.equal(monthTitle("2027-01"), "Gennaio 2027");
  assert.equal(monthTitle("2026-12"), "Dicembre 2026");
});

test("calendar: weeks start on Monday, days are two digits, blanks outside the month", () => {
  const month = calendarMonth("2027-01", { min: "2027-01-03", selected: "2027-01-03", available: new Set(["2027-01-03", "2027-01-10"]) });
  assert.equal(month.weeks.length, 5);
  // 1 January 2027 is a Friday: Mon..Thu are blank
  assert.deepEqual(month.weeks[0].slice(0, 4), [null, null, null, null]);
  assert.deepEqual(month.weeks[0].slice(4).map((day) => day.label), ["01", "02", "03"]);
  const byDate = new Map(month.weeks.flat().filter(Boolean).map((day) => [day.date, day]));
  assert.equal(byDate.get("2027-01-03").weekday, 6);                     // Sunday column (accent)
  assert.deepEqual(pick(byDate.get("2027-01-02")), { disabled: true, selected: false, available: false, unavailable: false });   // past
  assert.deepEqual(pick(byDate.get("2027-01-03")), { disabled: false, selected: true, available: true, unavailable: false });
  assert.deepEqual(pick(byDate.get("2027-01-04")), { disabled: false, selected: false, available: false, unavailable: true });  // muted, still clickable
  assert.equal(byDate.get("2027-01-10").name, "domenica 10 gennaio 2027, disponibile");
  assert.equal(byDate.get("2027-01-04").name, "lunedì 4 gennaio 2027");
  assert.equal(month.weeks.at(-1).filter(Boolean).at(-1).label, "31");
});

test("calendar: while availability is unknown no day is muted and none has a dot", () => {
  const month = calendarMonth("2027-01", { min: "2027-01-01", selected: null, available: null });
  for (const day of month.weeks.flat().filter(Boolean)) assert.equal(day.available || day.unavailable, false);
});

test("calendar: keyboard moves by day, week and month across month and year borders", () => {
  assert.equal(shiftDate("2026-12-31", 1), "2027-01-01");
  assert.equal(shiftDate("2027-01-03", -7), "2026-12-27");
  assert.equal(shiftDate("2027-01-31", 0, 1), "2027-02-28");             // PageDown keeps the day when it exists
  assert.equal(shiftDate("2027-03-31", 0, -1), "2027-02-28");
});

test("D-FIG-10: the date strip always shows the year", () => {
  assert.deepEqual(stripDayLabel("2027-01-03"), { day: "03 gen 2027", weekday: "dom" });
});

test("calendar: one call for the days of a month (GET /availability/days), used by the Reception booking", async () => {
  const urls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf", fetchImpl: async (url) => { urls.push(String(url)); return new Response(JSON.stringify({ days: ["2027-01-03"] }), { status: 200, headers: { "Content-Type": "application/json" } }); } });
  const result = await api.availabilityDays({ service_public_id: "s", location_public_id: "l", date_from: "2027-01-01", date_to: "2027-01-31" });
  assert.deepEqual(result.payload.days, ["2027-01-03"]);
  assert.match(urls[0], /\/api\/v2\/availability\/days\?service_public_id=s&location_public_id=l&date_from=2027-01-01&date_to=2027-01-31/);
  const workflow = read("../frontend/v2/js/workflow-pages.mjs");
  assert.match(workflow, /datePicker\(\{/);
  assert.match(workflow, /api\.availabilityDays\(\{ \.\.\.filters\(from\), date_to: to \}\)\)\.payload\.days/);
  const picker = read("../frontend/v2/js/date-picker.mjs");
  for (const token of ['role: "dialog"', 'role: "grid"', '"Escape"', '"ArrowRight"', '"PageDown"', "aria-expanded", "sr-only"]) assert.ok(picker.includes(token), token);
});

function pick(day) { return { disabled: day.disabled, selected: day.selected, available: day.available, unavailable: day.unavailable }; }
