import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");
const projections = () => import("../frontend/v2/js/clinical-projections.mjs");

// Fixture arrays mirror the C01.1 API evidence (17_API-VIEWS.log), dossier order effective_at desc.
const DOSSIER = [
  { public_id: "pre", value_numeric: "121", status: "PRELIMINARY", is_current: true, superseded_by_public_id: null },
  { public_id: "eie", value_numeric: "555", status: "ENTERED_IN_ERROR", is_current: false, superseded_by_public_id: null },
  { public_id: "rep", value_numeric: "122", status: "CORRECTED", is_current: true, replaces_public_id: "org", superseded_by_public_id: null },
  { public_id: "org", value_numeric: "999", status: "FINAL", is_current: false, superseded_by_public_id: "rep" },
  { public_id: "old", value_numeric: "118", status: "FINAL", is_current: true, superseded_by_public_id: null },
];

test("C01.2 FE-41 current projection excludes invalidated and superseded observations", async () => {
  const { currentObservations } = await projections();
  assert.deepEqual(currentObservations(DOSSIER, 2).map((row) => row.public_id), ["pre", "rep"]);
  assert.deepEqual(currentObservations(DOSSIER).map((row) => row.public_id), ["pre", "rep", "old"]);
  // older payloads without is_current: superseded/EIE still excluded by explicit markers
  const legacy = DOSSIER.map(({ is_current, ...row }) => row);
  assert.deepEqual(currentObservations(legacy, 2).map((row) => row.public_id), ["pre", "rep"]);
});

test("C01.2 FE-41 history status distinguishes preliminary, corrected and superseded values", async () => {
  const { observationStatusCode } = await projections();
  assert.deepEqual(DOSSIER.map(observationStatusCode), ["PRELIMINARY", "ENTERED_IN_ERROR", "CORRECTED", "SUPERSEDED", "FINAL"]);
  const components = await read("../frontend/v2/js/components.mjs");
  assert.match(components, /PRELIMINARY: \["Preliminare", "warning"\]/);
  assert.match(components, /CORRECTED: \["Valore corretto", "info"\]/);
  assert.match(components, /SUPERSEDED: \["Sostituito", ""\]/);
});

test("C01.2 FE-40 an entered-in-error report gets its own invalidated view and is never the preferred report", async () => {
  const { reportViewKind, preferredReport } = await projections();
  assert.equal(reportViewKind({ status: "DRAFT" }), "draft");
  assert.equal(reportViewKind({ status: "FINAL" }), "final");
  assert.equal(reportViewKind({ status: "AMENDED" }), "final");
  assert.equal(reportViewKind({ status: "ENTERED_IN_ERROR" }), "invalidated");
  const items = [{ public_id: "b5e", status: "ENTERED_IN_ERROR" }, { public_id: "c7c", status: "AMENDED" }, { public_id: "bea", status: "FINAL" }];
  assert.equal(preferredReport(items).public_id, "c7c");
  assert.equal(preferredReport([{ public_id: "only", status: "ENTERED_IN_ERROR" }]).public_id, "only");
  assert.equal(preferredReport([]), null);
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  const invalidated = pages.slice(pages.indexOf("function doctorInvalidatedReport"), pages.indexOf("function doctorFinalReport"));
  assert.ok(invalidated.length > 0, "doctorInvalidatedReport must exist");
  assert.match(invalidated, /Invalidato/);
  assert.match(invalidated, /Documento invalidato\. Non deve essere utilizzato per assumere decisioni cliniche\./);  // wording approved by the user (C01.2 final)
  assert.doesNotMatch(invalidated, /Crea correzione|Finalizzato|doctorUploadForm/);
  assert.match(pages, /reportViewKind\(/);
  assert.match(pages, /preferredReport\(/);
});

test("C01.2 FE-43 visit reports carry no invented specialty", async () => {
  const { reportLabel } = await projections();
  assert.equal(reportLabel("VISIT_REPORT"), "Referto di visita");
  // C10.1 D (was: CLINICAL shown as the raw code "CLINICAL"). Italian words for the neutral codes only; still no specialty
  // inferred from a code (ADR-029, unlike the Patient portal's reportTitle). Any other catalogue code keeps the previous
  // rendering (the code, underscores as spaces) so two different report types stay distinguishable (C10.1 review F1).
  assert.equal(reportLabel("CLINICAL"), "Referto clinico");
  assert.equal(reportLabel("REPORT"), "Referto");
  assert.equal(reportLabel("V1_LEGACY"), "Referto clinico");
  assert.equal(reportLabel("CARDIOLOGY"), "CARDIOLOGY");
  assert.equal(reportLabel("UN_CODICE_NUOVO"), "UN CODICE NUOVO");
  assert.equal(reportLabel(undefined), "Referto");
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  assert.doesNotMatch(pages, /Referto cardiologico/);
});

test("C01.2 FE-41 doctor and nurse summaries use the current projection", async () => {
  const [doctor, nurse] = await Promise.all([read("../frontend/v2/js/doctor-pages.mjs"), read("../frontend/v2/js/nurse-pages.mjs")]);
  // TA-C051-04 (C05.1 BR-02 option C): the Doctor summary uses summaryObservations, i.e. currentObservations minus
  // the parameters without a current definitive value; the projection itself is asserted to build on currentObservations.
  assert.match(doctor, /summaryObservations\(dossier\.observations, 2\)/);
  const projectionsSource = await read("../frontend/v2/js/clinical-projections.mjs");
  assert.match(projectionsSource, /export const summaryObservations = [^\n]*\n[^\n]*\n\s*return currentObservations\(rows\)\.filter/);
  // C06 C051-N-01 adaptation: the Nurse uses the same summary projection as the Doctor (which builds on currentObservations,
  // asserted above), so no older value of an invalidated parameter is listed as current (behaviour: C06.N01_* contracts).
  assert.match(nurse, /summaryObservations\(observations, 5\)/);
  assert.doesNotMatch(doctor, /dossier\.observations \|\| \[\]\)\.slice\(0, 2\)/);
});

test("C01.2 review F5: an invalidated original is reported as invalidated, not as superseded", async () => {
  const { observationStatusCode } = await projections();
  assert.equal(observationStatusCode({ status: "ENTERED_IN_ERROR", superseded_by_public_id: "x" }), "ENTERED_IN_ERROR");
});

test("C01.2 review F-01/F3: the version timeline of an invalidated report never shows a 'Corrente' success badge", async () => {
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  const timeline = pages.slice(pages.indexOf("function doctorVersionTimeline"), pages.indexOf("function doctorDraftReport"));
  assert.match(timeline, /invalidated/);
  const invalidated = pages.slice(pages.indexOf("function doctorInvalidatedReport"), pages.indexOf("function doctorFinalReport"));
  assert.match(invalidated, /doctorVersionTimeline\(report, \{ invalidated: true \}\)/);
});

test("C01.2 review F-02/F-03: the patient portal never labels an invalidated report as final", async () => {
  const { reportStatusText } = await projections();
  assert.equal(reportStatusText("FINAL"), "Finale");
  assert.equal(reportStatusText("AMENDED"), "Aggiornato");
  assert.equal(reportStatusText("ENTERED_IN_ERROR"), "Invalidato");
  const [workflow, patient] = await Promise.all([read("../frontend/v2/js/workflow-pages.mjs"), read("../frontend/v2/js/patient-pages.mjs")]);
  assert.doesNotMatch(workflow, /row\.status === "AMENDED" \? "Aggiornato" : "Finale"/);
  assert.match(workflow, /reportStatusText\(row\.status\)/);
  assert.match(patient, /preferredReport\(/);
  assert.match(patient, /report\.status === "ENTERED_IN_ERROR" \? statusBadge\("ENTERED_IN_ERROR"\)/);
});

test("C01.2 final: observations of an invalidated encounter are history, not current", async () => {
  const { currentObservations, observationStatusCode } = await projections();
  const rows = [
    { public_id: "inv", code: "HR", status: "FINAL", is_current: false, encounter_invalidated: true },
    { public_id: "ok", code: "HR", status: "FINAL", is_current: true, encounter_invalidated: false },
  ];
  assert.deepEqual(currentObservations(rows).map((r) => r.public_id), ["ok"]);
  assert.deepEqual(currentObservations(rows.map(({ is_current, ...r }) => r)).map((r) => r.public_id), ["ok"]);
  assert.equal(observationStatusCode(rows[0]), "ENCOUNTER_INVALIDATED");
});

test("C01.2 final: an invalidated correction without a newer valid value is reported explicitly", async () => {
  const { missingCurrentValues } = await projections();
  const chain = [
    { public_id: "cor", code: "HR", display: "Frequenza", status: "ENTERED_IN_ERROR", replaces_public_id: "org", effective_at: "2026-11-29T10:00:00Z", is_current: false },
    { public_id: "org", code: "HR", display: "Frequenza", status: "FINAL", superseded_by_public_id: "cor", effective_at: "2026-11-29T10:00:00Z", is_current: false },
  ];
  assert.deepEqual(missingCurrentValues(chain).map((r) => r.display), ["Frequenza"]);
  const withNew = [{ public_id: "new", code: "HR", status: "FINAL", effective_at: "2026-11-29T11:00:00Z", is_current: true }, ...chain];
  assert.deepEqual(missingCurrentValues(withNew), []);
});

test("C01.2 final: allergies needing verification are separated from confirmed ones", async () => {
  const { allergyAlerts } = await projections();
  const { confirmed, verification } = allergyAlerts([
    { public_id: "a", display: "Penicillina", assertion: "PRESENT", status: "ACTIVE", verification_required: true },
    { public_id: "b", display: "Lattice", assertion: "PRESENT", status: "ACTIVE", verification_required: false },
    { public_id: "c", display: "Vecchia", assertion: "PRESENT", status: "ENTERED_IN_ERROR" },
    { public_id: "d", display: "Risolta", assertion: "PRESENT", status: "RESOLVED" },
    { public_id: "e", assertion: "KNOWN_ABSENT", status: "ACTIVE", verification_required: true },
  ]);
  assert.deepEqual(confirmed.map((r) => r.public_id), ["b"]);
  assert.deepEqual(verification.map((r) => r.public_id), ["a", "e"]);
});

test("C01.2 final: an appointment with an invalidated clinical access is not shown as a plain check-in", async () => {
  const { appointmentStatusCode } = await projections();
  assert.equal(appointmentStatusCode({ status: "CHECKED_IN", clinical_access_invalidated: true }), "CLINICAL_ACCESS_INVALIDATED");
  assert.equal(appointmentStatusCode({ status: "CHECKED_IN", clinical_access_invalidated: false }), "CHECKED_IN");
  assert.equal(appointmentStatusCode({ status: "CANCELLED" }), "CANCELLED");
  const [components, reception, workflow, patient] = await Promise.all(["components", "reception-pages", "workflow-pages", "patient-pages"].map((n) => read(`../frontend/v2/js/${n}.mjs`)));
  for (const label of ['CLINICAL_ACCESS_INVALIDATED: ["Accesso clinico invalidato", "warning"]', 'ENCOUNTER_INVALIDATED: ["Da accesso invalidato", ""]', 'VERIFICATION_REQUIRED: ["Da verificare", "warning"]']) assert.ok(components.includes(label), label);
  // C03 MB-03: Reception pages use receptionStatusCode, which delegates to appointmentStatusCode (tests_v2/frontend_c03_reception.test.mjs).
  assert.match(reception, /statusBadge\(receptionStatusCode\(row\)\)/);
  assert.match(await read("../frontend/v2/js/reception-logic.mjs"), /: appointmentStatusCode\(row\)\)/);
  assert.match(workflow, /statusBadge\(appointmentStatusCode\(row\)\)/);
  assert.match(patient, /statusBadge\(appointmentStatusCode\(row, "patient"\)\)/);  // decision 3: patient wording
  assert.doesNotMatch(workflow, /"data-label": "Stato" \}, statusBadge\(row\.status\)/);
});

test("C01.2 final: approved warning text and a new authorized report after an invalidated one", async () => {
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  assert.match(pages, /Documento invalidato\. Non deve essere utilizzato per assumere decisioni cliniche\./);
  assert.match(pages, /function doctorInvalidatedReportWithNew/);
  assert.match(pages, /doctorNewReportDraft\(\{ api, encounter, setLeaveGuard, navigate, onAccessLost \}\)/);
  assert.match(pages, /allergyAlerts\(/);
  assert.match(pages, /missingCurrentValues\(/);
});
