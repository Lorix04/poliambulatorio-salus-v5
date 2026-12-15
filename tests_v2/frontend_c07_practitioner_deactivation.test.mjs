// C07 DEC-C07-06 / EXT-C07-04: the impact counts of a practitioner deactivation are shown only when every one is a
// non-negative integer (null, "", missing, negative or non-integer never become 0); error mapping never claims success.
import test from "node:test";
import assert from "node:assert/strict";
import { PRACTITIONER_DEACTIVATION_REASONS, impactCounts, lifecycleError } from "../frontend/v2/js/practitioner-deactivation.mjs";

const good = { future_appointments: 3, open_encounters: 0, active_care_relationships: 2, nurse_assignments: 1, own_participations: 0 };

test("valid counts are returned unchanged, zero included", () => {
  assert.deepEqual(impactCounts({ counts: good }), good);
});

test("any invalid count makes the whole impact unknown", () => {
  for (const bad of [null, "", undefined, -1, 1.5, "3", Number.NaN]) {
    assert.equal(impactCounts({ counts: { ...good, open_encounters: bad } }), null, String(bad));
  }
  const missing = { ...good }; delete missing.nurse_assignments;
  assert.equal(impactCounts({ counts: missing }), null);
  assert.equal(impactCounts({}), null);
  assert.equal(impactCounts(null), null);
});

test("errors are told apart and an unknown outcome is never reported as done", () => {
  assert.match(lifecycleError({ status: 412 }), /modificato nel frattempo/);
  assert.match(lifecycleError({ status: 409 }), /non è più attivo/);
  assert.match(lifecycleError({ status: 422 }), /Motivo non valido/);
  assert.match(lifecycleError(new TypeError("Failed to fetch")), /Esito non confermato/);
});

test("the reasons are a closed list of administrative codes", () => {
  assert.deepEqual(PRACTITIONER_DEACTIVATION_REASONS.map(([code]) => code),
    ["LEFT_ORGANIZATION", "TEMPORARY_SUSPENSION", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION"]);
  for (const [code] of PRACTITIONER_DEACTIVATION_REASONS) assert.match(code, /^[A-Z0-9_]+$/);   // server pattern
});
