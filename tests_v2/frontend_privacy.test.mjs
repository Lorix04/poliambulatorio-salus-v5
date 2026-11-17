import test from "node:test";
import assert from "node:assert/strict";

import { accessLabel, consentLabel } from "../frontend/v2/js/privacy.mjs";

test("consent history label contains purpose and notice but no internal identifiers", () => {
  const row = {
    public_id: "internal-evidence-id",
    decision: "GRANTED",
    purpose_code: "CARE_DELIVERY",
    notice_version: "2026.1",
  };
  const value = consentLabel(row);
  assert.equal(value, "Concesso · CARE_DELIVERY · informativa 2026.1");
  assert.doesNotMatch(value, /internal-evidence-id/);
});

test("access log label renders only the minimized API projection", () => {
  const row = {
    occurred_at: "2026-08-27T10:00:00Z",
    event_code: "REPORT_READ",
    actor_role: "DOCTOR",
    actor_user_id: "must-not-render",
    request_id: "must-not-render",
  };
  const value = accessLabel(row, "it-IT");
  assert.match(value, /REPORT_READ/);
  assert.match(value, /DOCTOR/);
  assert.doesNotMatch(value, /must-not-render/);
});
