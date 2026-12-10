// C04.1 F32: the Patient appointments page and home read the list once and resolve names from the catalogue
// (the list now carries service/practitioner/location public ids): no GET /appointments/{id} per row.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const workflow = readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
const patient = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const slice = (source, name) => { const start = source.indexOf(`export function ${name}(`); return source.slice(start, source.indexOf("\nexport function", start + 10)); };

test("the appointments page makes no per-row detail read", () => {
  const page = slice(workflow, "patientAppointments");
  assert.doesNotMatch(page, /scheduling\.load\(/);
  assert.match(page, /appointmentTabs\(rows\)/);
});

test("the appointments page renders no field the catalogue never returns", () => {
  const page = slice(workflow, "patientAppointments");
  assert.doesNotMatch(page, /service\?\.description|location\.address|practitioner\.specialty/);
});

test("the home reads the next appointment from the list", () => {
  const home = slice(patient, "patientHome");
  assert.doesNotMatch(home, /scheduling\.load\(/);
});
