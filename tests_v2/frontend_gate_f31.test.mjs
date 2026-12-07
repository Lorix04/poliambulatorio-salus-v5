import assert from "node:assert/strict";
import test from "node:test";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { createIdentityController } from "../frontend/v2/js/identity-controller.mjs";
import { createSessionStore } from "../frontend/v2/js/session-store.mjs";
import { createSchedulingController } from "../frontend/v2/js/scheduling-appointments.mjs";
import { createRouter, matchRoute } from "../frontend/v2/js/router.mjs";
import { collectAllPages, normalizePage } from "../frontend/v2/js/pagination-state.mjs";
import { appointmentActions } from "../frontend/v2/js/workflow-pages.mjs";

const response = (data) => ({ ok: true, status: 200, json: async () => ({ data }), headers: new Headers() });
const slot = { slot_id: "a".repeat(64), starts_at: "2026-10-01T10:00:00Z", healthcare_service_public_id: "s", location_public_id: "l", practitioner_public_id: "d" };

test("logout reaches server with CSRF after cancelling the old route", async () => {
  const store = createSessionStore(); store.setSession({ csrf_token: "memory-only" });
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => store.csrfToken(), fetchImpl: async (path, options) => { calls.push({ path, options }); return response(null); } });
  const route = new AbortController(); api.forRoute(route.signal); route.abort();
  await createIdentityController({ api, store }).logout();
  assert.equal(calls[0].path, "/api/v2/auth/logout");
  assert.equal(calls[0].options.signal.aborted, false);
  assert.equal(calls[0].options.headers["X-CSRF-Token"], "memory-only");
  assert.equal(store.snapshot().session, null);
});

test("a response that finishes after route cancellation cannot restore session", async () => {
  let resolve;
  const store = createSessionStore(), route = new AbortController();
  const api = createApiClient({ getCsrfToken: () => null, fetchImpl: () => new Promise((r) => { resolve = r; }) }).forRoute(route.signal);
  const pending = createIdentityController({ api, store }).login("synthetic", "synthetic", "PATIENT");
  route.abort(); resolve(response({ csrf_token: "must-not-return" }));
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(store.snapshot().session, null);
});

test("late unauthorized response cannot invalidate a later account", async () => {
  let resolve, invalidations = 0;
  const route = new AbortController();
  const api = createApiClient({ onUnauthorized: () => invalidations++, fetchImpl: () => new Promise((r) => { resolve = r; }) }).forRoute(route.signal);
  const pending = api.listReports(); route.abort();
  resolve({ ...response(null), ok: false, status: 401 });
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(invalidations, 0);
});

test("cancelled download never returns a sensitive blob", async () => {
  let finish;
  const route = new AbortController();
  const api = createApiClient({ fetchImpl: async () => ({ ok: true, status: 200, blob: () => new Promise((r) => { finish = r; }) }) }).forRoute(route.signal);
  const pending = api.downloadDocument("synthetic"); await Promise.resolve();
  route.abort(); finish(new Blob(["synthetic"]));
  await assert.rejects(pending, { name: "AbortError" });
});

test("same payload retry keeps key, different patient and new booking use new keys", async () => {
  const keys = []; let fail = true;
  const controller = createSchedulingController({ api: { createAppointment: async (_body, key) => {
    keys.push(key); if (fail) throw new Error("retry");
    return { payload: { data: { public_id: "a" } }, headers: new Headers() };
  } } });
  controller.selectSlot(slot); await assert.rejects(controller.book("p1"));
  controller.selectSlot(slot); await assert.rejects(controller.book("p1"));
  await assert.rejects(controller.book("p2"));
  assert.equal(keys[0], keys[1]); assert.notEqual(keys[1], keys[2]);
  fail = false; await controller.book("p2"); assert.equal(keys[2], keys[3]);
  await assert.rejects(controller.book("p2"));
  controller.selectSlot(slot); await controller.book("p2"); assert.notEqual(keys[3], keys[4]);
});

test("concurrent booking submission emits only one command", async () => {
  let finish, calls = 0;
  const controller = createSchedulingController({ api: { createAppointment: () => { calls++; return new Promise((resolve) => { finish = resolve; }); } } });
  controller.selectSlot(slot); const pending = controller.book("p");
  await assert.rejects(controller.book("p")); assert.equal(calls, 1);
  finish({ payload: { data: { public_id: "a" } }, headers: new Headers() }); await pending;
});

test("invalidating filters discards an in-flight slot search", async () => {
  let finish;
  const controller = createSchedulingController({ api: { searchAvailability: () => new Promise((resolve) => { finish = resolve; }) } });
  const pending = controller.search({}); controller.invalidateSlot(); finish({ payload: { items: [slot] } });
  await assert.rejects(pending, { name: "AbortError" }); assert.equal(controller.selectedSlot(), null);
});

test("router rejects malformed parameters and cleans history/click listeners", async () => {
  assert.equal(matchRoute("/app/patient/reports/%FF"), null);
  assert.equal(matchRoute("/app/patient/reports/a%2Fb"), null);
  assert.equal(matchRoute("/invalid/reset"), null);
  const listeners = new Map(), routes = [];
  const target = { addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: (name) => listeners.delete(name) };
  const windowRef = { ...target, document: target, location: { pathname: "/patient/login", origin: "https://synthetic.test" }, history: {
    pushState: (_a, _b, path) => { windowRef.location.pathname = path; }, replaceState: (_a, _b, path) => { windowRef.location.pathname = path; },
  } };
  const router = createRouter({ windowRef, onRoute: (route, context) => routes.push({ route, ...context }) });
  await router.start(); await router.navigate("/staff/login");
  assert.equal(routes[0].signal.aborted, true); assert.equal(routes[1].route.pattern, "/staff/login");
  windowRef.location.pathname = "/patient/login"; await listeners.get("popstate")();
  assert.equal(routes[2].route.pattern, "/patient/login");
  router.destroy(); assert.equal(listeners.size, 0); assert.equal(routes[2].signal.aborted, true);
});

test("pagination reaches page two, returns, resets filters and never duplicates or skips", async () => {
  const pages = {
    1: { items: [{ public_id: "p1" }, { public_id: "p2" }], page: 1, page_size: 2, total: 4, links: { previous: null, next: "?page=2" } },
    2: { items: [{ public_id: "p3" }, { public_id: "p4" }], page: 2, page_size: 2, total: 4, links: { previous: "?page=1", next: null } },
  };
  assert.deepEqual(normalizePage(pages[1]), { items: pages[1].items, page: 1, pageSize: 2, total: 4, hasPrevious: false, hasNext: true });
  assert.equal(normalizePage(pages[2]).hasPrevious, true);
  const visited = [];
  const all = await collectAllPages(async (page) => { visited.push(page); return { payload: pages[page] }; });
  assert.deepEqual(visited, [1, 2]); assert.deepEqual(all.items.map((item) => item.public_id), ["p1", "p2", "p3", "p4"]);
  const filterCalls = [];
  const reception = (await import("../frontend/v2/js/reception.mjs")).createReceptionController({ api: { listPatients: async (query) => { filterCalls.push(query); return { payload: pages[query.page] }; } } });
  await reception.patientPage("Ada", 2, 2); await reception.patientPage("Grace", 1, 2);
  assert.deepEqual(filterCalls.map(({ q, page }) => [q, page]), [["Ada", 2], ["Grace", 1]]);
});

test("appointment action visibility follows role, state, capabilities and time window", () => {
  // C03 / ADR-043 D1: check-in only on the local visit day, so the clock is fixed (12:00 in Rome).
  const now = Date.parse("2026-08-31T10:00:00Z");
  const future = { status: "BOOKED", starts_at: new Date(now + 172_800_000).toISOString() };
  const laterToday = { status: "BOOKED", starts_at: new Date(now + 3_600_000).toISOString() };
  const late = { status: "BOOKED", starts_at: new Date(now - 1_000_000).toISOString() };
  assert.deepEqual(appointmentActions(future, { actor: "RECEPTION", now }), ["reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(laterToday, { actor: "RECEPTION", now }), ["check-in", "reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(late, { actor: "RECEPTION", now }), ["check-in", "reschedule", "cancel", "no-show"]);
  assert.deepEqual(appointmentActions(future, { actor: "PATIENT", now }), ["reschedule", "cancel"]);
  assert.deepEqual(appointmentActions({ ...future, status: "CANCELLED" }, { actor: "RECEPTION", now }), []);
  assert.deepEqual(appointmentActions(future, { actor: "RECEPTION", canManage: false, canCheckIn: false, now }), []);
});

test("appointment commands invoke the current resource and refresh controller state", async () => {
  const calls = []; let version = 1;
  const result = (status = "BOOKED") => ({ payload: { data: { public_id: "a1", status } }, headers: { get: () => `"appointment:a1:${++version}"` } });
  const api = {
    getAppointment: async () => ({ payload: { data: { public_id: "a1", status: "BOOKED" } }, headers: { get: () => '"appointment:a1:1"' } }),
    cancelAppointment: async (...args) => { calls.push(["cancel", ...args]); return result("CANCELLED"); },
    markNoShow: async (...args) => { calls.push(["no-show", ...args]); return result("NO_SHOW"); },
    checkInAppointment: async (...args) => { calls.push(["check-in", ...args]); return { payload: { data: { public_id: "e1" } }, headers: new Headers() }; },
  };
  const scheduling = createSchedulingController({ api });
  await scheduling.load("a1"); await scheduling.cancel("Reception request");
  assert.equal(scheduling.selectedAppointment().status, "CANCELLED"); assert.equal(calls[0][0], "cancel");
  await scheduling.load("a1"); await scheduling.noShow("Reception request");
  assert.equal(scheduling.selectedAppointment().status, "NO_SHOW"); assert.equal(calls[1][0], "no-show");
  await scheduling.load("a1"); await scheduling.checkIn();
  assert.equal(scheduling.selectedAppointment(), null); assert.equal(calls[2][0], "check-in");
});

test("stale appointment mutation is surfaced and retains loaded state for reload", async () => {
  const stale = Object.assign(new Error("stale"), { status: 412 });
  const scheduling = createSchedulingController({ api: {
    getAppointment: async () => ({ payload: { data: { public_id: "a1", status: "BOOKED" } }, headers: { get: () => '"appointment:a1:1"' } }),
    cancelAppointment: async () => { throw stale; },
  } });
  await scheduling.load("a1"); await assert.rejects(scheduling.cancel("reason"), { status: 412 });
  assert.equal(scheduling.selectedAppointment().status, "BOOKED");
});
