import assert from "node:assert/strict";
import test from "node:test";

import { availableMasterDataSections } from "../frontend/v2/js/master-data.mjs";
import { createSessionStore } from "../frontend/v2/js/session-store.mjs";


function context(capabilities) {
  return {
    principal: { public_id: "u1", email: "user@example.test" },
    active_role: { user_role_public_id: "ur1", role_code: "HEALTH_MANAGER" },
    account_context: "STAFF",
    csrf_token: "memory-only",
    capabilities,
  };
}


test("master-data navigation follows only active-role capabilities", () => {
  const store = createSessionStore();
  store.setSession(context(["catalog.read", "organization.manage", "staff.manage"]));
  assert.deepEqual(availableMasterDataSections(store), [
    "catalog",
    "organization-admin",
    "staff-admin",
  ]);
  store.setSession(context(["patient.read.demographics", "catalog.read"]));
  assert.deepEqual(availableMasterDataSections(store), ["catalog", "patients"]);
});


test("missing or unknown capabilities never create a visible section", () => {
  const store = createSessionStore();
  assert.deepEqual(availableMasterDataSections(store), []);
  store.setSession(context(["unknown.permission"]));
  assert.deepEqual(availableMasterDataSections(store), []);
});
