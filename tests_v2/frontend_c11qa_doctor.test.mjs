// C11-QA (collaudo realistico): Doctor findings fixed in the frontend.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";

const doctor = fs.readFileSync(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");

test("Q-17: the doctor's screens write a date of birth in one format, with the four-digit year", () => {
  assert.doesNotMatch(doctor, /(date_of_birth|birthDate), \{ dateStyle: "short" \}/, "dateStyle short gives 12/03/80");
  assert.match(doctor, /const birthDay = \(value\) => doctorDate\(value, \{ day: "2-digit", month: "2-digit", year: "numeric" \}\);/);
  const sample = new Intl.DateTimeFormat("it-IT", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Europe/Rome" }).format(new Date("1980-03-12T00:00:00Z"));
  assert.equal(sample, "12/03/1980");
  for (const line of doctor.split("\n").filter((text) => /date_of_birth|birthDate/.test(text) && /doctorDate\(/.test(text))) assert.match(line, /birthDay\(/, line.slice(0, 120));
});

test("Q-20: a new report's type is chosen from a list with a readable name, not typed as a code", () => {
  const draft = doctor.slice(doctor.indexOf("function doctorNewReportDraft("), doctor.indexOf("const fields = () =>", doctor.indexOf("function doctorNewReportDraft(")));
  assert.doesNotMatch(draft, /h\("input", \{ name: "report_type"/);
  assert.match(draft, /h\("select", \{ name: "report_type", required: true \}, h\("option", \{ value: "VISIT_REPORT", text: reportLabel\("VISIT_REPORT"\) \}\)\)/);
  assert.match(doctor, /form\.elements\.report_type\.disabled = locked; form\.elements\.body\.readOnly = locked;/);
});
