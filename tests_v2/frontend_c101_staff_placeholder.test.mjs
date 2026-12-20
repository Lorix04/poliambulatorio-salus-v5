// C10.1 D (Nurse /app/staff placeholder): the generic staff route never shows the obsolete placeholder to a role that
// has its own authorized landing; it sends the user there without changing the active role. A role code without a
// landing keeps an accessible page (handled in app.mjs), so the helper answers null for it.
import assert from "node:assert/strict";
import test from "node:test";

import { landingPath, staffPlaceholderTarget } from "../frontend/v2/js/router.mjs";

const session = (role_code, extra = {}) => ({ account_context: "STAFF", mfa_state: "SATISFIED", active_role: { role_code }, ...extra });

test("each staff role with a landing is sent to that landing, never to /app/staff", () => {
  for (const [role, target] of [["NURSE", "/app/nurse/today"], ["DOCTOR", "/app/doctor/today"], ["AUDITOR", "/app/auditor/audit"],
    ["HEALTH_MANAGER", "/app/manager/organization"], ["RECEPTION", "/app/reception/today"]]) {
    assert.equal(staffPlaceholderTarget(session(role)), target, role);
    assert.equal(staffPlaceholderTarget(session(role)), landingPath(session(role)), role);
  }
});

test("the active role is only read: the session object is not changed", () => {
  const nurse = session("NURSE");
  const before = JSON.stringify(nurse);
  staffPlaceholderTarget(nurse);
  assert.equal(JSON.stringify(nurse), before);
});

test("a pending second factor still goes to the MFA step", () => {
  assert.equal(staffPlaceholderTarget(session("NURSE", { mfa_state: "CHALLENGE" })), "/staff/mfa");
});

test("a role code without a landing gets no redirect (accessible fallback page instead of a loop)", () => {
  assert.equal(staffPlaceholderTarget(session("UNKNOWN_ROLE")), null);
  assert.equal(staffPlaceholderTarget(null), null);
});
