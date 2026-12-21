// C11-QA (collaudo realistico): Patient findings fixed in the frontend.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import "../frontend/v2/js/patient-change-sheet.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const sheet = read("../frontend/v2/js/patient-change-sheet.mjs");
const workflow = read("../frontend/v2/js/workflow-pages.mjs");

test("Q-21: a 412 in the change sheet re-reads the visit, so the page suspends the commands and offers «Ricarica i dettagli»", () => {
  assert.match(sheet, /onStale = \(\) => \{\}/);
  const fail = sheet.slice(sheet.indexOf("const fail = (error, area) => {"), sheet.indexOf("const runCommand"));
  assert.match(fail, /if \(error\?\.status === 412\) onStale\(\);/);
  assert.match(workflow, /onStale: \(\) => refreshControls\(\),/);
});

test("Q-24: the Patient report has no invented organization name and states its status once (the badge)", () => {
  const pages = read("../frontend/v2/js/patient-pages.mjs");
  const report = pages.slice(pages.indexOf("export function patientReport("), pages.indexOf("const documents = h(\"section\", { className: \"patient-report-documents\" }"));
  assert.doesNotMatch(report, /Centro Medico Polispecialistico/);
  assert.doesNotMatch(report, /h\("strong", \{ text: "Stato" \}\)/);
  assert.doesNotMatch(report, /Referto finalizzato e disponibile/);
  assert.match(report, /statusBadge\(version\.status\)/);
});

test("Q-21: in the change sheet a 412 says what happened, without contradicting the «Ricarica i dettagli» button", () => {
  const describe = sheet.slice(sheet.indexOf("const describe = (error) => {"), sheet.indexOf("const fail = (error, area) => {"));
  assert.doesNotMatch(describe, /Chiudi e ricarica la pagina/);
  assert.match(describe, /I dati sono cambiati nel frattempo: la modifica non è stata registrata\./);   // keeps the macro_sprint2 contract wording
});
