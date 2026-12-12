import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const ROOT = process.env.SALUS_FE_ROOT ? new URL(`file:///${process.env.SALUS_FE_ROOT.replaceAll("\\", "/")}/`) : new URL("../frontend/v2/js/", import.meta.url);
const read = (name) => readFile(new URL(name, ROOT), "utf8");
const projections = () => import(new URL("clinical-projections.mjs", ROOT).href);

test("Decision 2: allergy states are confirmed, to verify, none known, or unavailable", async () => {
  const { allergyOverview, allergyAlerts } = await projections();
  assert.equal(allergyOverview([{ assertion: "PRESENT", status: "ACTIVE", display: "Penicillina" }]).state, "CONFIRMED");
  assert.equal(allergyOverview([{ assertion: "PRESENT", status: "ACTIVE", verification_required: true }]).state, "VERIFY");
  assert.equal(allergyOverview([{ assertion: "KNOWN_ABSENT", status: "ACTIVE" }]).state, "NONE_KNOWN");
  assert.equal(allergyOverview([{ assertion: "UNKNOWN", status: "ACTIVE" }]).state, "UNAVAILABLE");
  assert.equal(allergyOverview([]).state, "UNAVAILABLE");
  assert.equal(allergyOverview([{ assertion: "PRESENT", status: "ENTERED_IN_ERROR" }]).state, "UNAVAILABLE");
  // neither "Nessuna allergia nota" nor UNKNOWN may produce a confirmed allergy (and thus "Allergia documentata")
  assert.deepEqual(allergyAlerts([{ assertion: "KNOWN_ABSENT", status: "ACTIVE" }, { assertion: "UNKNOWN", status: "ACTIVE" }]).confirmed, []);
  const pages = await read("doctor-pages.mjs");
  for (const text of ["Nessuna allergia nota", "Informazione sulle allergie non disponibile"]) assert.ok(pages.includes(text), text);
});

test("Decision 1: a preliminary value never replaces a missing definitive value", async () => {
  // C05.2 A01.w: the notice text moved to the shared clinical-projections.mjs (missingValueNotice), used by doctor-pages.
  const pages = (await read("doctor-pages.mjs")) + (await read("clinical-projections.mjs"));
  assert.ok(pages.includes("Nessun valore definitivo corrente per"));
  assert.ok(pages.includes("un valore preliminare non lo sostituisce"));
});

test("Decision 3: staff see 'Accesso clinico invalidato', patients 'Registrazione della visita invalidata' with guidance", async () => {
  const { appointmentStatusCode } = await projections();
  const row = { status: "CHECKED_IN", clinical_access_invalidated: true };
  assert.equal(appointmentStatusCode(row), "CLINICAL_ACCESS_INVALIDATED");
  assert.equal(appointmentStatusCode(row, "patient"), "VISIT_RECORD_INVALIDATED");
  const [components, workflow] = await Promise.all([read("components.mjs"), read("workflow-pages.mjs")]);
  assert.ok(components.includes('VISIT_RECORD_INVALIDATED: ["Registrazione della visita invalidata", "warning"]'));
  assert.match(workflow, /"patient-appointment-row__status" \}, statusBadge\(appointmentStatusCode\(row, "patient"\)\)/);
  assert.match(workflow, /statusBadge\(appointmentStatusCode\(row, "patient"\)\)\)/);
  assert.ok(workflow.includes("contatta la struttura sanitaria"));
});

test("Decision 4: the nurse workspace shows the allergies of the assigned patient, read-only", async () => {
  const nurse = await read("nurse-pages.mjs");
  assert.match(nurse, /allergyOverview\(dossier\.allergies\)/);
  assert.match(nurse, /nurseAllergyPanel/);
  const panel = nurse.slice(nurse.indexOf("function nurseAllergyPanel"), nurse.indexOf("function nurseAllergyPanel") + 2500);
  assert.doesNotMatch(panel, /createClinicalAssertion|button/);
});

test("Decision 5: attachments of an invalidated report are listed as historical, marked invalid, without upload", async () => {
  const pages = await read("doctor-pages.mjs");
  const view = pages.slice(pages.indexOf("function doctorInvalidatedReport("), pages.indexOf("function doctorInvalidatedReportWithNew"));
  // Lotto 2 / MB-15: the invalidated view opens its historical attachments as an acknowledged consultation
  assert.match(view, /reportDocumentRows\(api, report, \{ acknowledgeInvalidated: true \}\)/);
  assert.ok(view.includes("Allegati storici di un documento invalidato"));
  assert.doesNotMatch(view, /doctorUploadForm/);
});

test("Delta review F-01: a coded absence statement is specific, never a general 'Nessuna allergia nota' nor a present allergy", async () => {
  const { allergyOverview } = await projections();
  assert.equal(allergyOverview([{ assertion: "KNOWN_ABSENT", status: "ACTIVE", code: null }]).state, "NONE_KNOWN");
  assert.equal(allergyOverview([{ assertion: "KNOWN_ABSENT", status: "ACTIVE", code: "PEN", display: "Penicillina" }]).state, "UNAVAILABLE");
  const pages = await read("doctor-pages.mjs");
  // C05.2 adaptation (A–D UI): the same expression moved to the shared assertionItemText helper used by the list cell.
  assert.match(pages, /const assertionItemText = \(row\) => \(row\.assertion \? allergyStatementText\(row\) : row\.display/);
  assert.match(pages, /render:\(row\)=>h\("div", \{\}, h\("strong", \{ text: assertionItemText\(row\) \}\)/);
});

test("Delta review F-03/F-04: the banner lists every confirmed allergy; pending statements use neutral wording", async () => {
  const pages = await read("doctor-pages.mjs");
  // C05.2 adaptation (ADR-048 §4): every documented allergy is still listed; each now carries its verification qualifier.
  assert.match(pages, /confirmed\.map\(\(row\) => `\$\{row\.display \|\| "Allergia presente"\} \(\$\{allergyTier\(row\) === "DOCUMENTED_VERIFIED" \? "verificata" : "non verificata"\}\)`\)\.join\(", "\)/);
  // C05.2 adaptation (§16 CS52-02): the neutral pending wording moved, unchanged, to pendingAllergyNotice (per-cause provenance).
  const assertionLogic = await read("doctor-assertion-logic.mjs");
  assert.ok(assertionLogic.includes("Dichiarazione allergica da verificare: "));
  assert.match(pages, /alertBox\(pendingAllergyNotice\(verification\), "warning"\)/);
  const workflow = await read("workflow-pages.mjs");
  assert.match(workflow, /row\.status === "CHECKED_IN" && row\.clinical_access_invalidated \? alertBox\("La registrazione di questa visita/);
});

test("Q-F05: a definitive value invalidated directly, with only a preliminary left, raises the missing-definitive notice", async () => {
  const { missingCurrentValues } = await projections();
  const rows = [
    { public_id: "pre", code: "BP", display: "Pressione", status: "PRELIMINARY", effective_at: "2026-11-29T13:40:00Z", is_current: true },
    { public_id: "eie", code: "BP", display: "Pressione", status: "ENTERED_IN_ERROR", effective_at: "2026-11-29T13:30:00Z", is_current: false },
    { public_id: "old", code: "BP", display: "Pressione", status: "FINAL", effective_at: "2026-11-29T09:00:00Z", is_current: true },
  ];
  assert.deepEqual(missingCurrentValues(rows).map((r) => r.public_id), ["eie"]);
  const fixed = [{ public_id: "new", code: "BP", status: "FINAL", effective_at: "2026-11-29T14:00:00Z", is_current: true }, ...rows];
  assert.deepEqual(missingCurrentValues(fixed), []);
  const pages = (await read("doctor-pages.mjs")) + (await read("clinical-projections.mjs"));  // C05.2 A01.w
  assert.ok(pages.includes("l'ultimo valore definitivo registrato è stato invalidato"));
});

test("Visual defect V-01: the Preliminare badge stays inside the parameter label (4 grid children, no overlap with the date)", async () => {
  const pages = await read("doctor-pages.mjs");
  assert.match(pages, /h\("span", \{\}, row\.display, row\.status === "PRELIMINARY" \? statusBadge\("PRELIMINARY"\) : null\)/);
  assert.doesNotMatch(pages, /\n\s+row\.status === "PRELIMINARY" \? statusBadge\("PRELIMINARY"\) : null,\n\s+h\("time"/);
});

test("Visual defect V-02: the mobile allergy class is applied only to the confirmed banner, never to the pending alert or its wrapper", async () => {
  const pages = await read("doctor-pages.mjs");
  assert.doesNotMatch(pages, /allergy\?\.classList\.toggle\("doctor-mobile-allergy", mobile\)/);
  assert.match(pages, /allergyBanner\?\.classList\.toggle\("doctor-mobile-allergy", mobile\)/);
});
