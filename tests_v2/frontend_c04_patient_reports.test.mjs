// C04 D6: Patient reports — document errors are explained (C04-F14), «Azzera filtri» clears every filter (C04-F16),
// the list never shows the record lock counter (C04-F17; the clinical version is on the detail page since C04-F43)
// and one status vocabulary (C04-F23).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { documentErrorText, documentFacts, formatFileSize } from "../frontend/v2/js/patient-logic.mjs";

test("document open/download failures get a specific, non-technical text", () => {
  assert.match(documentErrorText({ status: 404 }), /non è più disponibile/);
  assert.match(documentErrorText({ status: 409, code: "DOCUMENT_SOURCE_INVALIDATED" }), /invalidato/);
  assert.match(documentErrorText({ status: 403 }), /non è consultabile/);
  assert.match(documentErrorText({ name: "AbortError" }), /tempo/);
  assert.match(documentErrorText({ name: "TimeoutError" }), /tempo/);   // api-client AbortSignal.timeout(15000)
  assert.match(documentErrorText(new Error("boom")), /Riprova/);
});

test("the report list never shows the record lock counter as a version (C04-F17, now on the detail page only)", () => {
  const list = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.equal(/Versione \$\{row\.version\}/.test(list), false);
});

test("report pages: explicit filter reset, safe blob lifetime, error handling, one status vocabulary", () => {
  const list = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.equal(list.includes("`Versione ${row.version}`"), false);
  // C11 mockup 02 v2: «Azzera filtri» clears the period and the type (they replace the year and type selects)
  assert.match(list, /const resetFilters = \(\) => \{ period\.reset\(\); type\.value = ""; render\(\);/);
  // C04-F43 supersedes the list label of C04-F17: the list no longer reads each report (version shown on the detail page only)
  assert.equal(list.includes(".replace(/^Referto\\s*/i, \"\")"), false);
  const detail = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.equal(detail.includes("URL.revokeObjectURL(url), 1000"), false);
  assert.match(detail, /documentErrorText\(/);
  assert.equal(detail.includes("Visualizza versione corrente"), false);
});

test("C04-F41: a small attachment is never shown as 0 KB", () => {
  assert.equal(formatFileSize(45), "1 KB");
  assert.equal(formatFileSize(1536), "2 KB");
  assert.equal(formatFileSize(3 * 1_048_576), "3 MB");
  assert.equal(formatFileSize(1_048_064), "1 MB");         // review R10: never «1024 KB»
  assert.equal(formatFileSize(1_048_575), "1 MB");
  assert.equal(formatFileSize(1_047_551), "1023 KB");
  assert.equal(formatFileSize(0), null);
  assert.equal(formatFileSize("x"), null);
  const source = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  // C11 D-FIG-54: the page shows the size through documentFacts, which keeps the same rule (never 0 KB).
  assert.match(source, /documentFacts\(document\)/);
  assert.deepEqual(documentFacts({ size_bytes: 45 }).details, ["1 KB"]);
  assert.deepEqual(documentFacts({ size_bytes: 1_048_064 }).details, ["1 MB"]);
});

test("C04-F43: the report list does not read every report (no N+1, no self-access entries per list visit)", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const start = source.indexOf("export function patientReports(");
  const body = source.slice(start, source.indexOf("\nexport function", start + 10));
  assert.equal(body.includes("getReport("), false);
  assert.equal(body.includes("detailById"), false);
  assert.match(body, /api\.listReports\(/);
});

test("C04-F44: the report sheet states the birth date with neutral wording", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.equal(source.includes("Nato il"), false);
  assert.match(source, /`Data di nascita: \$\{formatDate\(profile\.date_of_birth/);
});
