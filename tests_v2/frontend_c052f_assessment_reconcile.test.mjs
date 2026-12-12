// C05.2-final EXT-C052-01 (Medium): after a 412 / uncertain A-D outcome the page re-reads the item. «Already recorded»
// was decided from the operation type and the resulting state only, so a different request of the same type was reported
// as this user's. An A-D command carries If-Match on the version read, so the ONLY entry it can produce is the one with
// target_version === expectedVersion + 1: the reconcile looks at that entry, its author (actor.is_self) and its data.
// Outcomes: already (this request, same data) / different (same user, same type, different data: not applied) /
// other (another operation or operator produced that version: not applied) / undetermined (version unchanged: the request
// may still be in flight) / unreconcilable (history or replacement not readable) / gone (no longer visible or authorized).
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { assessmentReconcile } from "../frontend/v2/js/doctor-assertion-logic.mjs";

const row = (extra = {}) => ({ public_id: "a1", version: 2, status: "ACTIVE", verification_status: "UNCONFIRMED", assertion: "PRESENT",
  clinical_code_public_id: "code-pen", history: [], ...extra });
const entry = (extra = {}) => ({ operation: "VERIFY", method_code: null, reason_code: null, to_verification: null, effective_at: "2026-12-12T08:00:00+00:00",
  target_version: 2, replacement_public_id: null, actor: { display_name: "Medico A", is_self: true }, ...extra });
const at1 = { expectedVersion: 1 };

test("VERIFY: same outcome but a different method is not this request (reproduced case 3)", () => {
  const current = row({ verification_status: "CONFIRMED", history: [entry({ method_code: "DOCUMENT_REVIEW", to_verification: "CONFIRMED" })] });
  assert.equal(assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, current, at1).kind, "already");
  assert.equal(assessmentReconcile("verify", { method_code: "PATIENT_CONFIRMATION", outcome: "CONFIRMED" }, current, at1).kind, "different");
  assert.equal(assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "REFUTED" }, current, at1).kind, "different");
});

test("ENTER_IN_ERROR: a different reason is not this request (reproduced case 4)", () => {
  const current = row({ status: "ENTERED_IN_ERROR", history: [entry({ operation: "ENTER_IN_ERROR", reason_code: "DATA_ENTRY_ERROR" })] });
  assert.equal(assessmentReconcile("invalidate", { reason_code: "DATA_ENTRY_ERROR" }, current, at1).kind, "already");
  assert.equal(assessmentReconcile("invalidate", { reason_code: "WRONG_PATIENT" }, current, at1).kind, "different");
});

test("RESOLVE: a different date is not this request; the same instant to the minute is (reproduced case 2)", () => {
  const current = row({ status: "RESOLVED", history: [entry({ operation: "RESOLVE", effective_at: "2026-12-10T09:30:00+00:00" })] });
  assert.equal(assessmentReconcile("resolve", { effective_at: "2026-12-10T10:30:00.000+01:00" }, current, at1).kind, "already");
  assert.equal(assessmentReconcile("resolve", { effective_at: "2026-12-11T09:30:00.000Z" }, current, at1).kind, "different");
});

test("CORRECT: the replacement's code is compared; an unreadable replacement is not reconcilable (reproduced case 1)", () => {
  const current = row({ status: "SUPERSEDED", history: [entry({ operation: "CORRECT", reason_code: "TRANSCRIPTION_ERROR", replacement_public_id: "r1" })] });
  const rows = [current, row({ public_id: "r1", version: 1, clinical_code_public_id: "code-amx" })];
  const sent = (code) => ({ reason_code: "TRANSCRIPTION_ERROR", clinical_code_public_id: code, assertion: "PRESENT", note: null });
  assert.equal(assessmentReconcile("correct", sent("code-amx"), current, { ...at1, rows }).kind, "already");
  assert.equal(assessmentReconcile("correct", sent("code-lat"), current, { ...at1, rows }).kind, "different");
  assert.equal(assessmentReconcile("correct", sent("code-amx"), current, { ...at1, rows: [current] }).kind, "unreconcilable");
  const free = assessmentReconcile("correct", { ...sent("code-amx"), note: "testo" }, current, { ...at1, rows });
  // RV23 CSF-08: note, dosage and dates are not returned by the re-read, so «same data» cannot be proven: never «already».
  assert.equal(free.kind, "unreconcilable");
  assert.match(free.detail, /testo libero non (sono )?rileggibil/);
  assert.doesNotMatch(`${free.message} ${free.detail}`, /già registrata|stessi dati/);
  for (const name of ["dosage_text", "onset_at", "started_at"])
    assert.equal(assessmentReconcile("correct", { ...sent("code-amx"), [name]: "2026-12-01" }, current, { ...at1, rows }).kind, "unreconcilable", name);
});

test("two distinct doctors: the version was produced by the other doctor, so this request was not applied", () => {
  const current = row({ verification_status: "CONFIRMED",
    history: [entry({ method_code: "DOCUMENT_REVIEW", to_verification: "CONFIRMED", actor: { display_name: "Medico B", is_self: false } })] });
  const out = assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, current, at1);
  assert.equal(out.kind, "other");  // identical data from another doctor is still not this request
  assert.match(out.message, /non è stata applicata/);
  assert.match(out.detail, /Ricarica la versione corrente/);
});

test("this request recorded, then changed again by someone else: still recorded, and the later change is said", () => {
  const current = row({ version: 3, status: "ENTERED_IN_ERROR", verification_status: "CONFIRMED", history: [
    entry({ method_code: "DOCUMENT_REVIEW", to_verification: "CONFIRMED" }),
    entry({ operation: "ENTER_IN_ERROR", reason_code: "WRONG_PATIENT", target_version: 3, actor: { display_name: "Medico B", is_self: false } })] });
  const out = assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, current, at1);
  assert.equal(out.kind, "already");
  assert.match(out.detail, /modificata di nuovo/);
});

test("unchanged version after an uncertain outcome: undetermined, never «non applicata»", () => {
  const out = assessmentReconcile("verify", { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" }, row({ version: 1 }), at1);
  assert.equal(out.kind, "undetermined");
  assert.doesNotMatch(`${out.message} ${out.detail}`, /non è stata applicata/);
});

test("no readable history, no expected version, or an inconsistent history: not reconcilable; no row: gone", () => {
  const sent = { method_code: "DOCUMENT_REVIEW", outcome: "CONFIRMED" };
  assert.equal(assessmentReconcile("verify", sent, row({ history: undefined }), at1).kind, "unreconcilable");
  assert.equal(assessmentReconcile("verify", sent, row({ history: [entry()] }), {}).kind, "unreconcilable");
  assert.equal(assessmentReconcile("verify", sent, row({ version: 3, history: [entry({ target_version: 3 })] }), at1).kind, "unreconcilable");
  assert.equal(assessmentReconcile("verify", sent, null, at1).kind, "gone");
});

test("the dialog passes the version read and the re-read rows, and every non-recorded outcome removes Confirm", async () => {
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /assessmentReconcile\(action, sent, current, \{ expectedVersion: row\.version, rows \}\)/);
  assert.match(pages, /RECONCILE_RELOAD_KINDS/);
});
