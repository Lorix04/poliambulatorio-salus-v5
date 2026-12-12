// C05.2-final M3c / M3b: an allergy correction chain whose correction is no longer reliable must never make the original
// statement disappear from the alerts. Technical mitigation (prudential projection), NOT a clinical rule:
// - M3c: X corrected into Y from an encounter later invalidated -> X is SUPERSEDED (no alert), Y is «to verify";
//   X's own content (often a different allergen) vanished from every alert.
// - M3b: X corrected into Y, then Y ENTERED_IN_ERROR -> no documented allergy, nothing to verify, nothing shown.
// The projection lists such chains under «Informazioni sulle allergie da rivalutare», keeps every member's own text and
// recorded state, never restores anything as confirmed and never clears itself (the clearing rule is an open clinician
// question, C05_CLINICAL_VALIDATION_FOR_PROFESSIONAL.md M3c).
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const projections = () => import("../frontend/v2/js/clinical-projections.mjs");
const logic = () => import("../frontend/v2/js/doctor-assertion-logic.mjs");

const row = (id, display, extra = {}) => ({ public_id: id, display, code: display ? display.slice(0, 3).toUpperCase() : null, assertion: "PRESENT",
  status: "ACTIVE", verification_status: "UNCONFIRMED", is_current: true, source_encounter_invalidated: false,
  assessment_encounter_invalidated: false, verification_required: false, replaces_public_id: null, superseded_by_public_id: null, ...extra });
const superseded = (id, display, by, extra = {}) => row(id, display, { status: "SUPERSEDED", is_current: false, superseded_by_public_id: by, ...extra });

// M3c as reproduced on rc6: X SUPERSEDED with assessment_encounter_invalidated; Y ACTIVE/UNCONFIRMED from the invalidated encounter.
const m3c = () => [
  superseded("x", "Penicillina", "y", { assessment_encounter_invalidated: true }),
  row("y", "Amoxicillina", { replaces_public_id: "x", source_encounter_invalidated: true, verification_required: true }),
];
// M3b as reproduced on rc6: X SUPERSEDED by a valid correction, Y ENTERED_IN_ERROR.
const m3b = () => [
  superseded("x", "Penicillina", "y"),
  row("y", "Amoxicillina", { replaces_public_id: "x", status: "ENTERED_IN_ERROR", is_current: false }),
];

test("M3c: a correction made in a later invalidated encounter puts the whole chain under review, original included", async () => {
  const { allergyChainReview, allergyAlerts } = await projections();
  const review = allergyChainReview(m3c());
  assert.equal(review.length, 1);
  assert.deepEqual(review[0].members.map((item) => item.public_id), ["x", "y"]);
  assert.deepEqual(review[0].causes, ["CORRECTION_IN_INVALIDATED_ENCOUNTER"]);
  const alerts = allergyAlerts(m3c());
  assert.deepEqual(alerts.review.map((entry) => entry.head.public_id), ["y"]);
  assert.deepEqual(alerts.verification.map((item) => item.public_id), ["y"]);  // unchanged: Y stays «to verify»
  assert.deepEqual(alerts.confirmed, []);  // nothing restored as documented
});

test("M3b: an invalidated replacement puts the chain under review instead of showing nothing", async () => {
  const { allergyChainReview, allergyAlerts, allergyOverview } = await projections();
  const [entry] = allergyChainReview(m3b());
  assert.deepEqual(entry.causes, ["HEAD_ENTERED_IN_ERROR"]);
  assert.deepEqual(allergyAlerts(m3b()).confirmed, []);
  assert.deepEqual(allergyAlerts(m3b()).verification, []);
  assert.equal(allergyOverview(m3b()).state, "REVIEW");  // never «Informazione non disponibile» nor «Nessuna allergia nota»
});

test("chains of any depth: X -> Y -> Z with the last correction in an invalidated encounter, or an invalidated head", async () => {
  const { allergyChainReview } = await projections();
  const deep = [
    superseded("x", "Penicillina", "y"),
    superseded("y", "Amoxicillina", "z", { replaces_public_id: "x", assessment_encounter_invalidated: true }),
    row("z", "Ampicillina", { replaces_public_id: "y", source_encounter_invalidated: true, verification_required: true }),
  ];
  const [entry] = allergyChainReview(deep);
  assert.deepEqual(entry.members.map((item) => item.public_id), ["x", "y", "z"]);
  assert.deepEqual(entry.causes, ["CORRECTION_IN_INVALIDATED_ENCOUNTER"]);
  const both = [deep[0], deep[1], { ...deep[2], status: "ENTERED_IN_ERROR", is_current: false, verification_required: false }];
  assert.deepEqual(allergyChainReview(both)[0].causes, ["CORRECTION_IN_INVALIDATED_ENCOUNTER", "HEAD_ENTERED_IN_ERROR"]);
});

test("no review for a valid correction, a single invalidated statement, or unrelated rows", async () => {
  const { allergyChainReview, allergyOverview } = await projections();
  assert.deepEqual(allergyChainReview([superseded("x", "Penicillina", "y"), row("y", "Amoxicillina", { replaces_public_id: "x" })]), []);
  assert.deepEqual(allergyChainReview([row("a", "Lattice", { status: "ENTERED_IN_ERROR", is_current: false })]), []);
  assert.equal(allergyOverview([row("a", "Lattice", { status: "ENTERED_IN_ERROR", is_current: false })]).state, "UNAVAILABLE");  // C01.2 decision kept
  assert.deepEqual(allergyChainReview([]), []);
  assert.deepEqual(allergyChainReview(undefined), []);
});

test("declared absence and unknown chains are reviewed too and never become «Nessuna allergia nota»", async () => {
  const { allergyChainReview, allergyOverview } = await projections();
  for (const assertion of ["KNOWN_ABSENT", "UNKNOWN"]) {
    const rows = [superseded("x", null, "y", { assertion }), row("y", null, { assertion, replaces_public_id: "x", status: "ENTERED_IN_ERROR", is_current: false })];
    assert.equal(allergyChainReview(rows).length, 1, assertion);
    assert.equal(allergyOverview(rows).state, "REVIEW", assertion);
  }
});

test("a later authorized assessment never clears the review automatically (clearing rule: open clinician question)", async () => {
  const { allergyChainReview, allergyAlerts } = await projections();
  const rows = m3c();
  rows[1] = { ...rows[1], verification_status: "CONFIRMED", verification_required: false };  // Y verified from a valid encounter
  assert.equal(allergyChainReview(rows).length, 1);
  assert.deepEqual(allergyAlerts(rows).confirmed.map((item) => item.public_id), ["y"]);  // documented AND still listed for review
});

test("the review is robust to missing members and never loops", async () => {
  const { allergyChainReview } = await projections();
  // the origin is not in the rows the reader received: the visible part of the chain is still evaluated
  const partial = [row("y", "Amoxicillina", { replaces_public_id: "gone", status: "ENTERED_IN_ERROR", is_current: false })];
  assert.equal(allergyChainReview(partial).length, 1);
  const cyclic = [superseded("a", "A", "b", { replaces_public_id: "b" }), superseded("b", "B", "a", { replaces_public_id: "a" })];
  assert.ok(Array.isArray(allergyChainReview(cyclic)));
});

test("each review item keeps every member's own text, the head state and the true causes", async () => {
  const { allergyChainReviewItemText } = await projections();
  const { allergyChainReview } = await projections();
  // RV23 CSF-03/CSF-04: explicit relation («corretta in», never a bare arrow that reads as "leads to") and the recorded state
  // of the last statement always stated, so the earlier statement is never read as the annulled one.
  assert.equal(allergyChainReviewItemText(allergyChainReview(m3c())[0]),
    "Penicillina, corretta in Amoxicillina; stato registrato dell’ultima voce: non verificata (correzione registrata in un accesso clinico invalidato)");
  assert.equal(allergyChainReviewItemText(allergyChainReview(m3b())[0]),
    "Penicillina, corretta in Amoxicillina; stato registrato dell’ultima voce: annullata per errore (ultima voce della catena annullata per errore)");
});

test("RV23 CSF-03: a head later refuted or verified in a valid encounter states that recorded state", async () => {
  const { allergyChainReview, allergyChainReviewItemText } = await projections();
  const refuted = m3c(); refuted[1] = { ...refuted[1], verification_status: "REFUTED", is_current: false };
  assert.match(allergyChainReviewItemText(allergyChainReview(refuted)[0]), /stato registrato dell’ultima voce: esclusa dopo verifica \(/);
  const confirmed = m3c(); confirmed[1] = { ...confirmed[1], verification_status: "CONFIRMED" };
  assert.match(allergyChainReviewItemText(allergyChainReview(confirmed)[0]), /stato registrato dell’ultima voce: verificata \(/);
  const resolved = m3c(); resolved[1] = { ...resolved[1], status: "RESOLVED", is_current: false };
  assert.match(allergyChainReviewItemText(allergyChainReview(resolved)[0]), /stato registrato dell’ultima voce: risolta \(/);
  assert.doesNotMatch(allergyChainReviewItemText(allergyChainReview(m3c())[0]), /→/);
});

test("RV23 CSF-06: a chain of declared absence is worded as a declaration, never as a bare «Nessuna allergia nota» item", async () => {
  const { allergyChainReview, allergyChainReviewItemText } = await projections();
  const absent = [
    superseded("x", null, "y", { assertion: "KNOWN_ABSENT" }),
    row("y", null, { assertion: "KNOWN_ABSENT", replaces_public_id: "x", status: "ENTERED_IN_ERROR", is_current: false }),
  ];
  assert.equal(allergyChainReviewItemText(allergyChainReview(absent)[0]),
    "dichiarazione «Nessuna allergia nota», corretta in dichiarazione «Nessuna allergia nota»; stato registrato dell’ultima voce: annullata per errore (ultima voce della catena annullata per errore)");
});

test("the Doctor notice states the inconsistency without a clinical conclusion", async () => {
  const { allergyChainReview } = await projections();
  const { allergyChainReviewNotice } = await logic();
  const text = allergyChainReviewNotice(allergyChainReview(m3b()));
  assert.match(text, /^Informazioni sulle allergie da rivalutare: Penicillina, corretta in Amoxicillina;/);
  assert.match(text, /nessuna conclusione automatica/);
  assert.match(text, /valutazione clinica autorizzata\.$/);
  assert.doesNotMatch(text, /confermata|documentata|nessuna allergia/i);
});

test("Doctor and Nurse pages render the review separately from documented and pending allergies", async () => {
  const doctor = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  const nurse = await readFile(new URL("../frontend/v2/js/nurse-pages.mjs", import.meta.url), "utf8");
  assert.match(doctor, /allergyChainReviewNotice\(review\)/);
  assert.match(nurse, /allergyChainReviewItemText\(entry\)/);
  assert.match(nurse, /Da rivalutare/);
});
