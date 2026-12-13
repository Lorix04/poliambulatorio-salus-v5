import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { ROUTES } from "../frontend/v2/js/router.mjs";
import { mapVitalCodes, mergeConfirmedObservation } from "../frontend/v2/js/nurse-pages.mjs";

test("Nurse recent readings merge confirmed server records without duplicates", () => {
  const original = { public_id: "a", effective_at: "2026-10-01T08:00:00Z", value_numeric: "73.000000" };
  const confirmed = { public_id: "b", effective_at: "2026-10-01T10:00:00+02:00", value_numeric: "69.000000" };
  const history = [original];
  const updated = mergeConfirmedObservation(history, confirmed);
  assert.deepEqual(updated, [confirmed, original]);
  assert.deepEqual(history, [original]);
  const replay = { ...confirmed, version: 2 };
  assert.deepEqual(mergeConfirmedObservation(updated, replay), [replay, original]);
  const older = { public_id: "c", effective_at: "2026-10-01T07:00:00Z", value_numeric: "80.000000" };
  assert.deepEqual(mergeConfirmedObservation(updated, older), [confirmed, original, older]);
});

const read = (file) => readFileSync(new URL(file, import.meta.url), "utf8");
const testCodes = [
  { public_id: "s", category: "VITAL", code: "8480-6", display: "Pressione arteriosa sistolica" },
  { public_id: "d", category: "VITAL", code: "8462-4", display: "Pressione arteriosa diastolica" },
  { public_id: "h", category: "OBSERVATION", code: "8867-4", display: "Frequenza cardiaca" },
  { public_id: "o", category: "VITAL", code: "59408-5", display: "Saturazione ossigeno" },
];

test("F42 Nurse routes exist and remain role-gated", () => {
  const expected = ["/app/nurse/today", "/app/nurse/accesses", "/app/nurse/activities", "/app/nurse/encounters/:id", "/app/nurse/encounters/:id/observations"];
  for (const url of expected) assert.equal(ROUTES.find((r) => r[0] === url)?.[2], "NURSE");
});
test("F42 vital mapping uses only explicit numeric clinical codes and original IDs", () => {
  const mapped = mapVitalCodes(testCodes);
  assert.equal(mapped.systolic.public_id, "s");
  assert.equal(mapped.diastolic.public_id, "d");
  assert.equal(mapped.heart.public_id, "h");
  assert.equal(mapped.saturation.public_id, "o");
  assert.equal(mapped.notes, null);
});
test("F42 does not mislabel generic blood pressure as systolic or diastolic", () => {
  const mapped = mapVitalCodes([{ category: "VITAL", code: "BP", public_id: "generic", display: "Pressione arteriosa" }]);
  assert.equal(mapped.systolic, undefined);
  assert.equal(mapped.diastolic, undefined);
});
test("F42 ignores clinical code categories that cannot represent observations", () => {
  assert.equal(mapVitalCodes([{ ...testCodes[0], category: "ALLERGY" }]).systolic, undefined);
});
test("F42 Nurse shell distinguishes today, accesses and activities navigation", () => {
  const shell = read("../frontend/v2/js/shells.mjs");
  assert.match(shell, /\["\/app\/nurse\/accesses", "calendar-days", "Accessi assegnati"/);
  assert.match(shell, /\["\/app\/nurse\/activities", "file-text", "Attività"/);
  assert.match(shell, /role === "NURSE" &&/);
});
test("F42 does not fake task completion, chart values, or a missing notes endpoint", () => {
  const source = read("../frontend/v2/js/nurse-pages.mjs");
  // C06 ADR-049 Rev2 adaptation: the same encounter-scoped create, now with the operation token of that single reading.
  assert.match(source, /api\.createObservation\(encounter\.public_id, item\.payload, ready\.key\)/);
  assert.doesNotMatch(source, /api\.completeEncounter\(/);
  assert.match(source, /if \(mapped\.notes\) notes\.disabled = false/);
  assert.match(source, /item\.control\.value = ""/);
});
