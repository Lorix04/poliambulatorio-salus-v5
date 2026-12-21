// C11 lot L1 (owner review 2026-12-20): D-FIG-09 «Altre date», D-FIG-54 document rows, D-FIG-17 staff fiscal code masking.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { documentFacts } from "../frontend/v2/js/patient-logic.mjs";
import { maskFiscalCode, staffPatientIdentity } from "../frontend/v2/js/reception-logic.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const doctorPages = read("../frontend/v2/js/doctor-pages.mjs");
const patientPages = read("../frontend/v2/js/patient-pages.mjs");
const workflowPages = read("../frontend/v2/js/workflow-pages.mjs");
const receptionPages = read("../frontend/v2/js/reception-pages.mjs");

// The server contract of a document summary (app/v2/documents/service.py DocumentService.summary).
const SERVER_ROW = { public_id: "d1", kind: "CLINICAL", category: "REPORT", status: "AVAILABLE", version: 1,
  file_name: "document.pdf", mime_type: "application/pdf", size_bytes: 151075, created_at: "2026-12-20T18:15:04+00:00" };

test("D-FIG-54: a document row is described from the server fields, so two uploads can be told apart", () => {
  assert.deepEqual(documentFacts(SERVER_ROW, { reportVersion: 1 }),
    { title: "Documento PDF", details: ["148 KB", "Caricato il 20/12/2026 alle 19:15", "Versione 1 del referto"] });
  const image = documentFacts({ ...SERVER_ROW, file_name: "document.png", mime_type: "image/png", size_bytes: 2048, created_at: "2026-12-21T08:05:00+00:00" });
  assert.deepEqual(image, { title: "Immagine PNG", details: ["2 KB", "Caricato il 21/12/2026 alle 09:05"] });
  assert.equal(documentFacts({ ...SERVER_ROW, mime_type: "image/jpeg" }).title, "Immagine JPEG");
  // a real display name (not the generic stored one) is kept as the title
  assert.equal(documentFacts({ ...SERVER_ROW, file_name: "esame-sangue.pdf" }).title, "esame-sangue.pdf");
  // missing optional facts are left out, never shown as «undefined» or «0 KB»
  assert.deepEqual(documentFacts({ public_id: "d2" }), { title: "Documento clinico", details: [] });
});

test("D-FIG-54: Doctor and Patient read the server contract, not the names the server never sends", () => {
  for (const field of ["display_filename", "byte_size"]) assert.doesNotMatch(doctorPages, new RegExp(`row\\.${field}`));
  assert.match(doctorPages, /documentFacts\(row, \{ reportVersion: row\.version_no \}\)/);
  assert.match(patientPages, /documentFacts\(document\)/);
});

test("D-FIG-17: staff screens show the fiscal code masked with one rule", () => {
  assert.equal(staffPatientIdentity({ date_of_birth: "1980-01-01", fiscal_code: "RSSMRA80A01H501U" }), "01/01/1980 · RSS•••••••••501U");
  assert.equal(staffPatientIdentity({ date_of_birth: "1980-01-01", fiscal_code: null }), "01/01/1980");
  assert.equal(staffPatientIdentity({ fiscal_code: "RSSMRA80A01H501U" }), "RSS•••••••••501U");
  // booking review, patients list and patient detail never print the stored code itself
  assert.doesNotMatch(workflowPages, /patient\.fiscal_code\]/);
  assert.doesNotMatch(workflowPages, /text: row\.fiscal_code/);
  assert.match(workflowPages, /maskFiscalCode\(row\.fiscal_code\)/);
  assert.match(workflowPages, /staffPatientIdentity\(patient\)/);
  assert.doesNotMatch(receptionPages, /fiscal_code\.slice\(/);
  assert.match(receptionPages, /maskFiscalCode\(patient\.fiscal_code\)/);
  // the edit form keeps the full code (the field must be editable); the Patient sees their own code in full (owner decision)
  assert.match(receptionPages, /name: "fiscal_code", maxlength: "32", value: patient\.fiscal_code \|\| ""/);
  assert.match(patientPages, /\["Codice fiscale", row\.fiscal_code \|\| "Non disponibile"\]/);
  assert.equal(maskFiscalCode("RSSMRA80A01H501U"), "RSS•••••••••501U");
});

test("D-FIG-09: «Altre date» opens the calendar in step 3 instead of going back to a hidden field", () => {
  // owner design 2026-12-20: the visible field of the first L1 version became the month calendar (date-picker.mjs)
  assert.doesNotMatch(workflowPages, /const changeBookingDate/);
  assert.match(workflowPages, /datePicker\(\{ id: "booking-other-date"/);
  const css = read("../frontend/v2/styles/components.css");
  assert.doesNotMatch(css, /\.date-picker__popover\{[^}]*clip/);
  assert.match(css, /\.date-picker__popover\[hidden\]\{display:none\}/);
});
