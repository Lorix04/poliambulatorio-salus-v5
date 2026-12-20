// R01-BL-22 / Q05: the bounded wait covers every authenticated write, so every screen that explains a 409 must know
// LOCK_WAIT_TIMEOUT: nothing was registered, nothing is in conflict, the same command may be sent again by the user.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { bookingFailure, commandFailure, contactSaveFailure, portalFailure, rectificationFailure } from "../frontend/v2/js/reception-logic.mjs";
import { patientBookingOutcome, profileSaveFailure } from "../frontend/v2/js/patient-logic.mjs";

const BUSY = Object.assign(new Error("x"), { status: 409, code: "LOCK_WAIT_TIMEOUT" });
const WAIT = /Un’altra operazione stava usando gli stessi dati.*Attendi qualche secondo/;

test("the texts of Reception and Patient say that another operation held the data", () => {
  for (const text of [commandFailure(BUSY), rectificationFailure(BUSY), contactSaveFailure(BUSY), profileSaveFailure(BUSY), ...["invite", "relink", "revoke"].map((action) => portalFailure(BUSY, action))]) assert.match(text, WAIT);
  const booking = bookingFailure(BUSY);
  assert.match(booking.message, WAIT); assert.equal(booking.clearSlot, false, "the slot was not taken by anyone: it stays chosen");
  const patient = patientBookingOutcome(BUSY);
  assert.match(patient.text, WAIT); assert.equal(patient.kind, "in-progress", "the same key is kept for the next click");
});

test("too many requests are named by the appointment commands", () => {
  assert.match(commandFailure({ status: 429, code: "RATE_LIMITED" }), /Troppe richieste in poco tempo/);
  assert.match(bookingFailure({ status: 429, code: "RATE_LIMITED" }).message, /Troppe richieste in poco tempo/);
});

test("a given up wait is not a conflict; every other 409 is", async () => {
  const { isConflict } = await import("../frontend/v2/js/manager-logic.mjs");
  assert.equal(isConflict(BUSY), false);
  for (const code of ["RESOURCE_CONFLICT", "INVALID_STATE_TRANSITION", undefined]) assert.equal(isConflict({ status: 409, code }), true);
  assert.equal(isConflict({ status: 412 }), false);
});

test("the availability rules and the pages name the given up wait before they read a 409 as a conflict", async () => {
  const { deactivationError } = await import("../frontend/v2/js/availability-rule-list.mjs");
  assert.match(deactivationError(BUSY), WAIT);
  const source = (page) => readFile(new URL(`../frontend/v2/js/${page}.mjs`, import.meta.url), "utf8");
  const reception = await source("reception-pages");
  // C10.2 B (BL-C101-03): the registration now decides through reception-logic patientCreateFailure (was, inline:
  // `if (isConflict(error)) showFiscalCodeError()`); the same intent is checked there: a given up wait is never the
  // fiscal-code conflict and keeps the wait text (frontend_c102_in_progress.test.mjs covers the in-progress answer).
  assert.match(reception, /const failed = patientCreateFailure\(error\);\n\s*if \(failed\.duplicate\) showFiscalCodeError\(\)/);
  const { patientCreateFailure } = await import("../frontend/v2/js/reception-logic.mjs");
  assert.equal(patientCreateFailure(BUSY).duplicate, false);
  assert.match(patientCreateFailure(BUSY).text, WAIT);
  assert.match(reception, /commandOutcome\(error\) !== "busy" && \(error\.status === 404 \|\| error\.status === 409\)\) \{ report\("Invito non inviato"/);
  for (const title of ["Ricollegamento non avviato", "Revoca non eseguita"]) {
    assert.match(reception, new RegExp(`=== "busy"\\) throw error;[^\\n]*\\n\\s*if \\(error\\.status === 404 \\|\\| error\\.status === 409\\) \\{ report\\("${title}"`));
  }
  assert.match(await source("patient-pages"), /=== "busy"\) \{ showSaveOutcome\([^\n]*\n\s*showSaveOutcome\(error\.status === 412/);
  assert.match(await source("doctor-pages"), /errorMessage: \(error\) => isConflict\(error\) \? "L’accesso non può essere invalidato/);
});
