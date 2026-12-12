// C05.2 C052-AUD-01 (UI part): the Auditor list and detail name the resource type of clinical-assertion events in Italian.
// The server stores the model name (Allergy, Problem, MedicationStatement, Observation, Encounter); the old map used
// upper-case keys, so the raw English type was shown. Only the resource TYPE is named: no clinical content is added.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../frontend/v2/js/governance-pages.mjs", import.meta.url), "utf8");

test("AUD-01 UI: resource types of clinical-assertion events have Italian names, case-insensitively", () => {
  for (const [key, label] of [["ALLERGY", "Allergia"], ["PROBLEM", "Problema clinico"], ["MEDICATIONSTATEMENT", "Farmaco dichiarato"], ["OBSERVATION", "Parametro clinico"]]) {
    assert.match(source, new RegExp(`${key}:'${label}'`));
  }
  assert.match(source, /const targetName = \(type\) => targetNames\[String\(type \|\| ''\)\.toUpperCase\(\)\] \|\| nameOf\(targetNames, type\);/);
  assert.equal((source.match(/nameOf\(targetNames,\s*r(ow)?\.target_type\)/g) || []).length, 0);
  assert.equal((source.match(/targetName\(r(ow)?\.target_type\)/g) || []).length, 2);
});
