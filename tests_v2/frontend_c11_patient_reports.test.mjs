// C11 Paziente › Referti (owner mockup 02_paziente_referti_v2, approved 2026-12-21): period filter, month groups, calendar marks.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { filterReports, groupByMonth, nextRange, PERIOD_PRESETS, periodText, presetPeriod, reportMarks, spokenMarks } from "../frontend/v2/js/report-period.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const row = (public_id, day, status = "FINAL", report_type = "CLINICAL") => ({ public_id, day, status, report_type });
const ROWS = [row("a", "2026-12-21"), row("b", "2026-12-21", "ENTERED_IN_ERROR", "VISIT_REPORT"), row("c", "2026-10-02", "ENTERED_IN_ERROR"), row("d", "2025-11-26", "AMENDED")];
const ids = (rows) => rows.map((item) => item.public_id).join("");

test("quick choices: the four periods end today; «Tutto» has no limits", () => {
  assert.deepEqual(PERIOD_PRESETS.map(([, label]) => label), ["Ultimo mese", "Ultimi 6 mesi", "Quest’anno", "Tutto"]);
  assert.deepEqual(presetPeriod("month", "2026-12-21"), { preset: "month", from: "2026-11-21", to: "2026-12-21" });
  assert.deepEqual(presetPeriod("month", "2027-03-31"), { preset: "month", from: "2027-02-28", to: "2027-03-31" });
  assert.deepEqual(presetPeriod("six", "2026-12-21"), { preset: "six", from: "2026-06-21", to: "2026-12-21" });
  assert.deepEqual(presetPeriod("year", "2026-12-21"), { preset: "year", from: "2026-01-01", to: "2026-12-21" });
  assert.deepEqual(presetPeriod("all", "2026-12-21"), { preset: "all", from: null, to: null });
});

test("custom period: first day, then last day, in either order; a third click starts again", () => {
  const start = nextRange(presetPeriod("all", "2026-12-21"), "2026-10-05");
  assert.deepEqual(start, { preset: null, from: "2026-10-05", to: null });
  assert.deepEqual(nextRange(start, "2026-10-12"), { preset: null, from: "2026-10-05", to: "2026-10-12" });
  assert.deepEqual(nextRange(start, "2026-10-01"), { preset: null, from: "2026-10-01", to: "2026-10-05" });
  assert.deepEqual(nextRange(start, "2026-10-05"), { preset: null, from: "2026-10-05", to: "2026-10-05" });
  assert.deepEqual(nextRange(nextRange(start, "2026-10-12"), "2026-10-20"), { preset: null, from: "2026-10-20", to: null });
});

test("the period text is short and always carries the year", () => {
  assert.equal(periodText({ preset: "six", from: "2026-06-21", to: "2026-12-21" }), "Ultimi 6 mesi");
  assert.equal(periodText({ preset: null, from: "2026-10-05", to: "2026-10-05" }), "5 ott 2026");
  assert.equal(periodText({ preset: null, from: "2026-10-05", to: "2026-10-12" }), "5 – 12 ott 2026");
  assert.equal(periodText({ preset: null, from: "2026-11-21", to: "2026-12-21" }), "21 nov – 21 dic 2026");
  assert.equal(periodText({ preset: null, from: "2025-11-26", to: "2026-05-19" }), "26 nov 2025 – 19 mag 2026");
});

test("filters: both ends of the period are included and the type is combined", () => {
  const all = presetPeriod("all", "2026-12-21");
  assert.equal(ids(filterReports(ROWS, all, "")), "abcd");
  assert.equal(ids(filterReports(ROWS, { from: "2026-10-02", to: "2026-12-21" }, "")), "abc");
  assert.equal(ids(filterReports(ROWS, { from: "2026-10-03", to: "2026-12-20" }, "")), "");
  assert.equal(ids(filterReports(ROWS, all, "VISIT_REPORT")), "b");
});

test("month groups: newest first, whatever the order received", () => {
  const groups = groupByMonth([ROWS[3], ROWS[2], ROWS[0], ROWS[1]]);
  assert.deepEqual(groups.map(([month, rows]) => [month, ids(rows)]), [["2026-12", "ab"], ["2026-10", "c"], ["2025-11", "d"]]);
});

test("calendar marks: green for a valid report, red for an invalidated one, spoken in words too", () => {
  assert.deepEqual(reportMarks(ROWS, "2026-12-21"), { total: 2, invalidated: 1 });
  assert.deepEqual(reportMarks(ROWS, "2026-10"), { total: 1, invalidated: 1 });
  assert.deepEqual(reportMarks(ROWS, "2026-09"), { total: 0, invalidated: 0 });
  assert.equal(spokenMarks({ total: 2, invalidated: 1 }), ", 2 referti, 1 invalidato");
  assert.equal(spokenMarks({ total: 1, invalidated: 0 }), ", 1 referto");
  assert.equal(spokenMarks({ total: 0, invalidated: 0 }), "");
});

const workflow = read("../frontend/v2/js/workflow-pages.mjs");
const page = workflow.slice(workflow.indexOf("export function patientReports("), workflow.indexOf("\nfunction privacyTable("));
const picker = read("../frontend/v2/js/report-period.mjs");
const css = read("../frontend/v2/styles/pages.css");

test("page: an invalidated report says «Non più valido» and never the reason, the doctor or a date the API does not give", () => {
  assert.match(page, /"Non più valido"/);
  assert.equal(/reason|motivo|invalidated_at|practitioner|doctor/i.test(page), false);
  // only fields of the Patient summary of GET /api/v2/reports
  const fields = new Set([...page.matchAll(/\brow\.([a-z_]+)/g)].map((match) => match[1]));
  for (const field of fields) assert.ok(["public_id", "report_type", "status", "created_at", "day"].includes(field), `unexpected field ${field}`);
});

test("page: «Azzera filtri» is hidden while no filter is active", () => {
  assert.match(page, /reset\.hidden = !\(period\.value\.from \|\| type\.value\)/);
});

test("picker: shared sheet and calendar logic, future days disabled, no inline style attribute (CSP)", () => {
  assert.match(picker, /from "\.\/bottom-sheet\.mjs"/);
  assert.match(picker, /from "\.\/date-picker\.mjs"/);
  assert.match(picker, /disabled: day > today/);
  assert.equal(/style:|setAttribute\("style"/.test(picker), false);
});

test("styles: popover from 40rem, compact on low windows, row columns fit the narrowest row layout, tokens only", () => {
  const block = css.slice(css.indexOf("/* C11 Paziente › Referti"), css.indexOf("/* end C11 Paziente › Referti"));
  assert.ok(block.length > 500, "style block not found");
  assert.match(block, /@media \(min-width:40\.0625rem\)/);
  assert.match(block, /@media \(min-width:40\.0625rem\) and \(max-height:45rem\)/);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(block), false);
  assert.match(block, /\.report-archive__row\{[^}]*grid-template-columns:2\.75rem minmax\(0,1fr\) minmax\(0,1\.15fr\) 7\.25rem auto/);
});

test("style: on phones up to 420 px «Non più valido» has its own line under the badge, so it never breaks in two", () => {
  assert.match(css, /@media \(max-width:26\.25rem\)\{\s*\.report-archive__invalid\{grid-area:4\/2\/5\/4;/);
});
