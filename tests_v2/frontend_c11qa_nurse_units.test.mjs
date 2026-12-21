// C11-QA Q-19: the Nurse form must send the unit the organization's catalog accepts (ADR-048 §6: exact code, no synonym),
// not a fixed label. The server refuses "bpm" when the definition says "/min" (tests_v2/test_c06_nurse_catalogs.py).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { unitLabel, vitalUnit } from "../frontend/v2/js/nurse-pages.mjs";

test("Q-19 the catalog unit wins over the default label", () => {
  assert.equal(vitalUnit({ unit_codes: ["/min"] }, "bpm"), "/min");
  assert.equal(vitalUnit({ unit_codes: ["mm[Hg]"] }, "mmHg"), "mm[Hg]");
});
test("Q-19 the default stays when the catalog accepts it or declares no unit", () => {
  assert.equal(vitalUnit({ unit_codes: ["%", "1"] }, "%"), "%");
  assert.equal(vitalUnit({ unit_codes: [] }, "bpm"), "bpm");
  assert.equal(vitalUnit({}, "bpm"), "bpm");
  assert.equal(vitalUnit(undefined, "bpm"), "bpm");
});
test("Q-19 the save path uses vitalUnit for every fixed vital field", () => {
  const source = readFileSync(new URL("../frontend/v2/js/nurse-pages.mjs", import.meta.url), "utf8");
  assert.match(source, /unit_code: vitalUnit\(mapped\[key\], unit\)/);
  assert.doesNotMatch(source, /value_numeric: Number\(ctrl\.value\), unit_code: unit,/);
});

test("Q-19 follow-up: the review and history show a readable unit, the payload keeps the exact catalog code", () => {
  assert.equal(unitLabel("mm[Hg]"), "mmHg");
  // independent review F3: "/min" is any per-minute value (also the respiratory rate): never relabelled as beats
  assert.equal(unitLabel("/min"), "/min");
  assert.equal(unitLabel("%"), "%");
  assert.equal(unitLabel(null), "");
  const source = readFileSync(new URL("../frontend/v2/js/nurse-pages.mjs", import.meta.url), "utf8");
  assert.match(source, /formatClinicalDecimal\(String\(payload\.value_numeric\)\) : payload\.value_text, unitLabel\(payload\.unit_code\)\]/);
  assert.match(source, /\$\{unitLabel\(row\.unit_code\)\}/);
});

test("review F4: only a known synonym replaces the default; an unrelated catalog unit is never sent for a value typed in mmHg/bpm", () => {
  assert.equal(vitalUnit({ unit_codes: ["kPa"] }, "mmHg"), "mmHg");          // the server refuses it: no silent wrong unit
  assert.equal(vitalUnit({ unit_codes: ["kPa", "mm[Hg]"] }, "mmHg"), "mm[Hg]");
  assert.equal(vitalUnit({ unit_codes: ["/s"] }, "bpm"), "bpm");
});
