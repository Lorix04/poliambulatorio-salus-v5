// C05.2 CS-C051-11 / Q-F05: a value lost because its whole encounter was invalidated is reported like a value invalidated
// directly (Q-F05 notice «nessun valore definitivo corrente»), unless a newer definitive value exists.
import test from "node:test";
import assert from "node:assert/strict";
import { missingCurrentValues, summaryObservations } from "../frontend/v2/js/clinical-projections.mjs";

const row = (id, code, at, extra = {}) => ({ public_id: id, code, display: code, status: "FINAL", value_numeric: 1, effective_at: at, recorded_at: at, is_current: true, encounter_invalidated: false, superseded_by_public_id: null, ...extra });

test("C05.2 Q-F05: a value from an invalidated encounter without a newer definitive value is reported missing", () => {
  const rows = [row("a", "SBP", "2026-11-08T10:00:00Z", { encounter_invalidated: true, is_current: false })];
  assert.deepEqual(missingCurrentValues(rows).map((r) => r.public_id), ["a"]);
  assert.equal(summaryObservations(rows).length, 0);
});

test("C05.2 Q-F05: a newer definitive value from a valid encounter cancels the notice", () => {
  const rows = [row("a", "SBP", "2026-11-08T10:00:00Z", { encounter_invalidated: true, is_current: false }), row("b", "SBP", "2026-11-09T10:00:00Z")];
  assert.deepEqual(missingCurrentValues(rows), []);
});

test("C05.2 Q-F05: a superseded original inside an invalidated encounter is not counted twice", () => {
  const rows = [
    row("a", "SBP", "2026-11-08T10:00:00Z", { encounter_invalidated: true, is_current: false, superseded_by_public_id: "c" }),
    row("c", "SBP", "2026-11-08T10:00:00Z", { status: "CORRECTED", encounter_invalidated: true, is_current: false }),
  ];
  assert.deepEqual(missingCurrentValues(rows).map((r) => r.public_id), ["c"]);
});

// C05.2 ADR-048 §4 / RV02 F1-F2: three mutually exclusive allergy tiers (allowlist); a to-verify row never feeds
// «Allergia documentata»; a valid-origin allergy recorded before the migration (no verification_status) still alerts.
import { allergyAlerts, allergyOverview, allergyTier, assertionStatusCode, isCurrentAssertion } from "../frontend/v2/js/clinical-projections.mjs";
const allergy = (id, extra = {}) => ({ public_id: id, display: "Penicillina", code: "PEN", assertion: "PRESENT", status: "ACTIVE", verification_required: false, source_encounter_invalidated: false, ...extra });

test("C05.2 allergy tiers: to-verify, documented-unverified, documented-verified", () => {
  assert.equal(allergyTier(allergy("a", { verification_required: true, source_encounter_invalidated: true })), "TO_VERIFY");
  assert.equal(allergyTier(allergy("b")), "DOCUMENTED_UNVERIFIED");  // legacy row: no verification_status
  assert.equal(allergyTier(allergy("c", { verification_status: "UNCONFIRMED" })), "DOCUMENTED_UNVERIFIED");
  assert.equal(allergyTier(allergy("d", { verification_status: "CONFIRMED", source_encounter_invalidated: true })), "DOCUMENTED_VERIFIED");
  for (const extra of [{ verification_status: "REFUTED" }, { status: "RESOLVED" }, { status: "SUPERSEDED" }, { status: "ENTERED_IN_ERROR" }, { is_current: false }, { assertion: "KNOWN_ABSENT" }])
    assert.equal(allergyTier(allergy("x", extra)), null, JSON.stringify(extra));
});

test("C05.2 a to-verify allergy never produces «Allergia documentata»; a legacy valid one still alerts", () => {
  const toVerify = [allergy("a", { verification_required: true, source_encounter_invalidated: true })];
  assert.equal(allergyAlerts(toVerify).confirmed.length, 0);
  assert.equal(allergyOverview(toVerify).state, "VERIFY");
  assert.equal(allergyAlerts([allergy("b")]).confirmed.length, 1);
  assert.equal(allergyOverview([allergy("b")]).state, "CONFIRMED");
});

test("C05.2 allowlist: REFUTED, SUPERSEDED and unknown states never alert (the old denylist let them through)", () => {
  for (const extra of [{ verification_status: "REFUTED" }, { status: "SUPERSEDED" }, { status: "SOMETHING_NEW" }]) {
    const { confirmed, verification } = allergyAlerts([allergy("x", extra)]);
    assert.equal(confirmed.length + verification.length, 0, JSON.stringify(extra));
  }
});

test("C05.2 problems and medications: current only when ACTIVE and not refuted; history states are labelled", () => {
  assert.equal(isCurrentAssertion({ status: "ACTIVE" }), true);
  for (const extra of [{ status: "ACTIVE", verification_status: "REFUTED" }, { status: "SUPERSEDED" }, { status: "RESOLVED" }, { status: "COMPLETED" }, { status: "ACTIVE", is_current: false }])
    assert.equal(isCurrentAssertion(extra), false, JSON.stringify(extra));
  assert.equal(assertionStatusCode({ status: "ACTIVE", verification_status: "REFUTED" }), "REFUTED");
  assert.equal(assertionStatusCode({ status: "SUPERSEDED" }), "SUPERSEDED");
  assert.equal(assertionStatusCode({ status: "ACTIVE", verification_status: "CONFIRMED", source_encounter_invalidated: true }), "CONFIRMED");
  assert.equal(assertionStatusCode({ status: "ENTERED_IN_ERROR", verification_required: true }), "ENTERED_IN_ERROR");
});

// C05.2 Q-F05 extension (user decision 2026-12-12): the notice tells encounter invalidation apart from the invalidation
// of the single value; the historical block states date, author (only when the server sent it) and provenance; the
// underlying rows are never modified and the historical value never becomes current.
import { historicalValueProvenance, missingValueCause, missingValueNotice } from "../frontend/v2/js/clinical-projections.mjs";
import { readFile } from "node:fs/promises";

test("C05.2 Q-F05: the cause of a missing value is the single value or the whole encounter", () => {
  assert.equal(missingValueCause(row("a", "SBP", "2026-11-08T10:00:00Z", { status: "ENTERED_IN_ERROR", is_current: false })), "RECORD");
  assert.equal(missingValueCause(row("b", "SBP", "2026-11-08T10:00:00Z", { encounter_invalidated: true, is_current: false })), "ENCOUNTER");
  // a value invalidated directly inside an encounter invalidated later: the direct invalidation is the stated cause
  assert.equal(missingValueCause(row("c", "SBP", "2026-11-08T10:00:00Z", { status: "ENTERED_IN_ERROR", encounter_invalidated: true })), "RECORD");
});

test("C05.2 Q-F05: the notice text differs for an invalidated encounter and keeps the Q-F05 opening", () => {
  const direct = missingValueNotice(row("a", "SBP", "2026-11-08T10:00:00Z", { display: "Pressione sistolica", status: "ENTERED_IN_ERROR" }));
  const whole = missingValueNotice(row("b", "SBP", "2026-11-08T10:00:00Z", { display: "Pressione sistolica", encounter_invalidated: true }));
  for (const text of [direct, whole]) assert.match(text, /^Nessun valore definitivo corrente per Pressione sistolica: /);
  assert.match(direct, /l'ultimo valore definitivo registrato è stato invalidato/);
  assert.match(whole, /l'accesso in cui era stato registrato l'ultimo valore definitivo è stato invalidato/);
  assert.match(whole, /il valore non è stato modificato e resta nello storico/);
  assert.doesNotMatch(whole, /l'ultimo valore definitivo registrato è stato invalidato/);
});

test("C05.2 Q-F05: provenance of the historical value — author only when sent, origin always", () => {
  const withAuthor = historicalValueProvenance(row("h", "SBP", "2026-11-01T10:00:00Z", { recorder: { display_name: "Anna Rossi" }, recorded_at: "2026-11-01T10:05:00Z" }));
  assert.deepEqual(withAuthor, { author: "Anna Rossi", recordedAt: "2026-11-01T10:05:00Z", origin: "Valore definitivo registrato in un accesso valido" });
  const corrected = historicalValueProvenance(row("k", "SBP", "2026-11-01T10:00:00Z", { status: "CORRECTED", replaces_public_id: "j" }));
  assert.deepEqual(corrected, { author: null, recordedAt: null, origin: "Correzione di un valore precedente, registrata in un accesso valido" });
  const input = row("m", "SBP", "2026-11-01T10:00:00Z"); const before = JSON.stringify(input);
  historicalValueProvenance(input); missingValueNotice(input); missingValueCause(input);
  assert.equal(JSON.stringify(input), before);
});

test("C05.2 Q-F05: Doctor and Nurse pages use the shared notice; the Doctor history block shows author and origin", async () => {
  const doctor = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  const nurse = await readFile(new URL("../frontend/v2/js/nurse-pages.mjs", import.meta.url), "utf8");
  assert.match(doctor, /missingValueNotice\(row\)/);
  assert.match(nurse, /missingValueNotice\(row\)/);
  assert.match(doctor, /historicalValueProvenance\(previous\)/);
  assert.match(doctor, /Registrato da \$\{/);
});

test("C05.2 §12: the Doctor parameter history names the author when the server sent it, never a placeholder", async () => {
  const doctor = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.match(doctor, /row\.recorder\?\.display_name \? h\("small", \{ className: "doctor-row-author", text: `Registrato da \$\{row\.recorder\.display_name\}` \}\) : null/);
});

test("C05.2 XR-02 class: the five assertion lifecycle audit codes have Italian labels for the Auditor", async () => {
  const source = await readFile(new URL("../frontend/v2/js/governance-pages.mjs", import.meta.url), "utf8");
  const block = source.slice(source.indexOf("const auditEvents"), source.indexOf("});", source.indexOf("const auditEvents")));
  for (const code of ["ASSERTION_VERIFIED", "ASSERTION_REFUTED", "ASSERTION_CORRECTED", "ASSERTION_ENTERED_IN_ERROR", "ASSERTION_RESOLVED"])
    assert.match(block, new RegExp(`\\b${code}:'[^']+'`), `missing label for ${code}`);
});
