import test from "node:test";
import assert from "node:assert/strict";

import { createPatientPortalController } from "../frontend/v2/js/patient-portal.mjs";
import { createSchedulingController } from "../frontend/v2/js/scheduling-appointments.mjs";

function headers(etag) { return { get: (name) => name === "ETag" ? etag : null }; }

test("patient profile uses server-derived me endpoint and rotates ETag", async () => {
  const calls = [];
  const api = {
    getOwnPatient: async () => ({ payload: { data: { public_id: "p1", first_name: "Luigia" } }, headers: headers('"patient:p1:1"') }),
    updateOwnPatient: async (body, etag) => { calls.push({ body, etag }); return { payload: { data: { public_id: "p1", ...body } }, headers: headers('"patient:p1:2"') }; },
  };
  const portal = createPatientPortalController({ api });
  await portal.loadProfile();
  await portal.updateProfile({ phone: "+3901" });
  assert.deepEqual(calls[0], { body: { phone: "+3901" }, etag: '"patient:p1:1"' });
  assert.equal(portal.profile().etag, '"patient:p1:2"');
});

test("patient own booking omits every patient selector", async () => {
  let body;
  const api = {
    createAppointment: async (payload) => { body = payload; return { payload: { data: { public_id: "a1" } }, headers: headers('"appointment:a1:1"') }; },
  };
  const controller = createSchedulingController({ api });
  controller.selectSlot({
    healthcare_service_public_id: "s1", location_public_id: "l1",
    practitioner_public_id: "d1", starts_at: "2026-08-31T08:00:00Z", slot_id: "x".repeat(64),
  });
  await controller.book();
  assert.equal(Object.hasOwn(body, "patient_public_id"), false);
});

test("reception portal actions require the selected patient supplied by Reception UI", async () => {
  const calls = [];
  const portal = createPatientPortalController({ api: {
    invitePatientPortal: async (...args) => calls.push(["invite", ...args]),
    revokePatientPortal: async (...args) => calls.push(["revoke", ...args]),
  } });
  await portal.invite("p1", "REQUESTED");
  await portal.revoke("p1", "REQUESTED");
  assert.deepEqual(calls, [["invite", "p1", "REQUESTED"], ["revoke", "p1", "REQUESTED"]]);
});
