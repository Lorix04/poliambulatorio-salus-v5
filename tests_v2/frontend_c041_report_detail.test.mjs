// C04.1 F60 + F49: the report page names the real service and takes the patient's identity from the report read,
// without a second identity read (GET /patients/me wrote a «Tu» PATIENT_RECORD_READ on every report view).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { reportServiceLabel } from "../frontend/v2/js/patient-pages.mjs";

const source = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const reportPage = source.slice(source.indexOf("export function patientReport"), source.indexOf("export function", source.indexOf("export function patientReport") + 10));

test("the report page makes no second identity read", () => {
  assert.doesNotMatch(reportPage, /getOwnPatient/);
  assert.match(reportPage, /const profile = row\.patient \|\| null;/);
});

test("the service is the booked one; without it the line is omitted, never a label guessed from the type", () => {
  assert.equal(reportServiceLabel({ service_name: "Ecografia addome", report_type: "CLINICAL" }), "Ecografia addome");
  assert.equal(reportServiceLabel({ report_type: "CLINICAL" }), null);
  assert.equal(reportServiceLabel({}), null);
  assert.match(reportPage, /const service = reportServiceLabel\(row\);/);
  assert.match(reportPage, /service \? h\("div", \{ className: "patient-report-paper__identity-block" \}, h\("strong", \{ text: "Prestazione" \}\)/);
});
