// C05.2 ADR-048 A-D (verify, correct, invalidate, resolve) — pure Doctor logic and the review follow-ups:
// RV04 CS-A1 (assessment from a later-invalidated encounter: flagged «Da verificare», never hidden), CS-A3 (provenance
// is a separate label), CS-A5 (history text), CS-A11 / advisor point 4 (412 after an uncertain outcome is reconciled
// against the re-read state, never worded as «another session»).
import test from "node:test";
import assert from "node:assert/strict";
import {
  ASSERTION_VERIFICATION_METHODS, assertionActions, assertionEtag, assessmentFailure, assessmentReconcile,
  assertionProvenance, historyEntryText,
} from "../frontend/v2/js/doctor-assertion-logic.mjs";
import { allergyAlerts, allergyTier, assertionStatusCode } from "../frontend/v2/js/clinical-projections.mjs";

const live = { status: "IN_PROGRESS", public_id: "enc-1" };
const row = (extra = {}) => ({ public_id: "a1", version: 1, status: "ACTIVE", verification_status: "UNCONFIRMED", assertion: "PRESENT",
  verification_required: false, source_encounter_invalidated: false, assessment_encounter_invalidated: false, history: [], ...extra });

test("C05.2 actions mirror the server rules (allergies)", () => {
  assert.deepEqual(assertionActions("allergies", row(), live), ["verify", "correct", "resolve", "invalidate"]);
  assert.deepEqual(assertionActions("allergies", row({ verification_status: "CONFIRMED" }), live), ["correct", "resolve", "invalidate"]);
  assert.deepEqual(assertionActions("allergies", row({ verification_required: true }), live), ["verify", "invalidate"]);  // verification first
  assert.deepEqual(assertionActions("allergies", row({ assertion: "KNOWN_ABSENT" }), live), ["correct", "invalidate"]);  // no verify/resolve without PRESENT
  assert.deepEqual(assertionActions("allergies", row({ verification_status: "REFUTED" }), live), ["invalidate"]);
  assert.deepEqual(assertionActions("allergies", row({ status: "RESOLVED" }), live), ["invalidate"]);
  for (const status of ["SUPERSEDED", "ENTERED_IN_ERROR"]) assert.deepEqual(assertionActions("allergies", row({ status }), live), []);
});

test("C05.2 actions: problems/medications verify without polarity; nothing outside an IN_PROGRESS encounter", () => {
  assert.deepEqual(assertionActions("problems", row({ assertion: null }), live), ["verify", "correct", "resolve", "invalidate"]);
  assert.deepEqual(assertionActions("medications", row({ assertion: null, verification_required: true }), live), ["verify", "invalidate"]);
  assert.deepEqual(assertionActions("problems", row({ assertion: null }), { status: "COMPLETED" }), []);
});

test("C05.2 If-Match tag names the kind, the public id and the version read", () => {
  assert.equal(assertionEtag("allergies", row({ version: 3 })), '"allergy:a1:3"');
  assert.equal(assertionEtag("problems", row()), '"problem:a1:1"');
  assert.equal(assertionEtag("medications", row()), '"medication:a1:1"');
});

test("C05.2 closed verification methods (QA/demo list, M2 pending)", () => {
  assert.deepEqual(ASSERTION_VERIFICATION_METHODS.map((m) => m.code), ["CLINICAL_HISTORY_REVIEW", "PATIENT_CONFIRMATION", "DOCUMENT_REVIEW"]);
});

test("C05.2 failures: 412 is a re-read, never «altra sessione»; uncertain outcomes are not retried blindly", () => {
  const stale = assessmentFailure({ status: 412 });
  assert.equal(stale.kind, "stale");
  assert.doesNotMatch(`${stale.message} ${stale.detail}`, /altra sessione/);
  assert.equal(assessmentFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }).kind, "conflict");
  assert.equal(assessmentFailure({ status: 404 }).kind, "gone");
  assert.equal(assessmentFailure({ status: 422 }).kind, "invalid");
  const lost = assessmentFailure({ status: 0 });
  assert.equal(lost.kind, "uncertain");
  assert.equal(lost.retrySafe, false);  // at-most-once by If-Match: re-read, do not resend
});

// C05.2-final EXT-C052-01 adaptation (documented): the original assertions pinned the defect («already» from the operation
// type and resulting state only, no data, no author, no version). The intent is kept — the intended request already
// recorded vs a different change, gone without a row, message «risulta già registrata» and a pointer to the history — with
// the data an exact reconcile needs (target_version = expected + 1, actor.is_self, same data). Full matrix in
// frontend_c052f_assessment_reconcile.test.mjs.
test("C05.2 reconciliation after 412: the intended state already recorded vs a different change", () => {
  const mine = (extra) => ({ target_version: 2, actor: { is_self: true }, ...extra });
  const at1 = { expectedVersion: 1 };
  const verified = row({ version: 2, verification_status: "CONFIRMED", history: [mine({ operation: "VERIFY", method_code: "DOCUMENT_REVIEW", to_verification: "CONFIRMED" })] });
  assert.equal(assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, verified, at1).kind, "already");
  assert.equal(assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "REFUTED" }, verified, at1).kind, "different");
  assert.equal(assessmentReconcile("invalidate", { reason_code: "DATA_ENTRY_ERROR" }, row({ version: 2, status: "ENTERED_IN_ERROR", history: [mine({ operation: "ENTER_IN_ERROR", reason_code: "DATA_ENTRY_ERROR" })] }), at1).kind, "already");
  assert.equal(assessmentReconcile("resolve", { effective_at: "2026-12-01T10:00:00Z" }, row({ version: 2, status: "COMPLETED", history: [mine({ operation: "RESOLVE", effective_at: "2026-12-01T10:00:00+00:00" })] }), at1).kind, "already");
  const corrected = row({ version: 2, status: "SUPERSEDED", history: [mine({ operation: "CORRECT", reason_code: "TRANSCRIPTION_ERROR", replacement_public_id: "r1" })] });
  assert.equal(assessmentReconcile("correct", { reason_code: "TRANSCRIPTION_ERROR", clinical_code_public_id: "c1" }, corrected, { ...at1, rows: [corrected, row({ public_id: "r1", clinical_code_public_id: "c1" })] }).kind, "already");
  assert.equal(assessmentReconcile("verify", { outcome: "CONFIRMED" }, null, at1).kind, "gone");
  const already = assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, verified, at1);
  assert.match(already.message, /risulta già registrata/);
  assert.match(already.detail, /storico/);
});

test("C05.2 provenance stays a separate label from verification (CS-A3)", () => {
  assert.deepEqual(assertionProvenance(row({ verification_status: "CONFIRMED", source_encounter_invalidated: true })), ["ENCOUNTER_INVALIDATED"]);
  assert.deepEqual(assertionProvenance(row({ assessment_encounter_invalidated: true })), ["ASSESSMENT_ENCOUNTER_INVALIDATED"]);
  assert.deepEqual(assertionProvenance(row()), []);
  assert.equal(assertionStatusCode(row({ verification_status: "CONFIRMED", source_encounter_invalidated: true })), "CONFIRMED");
});

test("C05.2 CS-A1: an allergy assessed from a later-invalidated encounter is «to verify», never hidden", () => {
  for (const extra of [{ verification_status: "REFUTED" }, { status: "RESOLVED" }, { status: "ENTERED_IN_ERROR" }, { verification_status: "CONFIRMED" }]) {
    const flagged = row({ assessment_encounter_invalidated: true, ...extra });
    assert.equal(allergyTier(flagged), "TO_VERIFY", JSON.stringify(extra));
    const { confirmed, verification } = allergyAlerts([flagged]);
    assert.equal(confirmed.length, 0);
    assert.equal(verification.length, 1, JSON.stringify(extra));
  }
  assert.equal(allergyTier(row({ assessment_encounter_invalidated: true, status: "SUPERSEDED" })), null);  // its replacement carries the alert
  assert.equal(assertionStatusCode(row({ assessment_encounter_invalidated: true, verification_status: "REFUTED" })), "VERIFICATION_REQUIRED");
});

test("C05.2 history text: operation, method or reason, actor and date (decisions 4-5)", () => {
  const text = historyEntryText({ operation: "VERIFY", to_verification: "CONFIRMED", method_code: "DOCUMENT_REVIEW", reason_code: null,
    actor: { display_name: "Ada Lovelace" }, recorded_at: "2026-08-31T05:30:00+00:00", effective_at: "2026-08-31T05:30:00+00:00" });
  assert.match(text, /^Verificata/);
  assert.match(text, /Revisione della documentazione/);
  assert.match(text, /Ada Lovelace/);
  assert.match(historyEntryText({ operation: "VERIFY", to_verification: "REFUTED", method_code: "PATIENT_CONFIRMATION", actor: { display_name: "X" }, recorded_at: "2026-08-31T05:30:00+00:00" }), /^Esclusa dopo verifica/);
  assert.match(historyEntryText({ operation: "ENTER_IN_ERROR", reason_code: "WRONG_PATIENT", actor: { display_name: "X" }, recorded_at: "2026-08-31T05:30:00+00:00" }), /Paziente errato/);
  assert.match(historyEntryText({ operation: "CORRECT", reason_code: "TRANSCRIPTION_ERROR", actor: { display_name: "X" }, recorded_at: "2026-08-31T05:30:00+00:00" }), /^Corretta.*Errore di trascrizione/);
  assert.match(historyEntryText({ operation: "RESOLVE", actor: { display_name: "X" }, recorded_at: "2026-08-31T05:30:00+00:00", effective_at: "2026-08-30T10:00:00+00:00" }), /^Risolta/);
  assert.match(historyEntryText({ operation: "VERIFY", to_verification: "CONFIRMED", method_code: "DOCUMENT_REVIEW", actor: { display_name: "X" }, recorded_at: "2026-08-31T05:30:00+00:00", acting_encounter_invalidated: true }), /accesso poi invalidato/);
});

// C05.2 §16 a11y review A3: after a stale 412 the page behind the dialog has NOT been refreshed yet, so the text must not
// claim it shows the current state; it points to «Ricarica la versione corrente».
test("C05.2 A3: the stale reconcile text never claims the page already shows the current state", () => {
  // C05.2-final EXT-C052-01 adaptation: the «not applied» outcome is now «other» (another operation produced the version).
  const stale = assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" },
    row({ version: 2, verification_status: "REFUTED", history: [{ operation: "VERIFY", target_version: 2, actor: { is_self: false } }] }), { expectedVersion: 1 });
  assert.equal(stale.kind, "other");
  assert.doesNotMatch(`${stale.message} ${stale.detail}`, /Lo stato mostrato è quello corrente/);
  assert.match(stale.detail, /Ricarica la versione corrente/);
});

// C05.2 §16 a11y review A1 (WCAG 3.3.1/3.3.3): a resolution date cannot be in the future; the input carries max = now
// (local minutes) so the client explains the error on the field instead of a generic 422.
test("C05.2 A1: resolveDateMax is the local datetime-local value of now, to the minute", async () => {
  const { resolveDateMax } = await import("../frontend/v2/js/doctor-assertion-logic.mjs");
  const now = new Date(2026, 11, 12, 5, 7, 42);
  assert.equal(resolveDateMax(now), "2026-12-12T05:07");
});

test("C05.2 A1/A3: dialog wiring — max + range message on the resolution date, Confirm removed after a settled outcome", async () => {
  const { readFile } = await import("node:fs/promises");
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  const components = await readFile(new URL("../frontend/v2/js/components.mjs", import.meta.url), "utf8");
  assert.match(pages, /max: resolveDateMax\(\)/);
  assert.match(pages, /"data-range-message": "La data non può essere nel futuro\."/);
  assert.match(components, /validity\.rangeOverflow\) return field\.dataset\.rangeMessage/);
});

// §16 clinical-safety review CS52-02: the pending-allergy banner states the real cause per statement. A statement
// recorded in a valid encounter whose last assessment came from a later-invalidated encounter is NOT «registrata in un
// accesso clinico invalidato» (false provenance); both causes keep the authorized-verification requirement.
test("CS52-02 pending allergy notice states the invalidation cause per statement", async () => {
  const { pendingAllergyNotice } = await import("../frontend/v2/js/doctor-assertion-logic.mjs");
  const source = { assertion: "PRESENT", display: "Penicillina", status: "ACTIVE", verification_status: "UNCONFIRMED", verification_required: true, source_encounter_invalidated: true };
  const assessed = { assertion: "PRESENT", display: "Lattice", status: "ACTIVE", verification_status: "CONFIRMED", assessment_encounter_invalidated: true, source_encounter_invalidated: false };
  const onlySource = pendingAllergyNotice([source]);
  assert.match(onlySource, /Penicillina \(registrata in un accesso clinico invalidato\)/);
  assert.match(onlySource, /richiede valutazione clinica autorizzata/i);  // RV11 CSR-02 (A01.u): assessment, not «verifica»
  const onlyAssessed = pendingAllergyNotice([assessed]);
  assert.doesNotMatch(onlyAssessed, /registrata in un accesso clinico invalidato/);
  assert.match(onlyAssessed, /Lattice, stato registrato: verificata \(ultima valutazione in un accesso clinico invalidato\)/);
  assert.match(onlyAssessed, /richiede valutazione clinica autorizzata/i);
  const both = pendingAllergyNotice([{ ...source, assessment_encounter_invalidated: true }]);
  assert.match(both, /registrata in un accesso clinico invalidato e ultima valutazione in un accesso clinico invalidato/);
  const mixed = pendingAllergyNotice([source, assessed]);
  // final a11y review F4: items are separated by «;», causes inside an item by «e»; plural wording for several items.
  assert.match(mixed, /^Dichiarazioni allergiche da verificare: Penicillina \(registrata[^);]*\); Lattice, stato registrato: verificata \(ultima valutazione[^);]*\)\. Ogni voce richiede valutazione clinica autorizzata\.$/);
  assert.match(onlySource, /^Dichiarazione allergica da verificare: Penicillina \([^)]*\)\. Richiede valutazione clinica autorizzata\.$/);
});

test("CS52-02 doctor allergy warning uses the per-cause notice", async () => {
  const { readFile } = await import("node:fs/promises");
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /alertBox\(pendingAllergyNotice\(verification\), "warning"\)/);
  assert.doesNotMatch(pages, /\. Registrata in un accesso clinico invalidato: richiede/);
});

// rc4 real-Chrome check (BQ24): the resolve «max» is computed when the dialog opens; a date of the current minute typed
// after the minute has turned must not be rejected as future, so the limit is refreshed on focus and on every input.
test("A1 follow-up: the resolve date limit is refreshed on focus and input, not frozen at dialog opening", async () => {
  const { readFile } = await import("node:fs/promises");
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /max: resolveDateMax\(\), onFocus: refreshDateMax, onInput: refreshDateMax/);
  assert.match(pages, /const refreshDateMax = \(event\) => \{ event\.currentTarget\.max = resolveDateMax\(\); \};/);
});
