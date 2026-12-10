// C04.1 QA (real Chrome, 412 on the Patient profile): the save outcome was prepended above the visible form without
// focus, and a repeated 412 stacked stale-data alerts (only `.alert` was removed). Every outcome now replaces the previous
// one, takes the focus and comes into view.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const start = source.indexOf("export function patientProfile(");
const profile = source.slice(start, source.indexOf("\nexport function", start + 10));

test("profile save outcomes replace each other, take the focus and come into view", () => {
  assert.ok(profile.length > 1000, "patientProfile not found");
  assert.match(profile, /const showSaveOutcome = \(node\) =>/);
  assert.match(profile, /querySelectorAll\("\.alert, \.stale-data-alert"\)/);
  assert.match(profile, /showSaveOutcome\(alertBox\("Nessuna modifica da salvare\.", "info"\)\)/);
  assert.match(profile, /showSaveOutcome\(alertBox\("Recapiti aggiornati\.", "success"\)\)/);
  assert.match(profile, /showSaveOutcome\(error\.status === 412 \|\| error\.status === 409 \? staleDataAlert\(load[,)]/);  // C04.1 UX-8: the Patient title argument is pinned in frontend_c041_stale_copy
  assert.equal(profile.match(/form\.prepend\(/g).length, 1);  // only inside showSaveOutcome
});
