// C04 D5: Patient appointments — the 24 h change window is explained in text instead of offering actions the server
// refuses (BOOKING_WINDOW_CLOSED), the tabs are distinct, and there are no decorative controls (C04-F13/F15/F20).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { appointmentTabs, patientChangeWindow } from "../frontend/v2/js/patient-logic.mjs";

const at = (iso) => Date.parse(iso);
const visit = (status, starts_at) => ({ public_id: `${status}-${starts_at}`, status, starts_at });

// C10.2 A (owner decision D-C101-01 option B): the instant is the server's, carried by patient_change_window and evaluated
// with the command predicate; the browser no longer passes its own clock. Same three facts as before: open at exactly 24 h,
// closed one second later with the reason, nothing offered for a visit that is not BOOKED.
test("the change window follows the server rule: allowed until 24 hours before the visit", () => {
  const row = visit("BOOKED", "2026-12-10T09:00:00Z");
  const answer = (open, evaluated) => ({ ...row, patient_change_window: { open, closes_at: "2026-12-09T09:00:00+00:00", evaluated_at: evaluated } });
  const exact = patientChangeWindow(answer(true, "2026-12-09T09:00:00+00:00"));
  assert.equal(exact.allowed, true); assert.equal(exact.reason, null);
  const late = patientChangeWindow(answer(false, "2026-12-09T09:00:01+00:00"));
  assert.equal(late.allowed, false);
  assert.match(late.reason, /24 ore/);
  assert.match(late.reason, /segreteria/);
  // a visit that is not BOOKED offers nothing and needs no explanation
  const cancelled = patientChangeWindow({ ...visit("CANCELLED", "2026-12-20T09:00:00Z"), patient_change_window: null });
  assert.equal(cancelled.allowed, false); assert.equal(cancelled.reason, null);
});

test("tabs: upcoming, past and all are three different views", () => {
  const now = at("2026-12-07T12:00:00Z");
  const rows = [visit("BOOKED", "2026-12-08T09:00:00Z"), visit("BOOKED", "2026-12-20T09:00:00Z"), visit("FULFILLED", "2026-12-01T09:00:00Z"),
    visit("CANCELLED", "2026-12-15T09:00:00Z"), visit("BOOKED", "2026-12-02T09:00:00Z")];
  const tabs = appointmentTabs(rows, now);
  assert.deepEqual(tabs.upcoming.map((r) => r.starts_at), ["2026-12-08T09:00:00Z", "2026-12-20T09:00:00Z"]);
  // past and cancelled visits, newest first
  assert.deepEqual(tabs.past.map((r) => r.starts_at), ["2026-12-15T09:00:00Z", "2026-12-02T09:00:00Z", "2026-12-01T09:00:00Z"]);
  assert.deepEqual(tabs.groups("upcoming").map(([title]) => title), ["Prossimi appuntamenti"]);
  assert.deepEqual(tabs.groups("past").map(([title]) => title), ["Visite passate e annullate"]);
  assert.deepEqual(tabs.groups("all").map(([title]) => title), ["Prossimi appuntamenti", "Visite passate e annullate"]);
  assert.equal(tabs.upcoming.length + tabs.past.length, rows.length);
});

test("the appointment pages have no decorative or disabled-only controls", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.equal(source.includes("patient-more-button"), false);
  assert.equal(source.includes("\"+  Prenota una visita\""), false);
  assert.equal(source.includes("Spostamento non disponibile per questo appuntamento"), false);
  assert.equal(source.includes("Annullamento non disponibile per questo appuntamento"), false);
  assert.match(source, /patientChangeWindow\(/);
  assert.match(source, /appointmentTabs\(/);
});

test("C04-F40: after a reschedule or a cancellation the Patient detail confirms it and moves focus to the notice", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const page = source.slice(source.indexOf("export function patientAppointment("), source.indexOf("load(); return node;", source.indexOf("export function patientAppointment(")));
  assert.match(page, /const load = async \(notice\) =>/);
  assert.match(page, /onSuccess: \(\) => load\("Appuntamento spostato\. Il nuovo orario è indicato qui sotto\."\)/);
  assert.match(page, /await scheduling\.cancel\("PATIENT_REQUEST"\); await load\("Appuntamento annullato\."\);/);
  assert.match(page, /if \(notice\) \{ const done = alertBox\(notice, "success"\); done\.tabIndex = -1; body\.prepend\(done\); done\.scrollIntoView\?\.\(\{ block: "start" \}\);[^\n]*\n\s*setTimeout\(\(\) => \{ if \(done\.isConnected\) done\.focus\(\); \}, 0\); \}/);
  // the confirmation dialog is still modal while load() runs: focusing outside it is blocked until it closes
  // review R4: if the refresh fails after a successful command, the outcome stays on screen and the retry keeps it
  assert.match(page, /catch \(error\) \{ body\.replaceChildren\(\.\.\.\(notice \? \[alertBox\(notice, "success"\)\] : \[\]\), serviceError\(error, \(\) => load\(notice\)\)\); \}/);
});

test("C04-F12: the route announcement follows a late h1 too (C04.1 F48: the tab title is static)", () => {
  const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");
  assert.match(app, /followLateHeading\(\{ root, signal, onHeading: announceRoute \}\)/);
});

test("C04-F45: the fixed reason in a confirmation dialog is plain text, not drawn as an input", () => {
  // review R6: every stylesheet, and every property that draws a field (border longhands, shadow, outline, background)
  const dir = new URL("../frontend/v2/styles/", import.meta.url);
  const rules = fs.readdirSync(dir).filter((name) => name.endsWith(".css")).flatMap((name) =>
    [...fs.readFileSync(new URL(name, dir), "utf8").matchAll(/([^{}]*\.state-dialog__reason p[^{}]*)\{([^}]*)\}/g)].map((m) => m[2]));
  assert.ok(rules.length > 0);
  for (const body of rules) assert.equal(/(^|;)\s*(border(-[a-z-]+)?|box-shadow|outline|background(-color)?)\s*:/.test(body), false, body);
});
