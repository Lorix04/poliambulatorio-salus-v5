// C05.1 CS-10 / L2-BL-01: Doctor report lists name the patient, the author and the current version, so drafts of
// different patients are no longer all labelled «Paziente assegnato».
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { reportListIdentity } from "../frontend/v2/js/doctor-logic.mjs";

const row = {
  public_id: "r1", report_type: "VISIT_REPORT", status: "DRAFT", version_no: 2, created_at: "2026-11-08T11:00:00Z",
  patient: { public_id: "p1", first_name: "Gaia", last_name: "Rossi", date_of_birth: "1984-03-12" },
  author: { display_name: "Dora Seconda", is_self: false },
};

test("CS-10: the list identity carries patient name, birth date, author and version", () => {
  assert.deepEqual(reportListIdentity(row), {
    patient: "Gaia Rossi", birthDate: "1984-03-12", author: "Redatto da Dora Seconda", version: "Versione 2",
  });
  assert.equal(reportListIdentity({ ...row, author: { display_name: "Io", is_self: true } }).author, "Redatto da te");
});

test("CS-10: a row without the new fields degrades without inventing an identity", () => {
  assert.deepEqual(reportListIdentity({ public_id: "r1", report_type: "CLINICAL", status: "FINAL" }), {
    patient: "Paziente non indicato", birthDate: null, author: null, version: null,
  });
});

test("CS-10: the drafts card and the reports page render the identity, not a placeholder", async () => {
  const source = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /Paziente assegnato/);
  const today = source.slice(source.indexOf("export function doctorTodayPage"), source.indexOf("export function doctorAccessesPage"));
  assert.match(today, /reportListIdentity\(row\)/);
  const reports = source.slice(source.indexOf("doctor-report-status"));
  assert.match(reports, /reportListIdentity\(row\)/);
});
