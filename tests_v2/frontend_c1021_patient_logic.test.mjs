// C10.2.1 EXT-C102-03 (Q-C102-01 B, Q-C102-03 A): pure rules of the Patient detail. Only server data are read: the started text
// compares two server instants (evaluated_at >= starts_at), never the browser clock; a re-read is «changed» when version, ETag,
// start or status differ from what the page was built on.
import assert from "node:assert/strict";
import test from "node:test";
import * as logic from "../frontend/v2/js/patient-logic.mjs";

const STARTED = "L’orario previsto per la visita è stato raggiunto. Contatta la segreteria del centro.";
const CLOSED = "Mancano meno di 24 ore alla visita: per spostarla o annullarla contatta la segreteria del centro.";
const STALE = "L’appuntamento è stato aggiornato. Ricarica i dettagli prima di continuare.";
const start = "2026-03-29T08:00:00Z";           // the Sunday of the change to summer time in Rome
const row = (evaluated, open, extra = {}) => ({ status: "BOOKED", starts_at: start, version: 3,
  patient_change_window: { open, closes_at: "2026-03-28T08:00:00Z", evaluated_at: evaluated }, ...extra });

test("BOOKED at or after the start (server instant): the dedicated text, nothing offered, no «Aggiorna»", () => {
  for (const evaluated of ["2026-03-29T08:00:00Z", "2026-03-29T08:00:00.001Z", "2026-03-30T10:00:00+02:00"]) {
    assert.deepEqual(logic.patientChangeWindow(row(evaluated, false)), { allowed: false, reason: STARTED, unknown: false, refreshInMs: null }, evaluated);
  }
  assert.equal(logic.PATIENT_STARTED_TEXT, STARTED);
});

test("one millisecond before the start keeps the 24-hour text; a future open window keeps its commands", () => {
  assert.equal(logic.patientChangeWindow(row("2026-03-29T07:59:59.999Z", false)).reason, CLOSED);
  assert.equal(logic.patientChangeWindow(row("2026-03-28T08:00:00Z", true)).allowed, true);
});

test("the started text never comes from the browser clock nor infers a no-show", () => {
  const source = logic.patientChangeWindow.toString();
  assert.doesNotMatch(source, /Date\.now|new Date\(\)/);
  assert.doesNotMatch(STARTED, /assen|no.?show/i);
  // not BOOKED (checked in, no-show, cancelled): no started text, the status speaks for itself
  for (const status of ["CHECKED_IN", "NO_SHOW", "CANCELLED"]) assert.equal(logic.patientChangeWindow(row("2026-03-29T09:00:00Z", false, { status })).reason, null);
});

test("an unreadable start is «unknown» (refresh), not «started»", () => {
  assert.equal(logic.patientChangeWindow(row("2026-03-29T09:00:00Z", false, { starts_at: "x" })).unknown, true);
});

test("changedSince: version, ETag, start or status differ -> changed; the same reading or a failed one -> unchanged", () => {
  const loaded = { version: 3, etag: '"3"', starts_at: start, status: "BOOKED" };
  assert.equal(logic.PATIENT_STALE_TEXT, STALE);
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: start, status: "BOOKED" }, '"3"'), false);
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: start, status: "BOOKED" }, null), false);
  assert.equal(logic.changedSince(loaded, { version: 4, starts_at: start, status: "BOOKED" }, '"3"'), true);
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: start, status: "BOOKED" }, '"4"'), true);
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: "2026-03-30T08:00:00Z", status: "BOOKED" }, '"3"'), true);
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: start, status: "CANCELLED" }, '"3"'), true);
  // the same instant written with another offset is the same start
  assert.equal(logic.changedSince(loaded, { version: 3, starts_at: "2026-03-29T10:00:00+02:00", status: "BOOKED" }, '"3"'), false);
  assert.equal(logic.changedSince(null, { version: 3 }, '"3"'), false);
});
