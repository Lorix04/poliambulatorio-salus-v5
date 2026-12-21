import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

// Root of the frontend under test (default: this worktree). SALUS_FE_ROOT lets the same tests run against another copy.
const ROOT = process.env.SALUS_FE_ROOT ? new URL(`file:///${process.env.SALUS_FE_ROOT.replaceAll("\\", "/")}/`) : new URL("../frontend/v2/js/", import.meta.url);
const read = (name) => readFile(new URL(name, ROOT), "utf8");
const projections = () => import(new URL("clinical-projections.mjs", ROOT).href);

test("C01.2 review: a newer PRELIMINARY value does not hide the absence of a validated current value; one notice per parameter", async () => {
  const { missingCurrentValues } = await projections();
  const chain = [
    { public_id: "pre", code: "BP", display: "Pressione", status: "PRELIMINARY", effective_at: "2026-11-29T13:34:00Z", is_current: true },
    { public_id: "c2", code: "BP", display: "Pressione", status: "ENTERED_IN_ERROR", replaces_public_id: "c1", effective_at: "2026-11-29T13:09:00Z", is_current: false },
    { public_id: "c1", code: "BP", display: "Pressione", status: "ENTERED_IN_ERROR", replaces_public_id: "o", effective_at: "2026-11-29T13:09:00Z", is_current: false },
    { public_id: "o", code: "BP", display: "Pressione", status: "FINAL", superseded_by_public_id: "c1", effective_at: "2026-11-29T13:09:00Z", is_current: false },
  ];
  assert.deepEqual(missingCurrentValues(chain).map((r) => r.public_id), ["c2"]);
  const validated = [{ public_id: "new", code: "BP", status: "FINAL", effective_at: "2026-11-29T14:00:00Z", is_current: true }, ...chain];
  assert.deepEqual(missingCurrentValues(validated), []);
});

test("C01.2 review: pending allergy statements keep their meaning; assertions from invalidated encounters are marked", async () => {
  const { allergyStatementText, assertionStatusCode } = await projections();
  assert.equal(allergyStatementText({ assertion: "KNOWN_ABSENT", display: "Penicillina" }), "assenza di allergia dichiarata (Penicillina)");
  assert.equal(allergyStatementText({ assertion: "PRESENT", display: "Penicillina" }), "Penicillina");
  assert.equal(assertionStatusCode({ status: "ACTIVE", source_encounter_invalidated: true }), "ENCOUNTER_INVALIDATED");
  assert.equal(assertionStatusCode({ status: "ACTIVE", verification_required: true, source_encounter_invalidated: true }), "VERIFICATION_REQUIRED");
  assert.equal(assertionStatusCode({ status: "ACTIVE" }), "ACTIVE");
});

test("C01.2 review R1/CS-01: the patient-context chip is driven only by confirmed allergies", async () => {
  const pages = await read("doctor-pages.mjs");
  assert.doesNotMatch(pages, /clinicalPatientContext\(encounter\.patient, Boolean\((allergy|warning)\)\)/);
  assert.match(pages, /clinicalPatientContext\(encounter\.patient, hasConfirmedAllergy\(dossier\)\)/);
  assert.match(pages, /clinicalPatientContext\(encounter\.patient, hasConfirmedAllergy\(warningDossier\)\)/);
});

test("C01.2 review R2-R4/CS-02-04: Patient and Reception never show an invalidated clinical access as an ordinary check-in", async () => {
  const [workflow, reception, patient, nurse] = await Promise.all(["workflow-pages.mjs", "reception-pages.mjs", "patient-pages.mjs", "nurse-pages.mjs"].map(read));
  assert.match(workflow, /"patient-appointment-row__status" \}, statusBadge\(appointmentStatusCode\(row, "patient"\)\)/);  // decision 3
  // C11 P1/P2/P3: the detail pill reads «Prenotata»/«Annullata»; every other status still delegates to appointmentStatusCode
  assert.match(workflow, /text: "Prenotata" \}\)\s*: cancelled \? h\("span", \{[^\n]*?text: "Annullata" \}\)\s*: statusBadge\(appointmentStatusCode\(row, "patient"\)\)/);
  assert.match(workflow, /row\.status === "CHECKED_IN" && !row\.clinical_access_invalidated \? h\("section", \{ className: "reception-checkin-success"/);
  assert.match(workflow, /row\.clinical_access_invalidated \? alertBox\("La registrazione di questa visita è stata invalidata[^"]*contatta la struttura sanitaria\.", "warning"\)\s*: h\("div", \{ className: "visit-detail__tip" \}/);  // decision 3 (C11: the tip of the new detail)
  const miniList = reception.slice(reception.indexOf("const appointmentList = (title, rows) =>"));
  assert.match(miniList.split("\n")[0], /statusBadge\(receptionStatusCode\(row\)\)/);  // C03: delegates to appointmentStatusCode
  assert.match(patient, /VISIT_REPORT: "Referto di visita"/);
  assert.match(nurse, /missingCurrentValues\(observations\)/);
});
