// C05.2 final clinical-safety review (RV11) CSR-01 / CSR-02: the «to verify» allergy texts must be true on every screen.
// - CSR-02: the server refuses VERIFY on a flagged CONFIRMED/REFUTED/RESOLVED/ENTERED_IN_ERROR row and on non-PRESENT
//   statements, so the closing sentence asks for an authorized clinical *assessment*, not a «verifica», and each item
//   states its real recorded state with the labels already used by the history (Verificata, Esclusa dopo verifica, Risolta,
//   Annullata per errore). No new clinical rule: wording only, pending the clinician (matrix CS52-02 / M7 / M15).
// - CSR-01: the Nurse panel uses the same per-item causes instead of a single, false «provengono da un accesso invalidato».
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const projections = () => import("../frontend/v2/js/clinical-projections.mjs");
const logic = () => import("../frontend/v2/js/doctor-assertion-logic.mjs");
const base = { assertion: "PRESENT", display: "Lattice", status: "ACTIVE", verification_status: "UNCONFIRMED" };

test("CSR-02 each pending item states its real recorded state and its causes", async () => {
  const { pendingAllergyItemText } = await projections();
  const flagged = { ...base, assessment_encounter_invalidated: true, source_encounter_invalidated: false };
  assert.equal(pendingAllergyItemText({ ...base, verification_required: true, source_encounter_invalidated: true }),
    "Lattice (registrata in un accesso clinico invalidato)");
  assert.equal(pendingAllergyItemText({ ...flagged, verification_status: "CONFIRMED" }),
    "Lattice, stato registrato: verificata (ultima valutazione in un accesso clinico invalidato)");
  assert.equal(pendingAllergyItemText({ ...flagged, verification_status: "REFUTED" }),
    "Lattice, stato registrato: esclusa dopo verifica (ultima valutazione in un accesso clinico invalidato)");
  assert.equal(pendingAllergyItemText({ ...flagged, status: "RESOLVED", verification_status: "CONFIRMED" }),
    "Lattice, stato registrato: risolta (ultima valutazione in un accesso clinico invalidato)");
  assert.equal(pendingAllergyItemText({ ...flagged, status: "ENTERED_IN_ERROR", source_encounter_invalidated: true }),
    "Lattice, stato registrato: annullata per errore (registrata in un accesso clinico invalidato e ultima valutazione in un accesso clinico invalidato)");
});

test("CSR-02 the notice asks for an authorized clinical assessment, never for a verification the server refuses", async () => {
  const { pendingAllergyNotice } = await logic();
  const one = pendingAllergyNotice([{ ...base, status: "RESOLVED", assessment_encounter_invalidated: true }]);
  assert.match(one, /^Dichiarazione allergica da verificare: Lattice, stato registrato: risolta \([^)]*\)\. Richiede valutazione clinica autorizzata\.$/);
  const two = pendingAllergyNotice([{ ...base, verification_required: true, source_encounter_invalidated: true },
    { ...base, display: "Penicillina", verification_status: "REFUTED", assessment_encounter_invalidated: true }]);
  assert.match(two, /\. Ogni voce richiede valutazione clinica autorizzata\.$/);
  for (const text of [one, two]) assert.doesNotMatch(text, /verifica clinica autorizzata|considerata confermata/);
});

test("CSR-01 the Nurse panel lists each pending item with its causes and no single false provenance", async () => {
  const nurse = await readFile(new URL("../frontend/v2/js/nurse-pages.mjs", import.meta.url), "utf8");
  const panel = nurse.slice(nurse.indexOf("function nurseAllergyPanel"), nurse.indexOf("export function nurseActivityDetail"));
  assert.match(panel, /verification\.map\(\(row\) => h\("li", \{\}, h\("strong", \{ text: pendingAllergyItemText\(row\) \}\)/);
  assert.doesNotMatch(panel, /provengono da un accesso clinico invalidato/);
  assert.match(panel, /Le voci da verificare richiedono valutazione del medico: segnalarle al medico\./);
});
