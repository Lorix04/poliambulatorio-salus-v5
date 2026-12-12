// C03.1 Reception: functional rules added in C03.1 (F26 badge refresh). Pure helpers, fake timers and document.
import assert from "node:assert/strict";
import test from "node:test";
import { scheduleBadgeRefresh } from "../frontend/v2/js/shells.mjs";

function fakeEnvironment(visibility = "visible") {
  const listeners = [];
  const timers = new Map();
  let next = 1;
  return {
    doc: {
      visibilityState: visibility,
      addEventListener(type, handler, options) { listeners.push({ type, handler, signal: options?.signal }); },
    },
    setTimer(handler, ms) { const id = next++; timers.set(id, { handler, ms }); return id; },
    clearTimer(id) { timers.delete(id); },
    timers,
    fire(type) { for (const entry of listeners) if (entry.type === type && !entry.signal?.aborted) entry.handler(); },
    tick() { for (const { handler } of [...timers.values()]) handler(); },
  };
}

test("F26: the unread badge refreshes on a bounded interval only while the page is visible", () => {
  const env = fakeEnvironment("visible");
  const controller = new AbortController();
  let calls = 0;
  const options = [];
  scheduleBadgeRefresh((option) => { calls += 1; options.push(option); }, { signal: controller.signal, doc: env.doc, setTimer: env.setTimer, clearTimer: env.clearTimer });
  assert.equal(env.timers.size, 1);
  assert.equal([...env.timers.values()][0].ms, 60000);
  env.tick();
  assert.equal(calls, 1);
  env.doc.visibilityState = "hidden";
  env.tick();
  assert.equal(calls, 1, "no request while the tab is hidden");
  env.doc.visibilityState = "visible";
  env.fire("visibilitychange");
  assert.equal(calls, 2, "returning to the tab refreshes at once");
  // SEC-C031-01: every scheduled refresh is a background read (no idle-session extension).
  assert.deepEqual(options, [{ background: true }, { background: true }]);
});

test("F26: navigation (route signal abort) stops the badge refresh", () => {
  const env = fakeEnvironment("visible");
  const controller = new AbortController();
  let calls = 0;
  scheduleBadgeRefresh(() => { calls += 1; }, { signal: controller.signal, doc: env.doc, setTimer: env.setTimer, clearTimer: env.clearTimer });
  controller.abort();
  assert.equal(env.timers.size, 0);
  env.fire("visibilitychange");
  assert.equal(calls, 0);
});

test("F26: without a route signal nothing is scheduled (no unbounded timer)", () => {
  const env = fakeEnvironment("visible");
  assert.equal(scheduleBadgeRefresh(() => {}, { doc: env.doc, setTimer: env.setTimer, clearTimer: env.clearTimer }), null);
  assert.equal(env.timers.size, 0);
});

// ------------------------------------------------------------------ F10 check-in rectification, F15, timeline (C03.1)
import { appointmentActions } from "../frontend/v2/js/workflow-pages.mjs";
import {
  AFTER_START_RESCHEDULE_REASONS, RECTIFICATION_REASONS, administrativeTimeline, commandFailure, lastCheckInAt,
  rectificationFailure,
} from "../frontend/v2/js/reception-logic.mjs";

const VISIT = "2026-08-31T06:00:00Z"; // 08:00 Europe/Rome
const SAME_DAY = Date.parse("2026-08-31T07:30:00Z");
const NEXT_DAY = Date.parse("2026-09-01T07:30:00Z");
const checkedIn = { status: "CHECKED_IN", starts_at: VISIT, clinical_access_invalidated: false };

test("F10: Reception with check-in rights is offered the rectification of a same-day, not invalidated check-in", () => {
  assert.deepEqual(appointmentActions(checkedIn, { actor: "RECEPTION", now: SAME_DAY }), ["rectify-check-in"]);
});

test("F10: no rectification on another day, without check-in rights, for other roles or after an invalidation", () => {
  assert.deepEqual(appointmentActions(checkedIn, { actor: "RECEPTION", now: NEXT_DAY }), []);
  assert.deepEqual(appointmentActions(checkedIn, { actor: "RECEPTION", now: SAME_DAY, canCheckIn: false }), []);
  for (const actor of ["PATIENT", "DOCTOR", "NURSE"]) assert.deepEqual(appointmentActions(checkedIn, { actor, now: SAME_DAY }), []);
  const invalidated = { ...checkedIn, clinical_access_invalidated: true };
  assert.deepEqual(appointmentActions(invalidated, { actor: "RECEPTION", now: SAME_DAY }), ["close-administratively"]);
});

test("F10/F15: the reason lists are the closed server lists, each with an Italian label", () => {
  assert.deepEqual(RECTIFICATION_REASONS.map(({ code }) => code), [
    "WRONG_APPOINTMENT_SELECTED", "WRONG_PATIENT_IDENTIFIED", "PATIENT_NOT_PRESENT", "DUPLICATE_ARRIVAL_REGISTRATION"]);
  assert.deepEqual(AFTER_START_RESCHEDULE_REASONS.map(({ code }) => code), [
    "LATE_ARRIVAL", "PATIENT_REQUEST_AFTER_START", "ORGANIZATIONAL_DELAY"]);
  for (const { label } of [...RECTIFICATION_REASONS, ...AFTER_START_RESCHEDULE_REASONS]) assert.match(label, /^[A-ZÀ-Ü][^_]+$/);
});

test("F10: a refused rectification explains the Doctor path; stale data and scope keep the shared messages", () => {
  assert.match(rectificationFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }), /medico responsabile/);
  assert.equal(rectificationFailure({ status: 412 }), commandFailure({ status: 412 }));
  assert.equal(rectificationFailure({ status: 404 }), commandFailure({ status: 404 }));
});

test("F15: a reschedule refused for a missing after-start reason is explained, not reported as an invalid text", () => {
  const message = commandFailure({ status: 422, code: "RESCHEDULE_REASON_REQUIRED" });
  assert.match(message, /orario di inizio/);
  assert.doesNotMatch(message, /64 caratteri/);
});

const history = [
  { sequence: 1, event_code: "BOOKED", occurred_at: "2026-08-20T10:00:00+00:00", reason_code: null, before_starts_at: null, after_starts_at: VISIT, after_start: false },
  { sequence: 2, event_code: "CHECKED_IN", occurred_at: "2026-08-31T05:30:00+00:00", reason_code: null, before_starts_at: VISIT, after_starts_at: VISIT, after_start: false },
  { sequence: 3, event_code: "CHECK_IN_RECTIFIED", occurred_at: "2026-08-31T05:40:00+00:00", reason_code: "WRONG_PATIENT_IDENTIFIED", before_starts_at: VISIT, after_starts_at: VISIT, after_start: false },
  { sequence: 4, event_code: "RESCHEDULED", occurred_at: "2026-08-31T06:20:00+00:00", reason_code: "LATE_ARRIVAL", before_starts_at: VISIT, after_starts_at: "2026-08-31T09:00:00+00:00", after_start: true },
];

test("F10/F15: the administrative timeline follows the server history in order, with labelled reasons", () => {
  const items = administrativeTimeline({ status: "BOOKED", administrative_history: history });
  assert.deepEqual(items.map((item) => item.title), ["Prenotazione registrata", "Check-in registrato", "Check-in rettificato", "Appuntamento spostato"]);
  assert.match(items[2].detail, /Paziente identificato in modo errato/);
  assert.match(items[3].detail, /dopo l’orario di inizio/);
  assert.match(items[3].detail, /Arrivo in ritardo/);
  assert.match(items[3].detail, /08:00.*11:00/);
  assert.deepEqual(items.map((item) => item.current), [false, false, false, true]);
});

test("MB-03: an invalidated started visit shows the invalidation after the check-in and before the closure", () => {
  const row = { status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: "2026-08-31T09:00:00Z",
    administrative_history: [history[0], history[1],
      { sequence: 3, event_code: "ADMINISTRATIVELY_CLOSED", occurred_at: "2026-08-31T09:00:00+00:00", reason_code: "Pratica chiusa", before_starts_at: VISIT, after_starts_at: VISIT, after_start: false }] };
  assert.deepEqual(administrativeTimeline(row).map((item) => item.title), [
    "Prenotazione registrata", "Check-in registrato", "Accesso clinico invalidato", "Chiusura amministrativa"]);
});

test("F12: a cancellation whose reason the server withholds shows no reason; free-text reasons are shown as written", () => {
  const items = administrativeTimeline({ status: "CANCELLED", administrative_history: [history[0],
    { sequence: 2, event_code: "CANCELLED", occurred_at: "2026-08-21T10:00:00+00:00", reason_code: null, before_starts_at: VISIT, after_starts_at: VISIT, after_start: false },
    { sequence: 3, event_code: "NO_SHOW", occurred_at: "2026-08-21T10:00:00+00:00", reason_code: "Non si è presentato", before_starts_at: VISIT, after_starts_at: VISIT, after_start: false }] });
  assert.doesNotMatch(items[1].detail, /Motivo/);
  assert.match(items[2].detail, /Motivo: Non si è presentato/);
});

test("F10: the check-in time of the dialog is the latest CHECKED_IN event; none without history", () => {
  const twice = [...history, { sequence: 5, event_code: "CHECKED_IN", occurred_at: "2026-08-31T08:55:00+00:00", reason_code: null, before_starts_at: null, after_starts_at: null, after_start: false }];
  assert.equal(lastCheckInAt({ administrative_history: twice }), "2026-08-31T08:55:00+00:00");
  assert.equal(lastCheckInAt({}), null);
  assert.equal(administrativeTimeline({}), null);
});

import { createSchedulingController } from "../frontend/v2/js/scheduling-appointments.mjs";

test("F10: the controller rectifies the loaded appointment with its ETag and the bound patient, then keeps the new ETag", async () => {
  const calls = [];
  const headers = (etag) => ({ get: (name) => (name === "ETag" ? etag : null) });
  const api = {
    getAppointment: async () => ({ payload: { data: { public_id: "a1", status: "CHECKED_IN" } }, headers: headers('"v2"') }),
    rectifyCheckIn: async (...args) => { calls.push(args); return { payload: { data: { public_id: "a1", status: "BOOKED" } }, headers: headers('"v3"') }; },
  };
  const scheduling = createSchedulingController({ api });
  await assert.rejects(scheduling.rectifyCheckIn("PATIENT_NOT_PRESENT", "p1"), /Carica prima/);
  await scheduling.load("a1");
  const row = await scheduling.rectifyCheckIn("PATIENT_NOT_PRESENT", "p1");
  assert.deepEqual(calls, [["a1", { reason_code: "PATIENT_NOT_PRESENT", patient_public_id: "p1" }, '"v2"']]);
  assert.equal(row.status, "BOOKED");
  assert.equal(scheduling.selectedAppointment().etag, '"v3"');
});

import { createApiClient } from "../frontend/v2/js/api-client.mjs";

test("SEC-C031-01: only a background notifications read carries the no-idle-extension header", async () => {
  const seen = [];
  const fetchImpl = async (path, init) => { seen.push([path, init.headers["X-Salus-Background"]]); return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200, headers: { "Content-Type": "application/json" } }); };
  const api = createApiClient({ fetchImpl, getCsrfToken: () => "csrf" });
  await api.listNotifications({ state: "UNREAD", page_size: 1 }, { background: true });
  await api.listNotifications({ state: "UNREAD", page_size: 1 });
  assert.deepEqual(seen.map(([, header]) => header), ["1", undefined]);
});

import { encounterCommandFailure } from "../frontend/v2/js/doctor-pages.mjs";

test("R9 / ADR-044 D5: a Doctor screen left open after a rectification explains the lost access and drops the context", () => {
  const gone = encounterCommandFailure({ status: 404, code: "RESOURCE_NOT_FOUND" });
  assert.equal(gone.kind, "gone");
  assert.match(gone.detail, /rettificato dalla segreteria/);
  assert.equal(encounterCommandFailure({ status: 412 }).kind, "stale");
  // TA-C051-03 (EXT-C05-01, contract change): a 500 may follow the committed transition, so it is uncertain (reload to
  // verify); "non riuscito" is kept for a certain refusal (4xx without a more specific meaning).
  assert.equal(encounterCommandFailure({ status: 500 }).kind, "uncertain");
  assert.deepEqual(encounterCommandFailure({ status: 429 }), { kind: "failed", message: "Avvio non riuscito.", detail: null });
  assert.equal(encounterCommandFailure({ status: 429 }, { completing: true }).message, "Completamento non riuscito.");
});

import { consentView } from "../frontend/v2/js/reception-logic.mjs";

test("F34: the consent card shows the current state per purpose and a labelled history, never the operator", () => {
  const record = (over) => ({ public_id: "c", notice_version: "2026.1", status: "GRANTED", decision: "GRANTED", purpose_code: "REMINDERS", collection_channel: "IN_PERSON", reason_code: null, recorded_at: "2026-12-06T09:00:00+00:00", ...over });
  const view = consentView({
    current: [record({ decision: "WITHDRAWN", status: "CORRECTED", collection_channel: "PHONE" })],
    history: [record({ decision: "WITHDRAWN", status: "CORRECTED", collection_channel: "PHONE", superseded: false }), record({ superseded: true })],
    history_total: 120,
  });
  assert.deepEqual(view.current.map((item) => [item.purpose, item.decision, item.tone]), [["REMINDERS", "Non acconsente", "warning"]]);
  assert.match(view.current[0].meta, /Telefono · informativa 2026\.1 · rettifica/);
  assert.match(view.history[1].meta, /sostituito da una rettifica/);
  assert.equal(view.historyNote, "Sono mostrate le 2 registrazioni più recenti di 120.");
  assert.doesNotMatch(JSON.stringify(view), /actor|operator/);
  assert.deepEqual(consentView({ current: [], history: [], history_total: 0 }).current, []);
  assert.equal(consentView({ current: [], history: [], history_total: 0 }).historyNote, null);
});

import { addDays, closureQueueQuery } from "../frontend/v2/js/reception-logic.mjs";
import { createReceptionController } from "../frontend/v2/js/reception.mjs";

const spanDays = (from, to) => (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000;

test("S6: day arithmetic is calendar-based (month, leap year and DST days)", () => {
  assert.equal(addDays("2026-03-01", -1), "2026-02-28");
  assert.equal(addDays("2028-03-01", -1), "2028-02-29");
  assert.equal(addDays("2026-10-25", 1), "2026-10-26");
  assert.equal(addDays("2026-08-31", -366), "2025-08-30");
});

test("S6: today, backlog and count queries stay within the server bounds and never overlap", () => {
  assert.deepEqual(closureQueueQuery("today", "2026-08-31"), { closure_state: "TO_CLOSE", local_date: "2026-08-31" });
  const backlog = closureQueueQuery("backlog", "2026-08-31", "loc-1");
  assert.deepEqual(backlog, { closure_state: "TO_CLOSE", date_from: "2025-08-30", date_to: "2026-08-30", location_public_id: "loc-1" });
  const all = closureQueueQuery("all", "2026-08-31");
  assert.deepEqual([all.date_from, all.date_to], ["2025-08-30", "2026-08-31"]);
  for (const query of [backlog, all]) assert.ok(spanDays(query.date_from, query.date_to) <= 366);
  assert.throws(() => closureQueueQuery("other", "2026-08-31"));
});

test("S6: the controller reads one page of the queue and only the total for the counter", async () => {
  const calls = [];
  const api = { listReceptionAgenda: async (values) => { calls.push(values); return { payload: { items: [{ public_id: "a" }], total: 7, page: values.page, page_size: values.page_size, links: {} } }; } };
  const reception = createReceptionController({ api });
  const page = await reception.closureQueue("backlog", "2026-08-31", { page: 2, locationPublicId: "loc-1" });
  assert.deepEqual([page.total, page.page, page.items.length], [7, 2, 1]);
  assert.deepEqual(calls[0], { closure_state: "TO_CLOSE", date_from: "2025-08-30", date_to: "2026-08-30", location_public_id: "loc-1", page: 2, page_size: 25 });
  assert.equal(await reception.closureCount("2026-08-31"), 7);
  assert.equal(calls[1].page_size, 1);
});
import { browserContract } from "./browser_contract_test.mjs";

test("C03.1 U3 (browser component): on the phone the overview keeps the welcome queue close to the top", async () => {
  // Real Chrome on rc12, 375 px: stacked header buttons, 288 px of counters, queue heading at 696 px, 450 px rows, 11 px text.
  await browserContract("C031.U3");
});

test("C03.1 U4 (browser component): the agenda table keeps the patient readable from 1024 to 1440 px", async () => {
  // Real Chrome on rc12, 1024 px with the sidebar: Paziente 128 px and words broken mid-word; the room stays readable.
  await browserContract("C031.U4");
});

test("C03.1 U6 (browser component): in the visit data on the phone each value sits under its label", async () => {
  // Real Chrome on rc12, 390 px: the Sede value was 12 px below the two-line date value next to it.
  await browserContract("C031.U6");
});

test("C03.1 U9 (browser component): the selected booking slot has a filled button", async () => {
  // C03 review U9: "Selezionato" kept the outline style of the other slots.
  await browserContract("C031.U9");
});

// Independent review C031-R1/R2/R4: rendered pages (real modules, controlled API) instead of source-string checks.
test("C03.1 F10 (browser component): rectify dialog shows identity, consequences and a closed reason list with no default", async () => {
  await browserContract("C031.R1A");
});

test("C03.1 F10 (browser component): rectify dialog keeps the date of birth among the identity rows", async () => {
  await browserContract("C031.R1A2");
});

test("C03.1 F15 (browser component): the administrative timeline lists every server event", async () => {
  await browserContract("C031.R1A3");
});

test("C03.1 S6 (browser component): closures page has today and backlog sections, dates on the backlog, server site filter", async () => {
  await browserContract("C031.R1B");
});

test("C03.1 F34 (browser component): the patient page shows the read-only consent card", async () => {
  await browserContract("C031.R1C");
});

test("C03.1 SEC-C031-01 (browser component): the timed badge refresh is a background read", async () => {
  await browserContract("C031.R2");
});

test("C03.1 S6 (browser component): a failed closure counter still links the queue and says the count is unavailable", async () => {
  await browserContract("C031.R4F");
});

test("C03.1 F26 (browser component): the Reception notification row keeps dot, icon, copy and actions in place from 320 to 1440 px", async () => {
  await browserContract("C031.N1");
});
