// C04.2 F49 (C041-F2-2): «Tu» comes only from the server's `own` flag (decided by identity), never from the role alone.
import test from "node:test";
import assert from "node:assert/strict";
import { accessRowView } from "../frontend/v2/js/patient-privacy-logic.mjs";

test("a row is «Tu» only when the server says it is the patient's own", () => {
  const own = accessRowView({ actor_role: "PATIENT", event_code: "REPORT_READ", own: true });
  assert.equal(own.subject, "Tu");
  assert.equal(own.own, true);
});

test("a PATIENT-role row the server did not mark as own is never «Tu»", () => {
  for (const row of [{ actor_role: "PATIENT", own: false }, { actor_role: "PATIENT" }]) {
    const view = accessRowView({ ...row, event_code: "PATIENT_RECORD_READ" });
    assert.notEqual(view.subject, "Tu");
    assert.equal(view.own, false);
  }
});

test("an operator row stays the operator even if a wrong flag arrives", () => {
  const view = accessRowView({ actor_role: "DOCTOR", event_code: "DOSSIER_READ", own: true });
  assert.equal(view.subject, "Medico");
  assert.equal(view.own, false);
});
