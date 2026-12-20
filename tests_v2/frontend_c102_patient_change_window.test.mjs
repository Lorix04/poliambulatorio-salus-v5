// C10.2 A (D-C101-01 option B): the Patient detail follows the server's answer (patient_change_window, evaluated on the
// server clock) and never its own clock. Missing data asks to refresh instead of claiming the window is closed; the only
// automatic re-reads are one timer derived from server instants and a throttled return to the tab, both bounded.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { patientChangeWindow, PATIENT_WINDOW_LIMITS } from "../frontend/v2/js/patient-logic.mjs";

const booked = (window) => ({ public_id: "a1", status: "BOOKED", starts_at: "2027-01-10T09:00:00Z", patient_change_window: window });
const server = (open, closes, evaluated) => ({ open, closes_at: closes, evaluated_at: evaluated });

test("the browser clock never decides: a skewed Date.now gives the server's answer", (t) => {
  for (const skew of [-120_000, 0, 120_000, -86_400_000 * 3, 86_400_000 * 3]) {
    t.mock.method(Date, "now", () => Date.parse("2027-01-09T09:00:00Z") + skew);
    assert.equal(patientChangeWindow(booked(server(true, "2027-01-09T09:00:00+00:00", "2027-01-09T09:00:00+00:00"))).allowed, true, String(skew));
    assert.equal(patientChangeWindow(booked(server(false, "2027-01-09T09:00:00+00:00", "2027-01-09T09:00:01+00:00"))).allowed, false, String(skew));
    t.mock.restoreAll();
  }
});

test("exactly 24 hours: open, and the re-read is scheduled just after the server threshold", () => {
  const result = patientChangeWindow(booked(server(true, "2027-01-09T09:00:00+00:00", "2027-01-09T09:00:00+00:00")));
  assert.deepEqual(result, { allowed: true, reason: null, unknown: false, refreshInMs: PATIENT_WINDOW_LIMITS.afterThresholdMs });
});

test("inside 24 hours: the reason is shown and nothing is re-read automatically", () => {
  const result = patientChangeWindow(booked(server(false, "2027-01-09T09:00:00+00:00", "2027-01-09T09:00:01+00:00")));
  assert.equal(result.allowed, false); assert.equal(result.unknown, false); assert.equal(result.refreshInMs, null);
  assert.match(result.reason, /Mancano meno di 24 ore/); assert.match(result.reason, /segreteria/);
});

test("the remaining time is a difference of server instants, also across a DST change", () => {
  // 2027-03-28 spring forward in Rome: offsets differ, instants decide.
  // C10.2.1 (DECISIONS_C10_2_1 §3): the visit starts 24 h after closes_at, as the server computes it (the shared fixture started on
  // 2027-01-10, before this evaluation, which the started rule of Q-C102-03 now reports).
  const result = patientChangeWindow({ ...booked(server(true, "2027-03-27T09:00:00+01:00", "2027-03-27T09:59:58+02:00")), starts_at: "2027-03-28T08:00:00Z" });
  assert.equal(result.refreshInMs, 2000 + PATIENT_WINDOW_LIMITS.afterThresholdMs);
});

test("a far threshold schedules no timer (setTimeout would overflow); the tab return still re-reads", () => {
  const result = patientChangeWindow(booked(server(true, "2027-03-01T09:00:00+00:00", "2027-01-01T09:00:00+00:00")));
  assert.equal(result.allowed, true); assert.equal(result.refreshInMs, null);
});

test("missing or malformed server data asks to refresh and never claims the window is closed", () => {
  for (const window of [undefined, null, {}, { open: "yes", closes_at: "2027-01-09T09:00:00Z", evaluated_at: "2027-01-09T08:00:00Z" },
    { open: true, closes_at: "not a date", evaluated_at: "2027-01-09T08:00:00Z" }, { open: false, closes_at: "2027-01-09T09:00:00Z" }]) {
    const result = patientChangeWindow(booked(window));
    assert.equal(result.allowed, false, JSON.stringify(window)); assert.equal(result.unknown, true);
    assert.match(result.reason, /Aggiorna/); assert.doesNotMatch(result.reason, /Mancano meno di 24 ore/);
  }
});

test("a visit that is not BOOKED offers nothing and needs no explanation", () => {
  for (const status of ["CANCELLED", "CHECKED_IN", "FULFILLED", "NO_SHOW"]) {
    assert.deepEqual(patientChangeWindow({ status, starts_at: "2027-01-10T09:00:00Z", patient_change_window: null }),
      { allowed: false, reason: null, unknown: false, refreshInMs: null });
  }
});

test("limits: one bounded timer chain and a throttled tab return", () => {
  assert.equal(PATIENT_WINDOW_LIMITS.afterThresholdMs, 1000);
  assert.ok(PATIENT_WINDOW_LIMITS.maxAutomaticReads >= 1 && PATIENT_WINDOW_LIMITS.maxAutomaticReads <= 5);
  assert.ok(PATIENT_WINDOW_LIMITS.returnThrottleMs >= 10_000);
});

test("the Patient detail page re-reads without touching the command state and without its own clock", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const start = source.indexOf("export function patientAppointment(");
  const page = source.slice(start, source.indexOf("\nexport function", start + 10));
  assert.doesNotMatch(page, /Date\.now\(|new Date\(\)/);               // no browser clock in the decision or its timers
  // C10.2.1 (DECISIONS_C10_2_1 §3): the re-read passes the background marker (EXT-C102-01); it is still api.getAppointment.
  assert.match(page, /api\.getAppointment\(id, \{ background \}\)/);  // re-read: scheduling.load would replace the If-Match ETag
  assert.doesNotMatch(page.slice(page.indexOf("refreshControls = async")), /scheduling\.load\(/);
  // C10.2.1 review R1021-13: the re-read itself calls no load() at all (load replaces the ETag the commands use)
  const reread = page.slice(page.indexOf("refreshControls = async"), page.indexOf("renderControls(row); drawn = true;"));
  assert.ok(reread.length > 100, "re-read slice found");
  assert.doesNotMatch(reread, /\bload\(/);
  assert.match(page, /visibilitychange/);
  assert.match(page, /signal/);                                       // timer and listener end with the route
  const logic = fs.readFileSync(new URL("../frontend/v2/js/patient-logic.mjs", import.meta.url), "utf8");
  const rule = logic.slice(logic.indexOf("export function patientChangeWindow("), logic.indexOf("\n}\n", logic.indexOf("export function patientChangeWindow(")));
  assert.doesNotMatch(rule, /Date\.now|new Date\(\)/);
});

test("review F1/F3 (source contract, STATIC): only the latest re-read is drawn and an unchanged action area is not re-inserted", () => {
  const pages = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const body = pages.slice(pages.indexOf("export function patientAppointment("), pages.indexOf("export function patientReports("));
  assert.match(body, /const mine = \+\+reads;/);
  assert.match(body, /if \(mine === reads && !signal\?\.aborted && controls\.isConnected\) renderControls\(fresh\);/);
  assert.match(body, /before\.some\(\(child, index\) => child !== children\[index\]\)\) controls\.replaceChildren\(\.\.\.children\)/);
});
