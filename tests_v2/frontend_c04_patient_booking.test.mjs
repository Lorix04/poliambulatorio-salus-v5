// C04 D4: Patient booking — one row per bookable time (the server assigns the room, C04-F19), a clear outcome for a
// taken slot, an unknown outcome and a request in progress (C04-F18), and the same Idempotency-Key on retry.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { patientBookingOutcome, uniquePatientSlots } from "../frontend/v2/js/patient-logic.mjs";
import { createSchedulingController, patientAppointmentError } from "../frontend/v2/js/scheduling-appointments.mjs";

const slot = (time, room, practitioner = "p1") => ({ slot_id: `${time}-${room}-${practitioner}`.padEnd(64, "x"), starts_at: `2026-12-10T${time}:00Z`,
  ends_at: `2026-12-10T${time}:30Z`, practitioner_public_id: practitioner, location_public_id: "l1", healthcare_service_public_id: "s1", room_public_id: room });

test("same time, practitioner, site and service differing only by room is one row", () => {
  const rows = uniquePatientSlots([slot("08:00", "r1"), slot("08:00", "r2"), slot("08:00", "r1", "p2"), slot("08:30", "r1")]);
  assert.deepEqual(rows.map((row) => [row.starts_at.slice(11, 16), row.practitioner_public_id]), [["08:00", "p1"], ["08:00", "p2"], ["08:30", "p1"]]);
  assert.equal(rows[0].slot_id, slot("08:00", "r1").slot_id);   // first in server order, room chosen again by the server
});

test("booking outcomes are told apart", () => {
  assert.equal(patientBookingOutcome({ status: 409, code: "SLOT_ALREADY_BOOKED" }).kind, "slot-taken");
  assert.equal(patientBookingOutcome({ status: 409, code: "IDEMPOTENCY_REQUEST_IN_PROGRESS" }).kind, "in-progress");
  assert.equal(patientBookingOutcome({ name: "AbortError" }).kind, "unknown");
  assert.equal(patientBookingOutcome({ name: "TimeoutError" }).kind, "unknown");   // api-client AbortSignal.timeout(15000)
  assert.equal(patientBookingOutcome(new TypeError("Failed to fetch")).kind, "unknown");
  assert.equal(patientBookingOutcome({ status: 503 }).kind, "unknown");
  assert.equal(patientBookingOutcome({ status: 422, code: "VALIDATION_ERROR" }).kind, "failed");
  assert.match(patientBookingOutcome({ name: "AbortError" }).text, /non verrà duplicata/);
  assert.match(patientBookingOutcome({ status: 409, code: "SLOT_ALREADY_BOOKED" }).text, /disponibilità aggiornate/);
});

test("a server-assigned-room controller omits slot_id and a retry reuses the Idempotency-Key", async () => {
  const calls = [];
  let fail = true;
  const api = { createAppointment: async (body, key) => {
    calls.push({ body, key });
    if (fail) { fail = false; throw Object.assign(new Error("lost"), { name: "AbortError" }); }
    return { payload: { data: { public_id: "a1", starts_at: body.starts_at } }, headers: new Headers({ ETag: "\"e\"" }) };
  } };
  const scheduling = createSchedulingController({ api, assignRoom: true });
  scheduling.selectSlot(slot("08:00", "r1"));
  await assert.rejects(scheduling.book());
  const booked = await scheduling.book();
  assert.equal(booked.public_id, "a1");
  assert.equal(calls.length, 2);
  assert.equal(calls[0].key, calls[1].key);
  assert.equal("slot_id" in calls[0].body, false);
  assert.equal(calls[0].body.practitioner_public_id, "p1");
});

test("a server-assigned-room controller reschedules without slot_id; a taken slot is explained", async () => {
  const calls = [];
  const api = { rescheduleAppointment: async (id, body, etag) => {
    calls.push({ id, body, etag });
    return { payload: { data: { public_id: id } }, headers: new Headers({ ETag: "\"f\"" }) };
  }, getAppointment: async () => ({ payload: { data: { public_id: "a1" } }, headers: new Headers({ ETag: "\"e\"" }) }) };
  const scheduling = createSchedulingController({ api, assignRoom: true });
  await scheduling.load("a1");
  scheduling.selectSlot(slot("09:00", "r2"));
  await scheduling.reschedule("PATIENT_REQUEST");
  assert.equal("slot_id" in calls[0].body, false);
  assert.equal(calls[0].body.practitioner_public_id, "p1");
  assert.match(patientAppointmentError({ code: "SLOT_ALREADY_BOOKED" }), /disponibilità aggiornate/);
});

test("only the Patient role gets server room assignment; pages collapse rows and refresh a taken slot", () => {
  const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");
  assert.match(app, /createSchedulingController\(\{ api: routeApi, assignRoom: session\?\.active_role\?\.role_code === "PATIENT" \}\)/);
  const source = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
  assert.match(source, /patientBookingOutcome\(/);
  assert.match(source, /uniquePatientSlots\(/);
  assert.equal(source.includes("Opzione"), false);
  // C04-F12: the booking h1 is rendered after the catalog loads; app.mjs followLateHeading titles the tab (no local setter)
  assert.equal(source.includes('document.title = "Prenota una visita · Salus"'), false);
  const panel = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.match(panel, /actor === "PATIENT" \? uniquePatientSlots\(items\) : items/);
  assert.match(panel, /if \(error\?\.code === "SLOT_ALREADY_BOOKED"\) form\.requestSubmit\(\);[\s\S]{0,80}throw error;[\s\S]{0,400}reasonDialog/);
});
