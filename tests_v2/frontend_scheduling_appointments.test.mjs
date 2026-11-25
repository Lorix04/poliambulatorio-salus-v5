import assert from "node:assert/strict";
import test from "node:test";

import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import {
  availableSchedulingViews,
  describeSlotAlternatives,
  createSchedulingController,
} from "../frontend/v2/js/scheduling-appointments.mjs";
import { createSessionStore } from "../frontend/v2/js/session-store.mjs";

test("slot alternatives keep each resource and exclude different practitioners and sites", () => {
  const first = { slot_id: "A", starts_at: "2026-12-02T07:15:00Z", ends_at: "2026-12-02T07:45:00Z",
    healthcare_service_public_id: "svc", practitioner_public_id: "P1", location_public_id: "L1", room_public_id: "R1" };
  const slots = [first, { ...first, slot_id: "B", room_public_id: "R2" },
    { ...first, slot_id: "C", practitioner_public_id: "P2" },
    { ...first, slot_id: "D", location_public_id: "L2" }];
  assert.deepEqual([...describeSlotAlternatives(slots)], [
    ["A", "Opzione 1 di 2 · stesso orario"], ["B", "Opzione 2 di 2 · stesso orario"],
  ]);
  assert.deepEqual(slots.map((slot) => slot.slot_id), ["A", "B", "C", "D"]);
});

function session(capabilities) {
  return {
    principal: { public_id: "u1", email: "user@example.test" },
    active_role: { user_role_public_id: "ur1", role_code: "RECEPTION" },
    account_context: "STAFF",
    csrf_token: "csrf",
    capabilities,
  };
}


test("scheduling views follow active-role capabilities only", () => {
  const store = createSessionStore();
  store.setSession(session(["appointment.search"]));
  assert.deepEqual(availableSchedulingViews(store), ["availability"]);
  store.setSession(session(["appointment.search", "appointment.create"]));
  assert.deepEqual(availableSchedulingViews(store), ["availability", "book", "appointments"]);
  store.setSession(session(["appointment.manage"]));
  assert.deepEqual(availableSchedulingViews(store), ["appointments"]);
});


test("controller carries the computed slot into an idempotent booking", async () => {
  const calls = [];
  const slot = {
    slot_id: "a".repeat(64), starts_at: "2026-08-31T06:15:00Z",
    practitioner_public_id: "practitioner", room_public_id: "room",
    healthcare_service_public_id: "service", location_public_id: "location",
  };
  const api = {
    searchAvailability: async () => ({ payload: { items: [slot] } }),
    createAppointment: async (payload, key) => {
      calls.push({ payload, key });
      return {
        payload: { data: { public_id: "appointment", status: "BOOKED" } },
        headers: { get: () => '"appointment:appointment:1"' },
      };
    },
  };
  const controller = createSchedulingController({ api });
  assert.deepEqual(await controller.search({}), [slot]);
  const booked = await controller.book("patient");
  assert.equal(booked.etag, '"appointment:appointment:1"');
  assert.equal(calls[0].payload.slot_id, slot.slot_id);
  assert.equal(calls[0].payload.patient_public_id, "patient");
  assert.match(calls[0].key, /^[0-9a-f-]{36}$/i);
});


test("controller reschedules a loaded appointment with the selected slot and ETag", async () => {
  const calls = [];
  const slot = {
    slot_id: "b".repeat(64), starts_at: "2026-08-31T07:15:00Z",
    practitioner_public_id: "practitioner", room_public_id: "room",
    healthcare_service_public_id: "service", location_public_id: "location",
  };
  const headers = { get: () => '"appointment:a1:1"' };
  const api = {
    searchAvailability: async () => ({ payload: { items: [slot] } }),
    getAppointment: async () => ({ payload: { data: { public_id: "a1", status: "BOOKED" } }, headers }),
    rescheduleAppointment: async (...args) => {
      calls.push(args);
      return { payload: { data: { public_id: "a1", status: "BOOKED" } }, headers: { get: () => '"appointment:a1:2"' } };
    },
  };
  const controller = createSchedulingController({ api });
  await controller.search({});
  await controller.load("a1");
  const result = await controller.reschedule("PATIENT_REQUEST");
  assert.equal(calls[0][1].slot_id, slot.slot_id);
  assert.equal(calls[0][2], '"appointment:a1:1"');
  assert.equal(result.etag, '"appointment:a1:2"');
});


test("API client sends Idempotency-Key and resource-bound If-Match", async () => {
  const calls = [];
  const fetchImpl = async (path, options) => {
    calls.push({ path, options });
    return {
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => ({ data: { public_id: "a1" } }),
    };
  };
  const api = createApiClient({ fetchImpl, getCsrfToken: () => "csrf" });
  await api.createAppointment({ starts_at: "instant" }, "idempotency-1");
  await api.cancelAppointment("a1", "PATIENT_REQUEST", '"appointment:a1:1"');
  await api.rescheduleAppointment("a1", { starts_at: "instant" }, '"appointment:a1:2"');
  assert.equal(calls[0].options.headers["Idempotency-Key"], "idempotency-1");
  assert.equal(calls[0].options.headers["X-CSRF-Token"], "csrf");
  assert.equal(calls[1].options.headers["If-Match"], '"appointment:a1:1"');
  assert.equal(calls[2].options.headers["If-Match"], '"appointment:a1:2"');
});
