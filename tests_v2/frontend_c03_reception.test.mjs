// C03 Reception: pure rules behind the Reception pages (ADR-043) and the page contracts that use them.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { appointmentActions } from "../frontend/v2/js/workflow-pages.mjs";
import {
  agendaTitle, bookingFailure, closureState, commandFailure, contactSaveFailure, daySummary, dayTotalDetail, greeting, homonymMatches, isVisitDay, maskFiscalCode,
  patientChoiceFacts, portalAccessView, portalFailure, receptionHeaderContext, receptionStatusCode, romeDay, startedAlready, visitDayHint, welcomeQueue, workplaceFacts,
} from "../frontend/v2/js/reception-logic.mjs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { createSchedulingController } from "../frontend/v2/js/scheduling-appointments.mjs";
import { browserContract } from "./browser_contract_test.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const receptionPages = read("../frontend/v2/js/reception-pages.mjs");
const workflow = read("../frontend/v2/js/workflow-pages.mjs");
const components = read("../frontend/v2/js/components.mjs");
function functionBody(source, name, next = null) {
  const start = source.indexOf(`function ${name}`);
  assert.notEqual(start, -1, `missing ${name}`);
  const end = next ? source.indexOf(`function ${next}`, start + 1) : source.length;
  return source.slice(start, end === -1 ? source.length : end);
}

// 31 Aug 2026, 07:30 in Rome (CEST, UTC+2).
const NOW = Date.parse("2026-08-31T05:30:00Z");

test("Rome civil day is used for the visit-day rule, across the UTC/Rome boundary", () => {
  assert.equal(romeDay("2026-08-30T21:59:00Z"), "2026-08-30");
  assert.equal(romeDay("2026-08-30T22:00:00Z"), "2026-08-31");
  assert.equal(romeDay(new Date("2026-08-31T21:59:00Z")), "2026-08-31");
  assert.equal(romeDay(Date.parse("2026-08-31T22:00:00Z")), "2026-09-01");
  assert.equal(isVisitDay("2026-08-31T21:30:00Z", NOW), true);
  assert.equal(isVisitDay("2026-08-31T22:30:00Z", NOW), false);
  assert.equal(isVisitDay("2026-08-30T21:59:00Z", NOW), false);
  assert.equal(startedAlready({ starts_at: "2026-08-31T05:29:00Z" }, NOW), true);
  assert.equal(startedAlready({ starts_at: "2026-08-31T05:31:00Z" }, NOW), false);
});

test("C03-F05: Reception check-in is offered only on the local visit day (server rule ADR-043 D1)", () => {
  const sameDay = { status: "BOOKED", starts_at: "2026-08-31T08:00:00Z" };
  const sameDayLate = { status: "BOOKED", starts_at: "2026-08-31T21:30:00Z" };
  const nextDay = { status: "BOOKED", starts_at: "2026-08-31T22:30:00Z" };
  const previousDay = { status: "BOOKED", starts_at: "2026-08-30T21:59:00Z" };
  assert.deepEqual(appointmentActions(sameDay, { actor: "RECEPTION", now: NOW }), ["check-in", "reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(sameDay, { actor: "RECEPTION", now: new Date(NOW) }), ["check-in", "reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(sameDayLate, { actor: "RECEPTION", now: NOW }), ["check-in", "reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(nextDay, { actor: "RECEPTION", now: NOW }), ["reschedule", "cancel"]);
  assert.deepEqual(appointmentActions(previousDay, { actor: "RECEPTION", now: NOW }), ["reschedule", "cancel", "no-show"]);
  assert.deepEqual(appointmentActions(nextDay, { actor: "PATIENT", now: NOW }), ["reschedule", "cancel"]);
});

test("C03-F11 MB-03: closure is offered to Reception only for an invalidated, not yet closed, checked-in visit", () => {
  const invalidated = { status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: null, starts_at: "2026-08-31T04:00:00Z" };
  assert.deepEqual(appointmentActions(invalidated, { actor: "RECEPTION", now: NOW }), ["close-administratively"]);
  assert.deepEqual(appointmentActions({ ...invalidated, administratively_closed_at: "2026-08-31T05:00:00Z" }, { actor: "RECEPTION", now: NOW }), []);
  // C03.1 F10 / ADR-044: a same-day check-in that is not invalidated is offered for rectification, never for closure.
  assert.deepEqual(appointmentActions({ ...invalidated, clinical_access_invalidated: false }, { actor: "RECEPTION", now: NOW }), ["rectify-check-in"]);
  assert.deepEqual(appointmentActions(invalidated, { actor: "RECEPTION", canManage: false, now: NOW }), []);
  assert.deepEqual(appointmentActions(invalidated, { actor: "PATIENT", now: NOW }), []);
  assert.equal(closureState(invalidated), "to-close");
  assert.equal(closureState({ ...invalidated, administratively_closed_at: "2026-08-31T05:00:00Z" }), "closed");
  assert.equal(closureState({ status: "CHECKED_IN" }), null);
  assert.equal(closureState({ status: "CANCELLED", clinical_access_invalidated: true }), null);
});

test("MB-03 badge is a Reception mapping; the shared appointment status code is unchanged", () => {
  assert.equal(receptionStatusCode({ status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: "x" }), "ADMINISTRATIVELY_CLOSED");
  assert.equal(receptionStatusCode({ status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: null }), "CLINICAL_ACCESS_INVALIDATED");
  assert.equal(receptionStatusCode({ status: "BOOKED" }), "BOOKED");
  assert.match(components, /ADMINISTRATIVELY_CLOSED: \["Chiusa amministrativamente"/);
  const projections = read("../frontend/v2/js/clinical-projections.mjs");
  assert.equal(projections.includes("ADMINISTRATIVELY_CLOSED"), false, "Patient and Doctor projections must not learn the closure state");
});

const DAY = [
  { public_id: "a", status: "FULFILLED", starts_at: "2026-08-31T06:00:00Z", late: false },
  { public_id: "b", status: "CHECKED_IN", starts_at: "2026-08-31T06:30:00Z", late: true },
  { public_id: "c", status: "CHECKED_IN", starts_at: "2026-08-31T05:00:00Z", clinical_access_invalidated: true, administratively_closed_at: null },
  { public_id: "d", status: "CHECKED_IN", starts_at: "2026-08-31T04:30:00Z", clinical_access_invalidated: true, administratively_closed_at: "2026-08-31T05:10:00Z" },
  { public_id: "e", status: "BOOKED", starts_at: "2026-08-31T09:00:00Z" },
  { public_id: "f", status: "BOOKED", starts_at: "2026-08-31T05:15:00Z" },
  { public_id: "g", status: "NO_SHOW", starts_at: "2026-08-31T04:00:00Z" },
  { public_id: "h", status: "CANCELLED", starts_at: "2026-08-31T07:00:00Z" },
];

test("C03-F02: day metrics cover every row of the day, not the first page", () => {
  const many = Array.from({ length: 40 }, (_, index) => ({ public_id: `x${index}`, status: "BOOKED", starts_at: "2026-08-31T09:00:00Z" }));
  assert.equal(daySummary(many, NOW).toWelcome, 40);
  assert.deepEqual(daySummary(DAY, NOW), {
    total: 7, toWelcome: 2, overdue: 1, arrived: 2, late: 1, noShow: 1, cancelled: 1, toClose: 1, closed: 1,
  });
});

test("C03-F03: the welcome queue lists only visits still to welcome, in time order, flagging those past their time", () => {
  assert.deepEqual(welcomeQueue(DAY, NOW).map((row) => [row.public_id, row.overdue]), [["f", true], ["e", false]]);
});

test("C03-F06: agenda title follows the selected day", () => {
  assert.equal(agendaTitle("2026-08-31", "2026-08-31"), "Agenda di oggi");
  assert.equal(agendaTitle("2026-09-01", "2026-08-31"), "Agenda del 1 settembre 2026");
});

test("C03-F01: greeting and workplace come from the session workplace, with honest fallbacks", () => {
  assert.equal(greeting(Date.parse("2026-08-31T05:30:00Z"), "Anna Bianchi"), "Buongiorno, Anna");
  assert.equal(greeting(Date.parse("2026-08-31T12:30:00Z"), "Anna Bianchi"), "Buon pomeriggio, Anna");
  assert.equal(greeting(Date.parse("2026-08-31T17:30:00Z"), null), "Buonasera");
  assert.deepEqual(workplaceFacts({ display_name: "Anna Bianchi", organization_name: "Centro Salus", location_name: "Sede Nord" }),
    { operator: "Anna Bianchi", organization: "Centro Salus", site: "Sede Nord" });
  assert.deepEqual(workplaceFacts({ display_name: null, organization_name: "Centro Salus", location_name: null }),
    { operator: null, organization: "Centro Salus", site: "Tutte le sedi dell’organizzazione" });
  assert.equal(workplaceFacts(undefined), null);
});

test("C03-F01: the Reception header shows operator, organization and site from the session workplace", () => {
  const session = { principal: { display_name: "reception_a@demo.example.com" }, organization: { name: "Org" },
    workplace: { display_name: "Anna Bianchi", organization_name: "Centro Salus Demo", location_name: null } };
  assert.deepEqual(receptionHeaderContext(session), { name: "Anna Bianchi", primary: "Centro Salus Demo", secondary: "Tutte le sedi dell’organizzazione" });
  assert.deepEqual(receptionHeaderContext({ organization: { name: "Org" } }), { name: null, primary: "Org", secondary: null });
  const shells = read("../frontend/v2/js/shells.mjs");
  assert.match(shells, /receptionHeaderContext\(session\)/);
  // C11-QA Q-13: extended from Reception to every staff role; Reception still takes the name from the workplace.
  assert.match(shells, /roleCode !== "PATIENT" && receptionHeaderContext\(session\)\.name/);
});

test("C03-F17: booking picker facts tell homonyms apart without exposing the full fiscal code", () => {
  assert.equal(maskFiscalCode("RSSMRA80A01H501U"), "RSS•••••••••501U");
  assert.equal(maskFiscalCode(""), null);
  assert.equal(maskFiscalCode(null), null);
  assert.deepEqual(patientChoiceFacts({ date_of_birth: "1981-01-01", fiscal_code: "SMPLBA81A41H501X", email: "alba@example.test", phone: null }),
    ["Nascita 01/01/1981", "CF SMP•••••••••501X", "alba@example.test"]);
  assert.deepEqual(patientChoiceFacts({ date_of_birth: "1981-01-01", fiscal_code: null, email: null, phone: "+39 333" }),
    ["Nascita 01/01/1981", "+39 333"]);
});

test("C03-F20: homonym check is accent and case insensitive and flags the same birth date", () => {
  const candidates = [
    { public_id: "1", first_name: "Niccolò", last_name: "Rossi", date_of_birth: "1980-01-01" },
    { public_id: "2", first_name: "NICCOLO", last_name: "rossi", date_of_birth: "1990-05-05" },
    { public_id: "3", first_name: "Nicola", last_name: "Rossi", date_of_birth: "1980-01-01" },
  ];
  assert.deepEqual(homonymMatches(candidates, { first_name: " niccolo ", last_name: "Rossi", date_of_birth: "1980-01-01" })
    .map((row) => [row.public_id, row.sameBirthDate]), [["1", true], ["2", false]]);
  assert.deepEqual(homonymMatches(candidates, { first_name: "", last_name: "Rossi" }), []);
});

test("C03-F19: booking failures are explained and say whether the chosen slot is still valid", () => {
  assert.deepEqual(bookingFailure({ status: 409, code: "SLOT_ALREADY_BOOKED" }),
    { message: "L’orario scelto è stato appena occupato. Scegli un altro orario.", clearSlot: true });
  assert.equal(bookingFailure({ status: 409, code: "IDEMPOTENCY_CONFLICT" }).clearSlot, true);
  assert.match(bookingFailure({ status: 409, code: "IDEMPOTENCY_CONFLICT" }).message, /già stata inviata con dati diversi/);
  assert.equal(bookingFailure({ status: 409, code: "IDEMPOTENCY_REQUEST_IN_PROGRESS" }).clearSlot, false);
  assert.equal(bookingFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }).clearSlot, false);
  assert.equal(bookingFailure({ status: 0, name: "TypeError" }).clearSlot, false);
  assert.match(bookingFailure({ status: 0, name: "TypeError" }).message, /senza creare duplicati/);
});

test("R1021F-11: an expired session and a denied permission are two different booking messages", () => {
  const expired = bookingFailure({ status: 401, code: "UNAUTHENTICATED" }), denied = bookingFailure({ status: 403, code: "FORBIDDEN" });
  assert.match(expired.message, /sessione non è più valida: accedi di nuovo/); assert.doesNotMatch(expired.message, /autorizzazione|amministratore/);
  assert.match(denied.message, /Non hai l’autorizzazione per completare la prenotazione.*contatta l’amministratore/); assert.doesNotMatch(denied.message, /sessione|Accedi di nuovo/i);
  assert.equal(bookingFailure({ status: 403, code: "INVALID_CSRF" }).message, expired.message);   // a stale session token, not a permission
  assert.deepEqual([expired.clearSlot, denied.clearSlot], [false, false]);   // refused before any change: the chosen time stays
});

test("appointment command failures say what changed and what to do", () => {
  assert.match(commandFailure({ status: 412 }), /cambiati nel frattempo/);
  assert.match(commandFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }), /non consente più questa operazione/);
  assert.match(commandFailure({ status: 403 }), /autorizzazione/);
  // C10.2.1 (DECISIONS_C10_2_1 §3): no answer is an unknown outcome, verified before any repeat (was /Verifica la connessione/).
  assert.equal(commandFailure({ status: 0 }), "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione.");
});

test("C03-F22: portal card states follow portal_access and the server rules for invite and revoke", () => {
  assert.deepEqual(portalAccessView(undefined), null);
  assert.deepEqual(portalAccessView({ status: "NONE", invitation_expires_at: null }),
    { label: "Nessun accesso al portale", tone: "", detail: null, canInvite: true, canRevoke: false, revokeLabel: null, inviteBlocked: null, canRelink: false, relinkLabel: null });
  const invited = portalAccessView({ status: "INVITED", invitation_expires_at: "2026-09-03T05:30:00Z" });
  assert.equal(invited.label, "Invito inviato"); assert.match(invited.detail, /Scade il 3 settembre 2026/);
  assert.equal(invited.canInvite, true); assert.equal(invited.canRevoke, true); assert.equal(invited.revokeLabel, "Ritira invito");
  assert.equal(portalAccessView({ status: "INVITATION_EXPIRED" }).revokeLabel, "Ritira invito");
  assert.deepEqual([portalAccessView({ status: "ACTIVE" }).canInvite, portalAccessView({ status: "ACTIVE" }).revokeLabel], [false, "Revoca accesso"]);
  assert.deepEqual([portalAccessView({ status: "REVOKED" }).canInvite, portalAccessView({ status: "REVOKED" }).canRevoke], [true, false]);
});

test("MB-03 command: api client posts the closure with If-Match and the controller refreshes the appointment", async () => {
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf", fetchImpl: async (path, options) => {
    calls.push({ path, options });
    return { ok: true, status: 200, json: async () => ({ data: { public_id: "a1", status: "CHECKED_IN", administratively_closed_at: "x" } }), headers: new Headers({ ETag: '"appointment:a1:5"' }) };
  } });
  await api.closeAppointmentAdministratively("a1", "VISITA DA RIPROGRAMMARE", '"appointment:a1:4"');
  assert.equal(calls[0].path, "/api/v2/appointments/a1/administrative-closure");
  assert.equal(calls[0].options.method, "POST");
  assert.equal(calls[0].options.headers["If-Match"], '"appointment:a1:4"');
  assert.deepEqual(JSON.parse(calls[0].options.body), { reason_code: "VISITA DA RIPROGRAMMARE" });
  const scheduling = createSchedulingController({ api: {
    getAppointment: async () => ({ payload: { data: { public_id: "a1", status: "CHECKED_IN" } }, headers: { get: () => '"appointment:a1:4"' } }),
    closeAppointmentAdministratively: async (...args) => { calls.push(args); return { payload: { data: { public_id: "a1", status: "CHECKED_IN", administratively_closed_at: "x" } }, headers: { get: () => '"appointment:a1:5"' } }; },
  } });
  await scheduling.load("a1");
  const closed = await scheduling.closeAdministratively("VISITA DA RIPROGRAMMARE");
  assert.deepEqual(calls[1], ["a1", "VISITA DA RIPROGRAMMARE", '"appointment:a1:4"']);
  assert.equal(closed.administratively_closed_at, "x");
  assert.equal(scheduling.selectedAppointment().etag, '"appointment:a1:5"');
});

test("C03-F02/F04/F35: the overview reads the whole-day agenda projection once, without N+1 and without fixed claims", () => {
  const today = functionBody(receptionPages, "receptionToday", "patientForm");
  assert.match(today, /reception\.todayAgenda\(/);
  assert.match(today, /daySummary\(/);
  assert.match(today, /welcomeQueue\(/);
  for (const banned of ["api.getAppointment", "api.getPatient", "enrichAppointments", "Tutto operativo", "Note operative", "rows.slice(0, 12)"]) {
    assert.equal(today.includes(banned), false, `overview still contains ${banned}`);
  }
  assert.match(today, /workplaceFacts\(session\?\.workplace\)/);
  const css = read("../frontend/v2/styles/pages.css");
  assert.ok(css.includes(".reception-dashboard .reception-person__copy strong{overflow:visible;text-overflow:clip;white-space:normal}"), "full names on the overview (C03-F03)");
});

test("C03-F05/F06: agenda rows and title use the visit-day rule and the selected day", () => {
  const table = functionBody(workflow, "receptionAgendaTable", "receptionPatients");
  assert.match(table, /appointmentActions\(row, \{ actor: "RECEPTION", canManage: false, canCheckIn, now \}\)/);
  assert.equal(table.includes("10 min di ritardo"), false);
  const agenda = functionBody(workflow, "receptionAgenda", "fullReceptionName");
  assert.match(agenda, /agendaTitle\(/);
  // C04.1 F48 (approved: "update the tests that require the dynamic title"): the tab title is the static route title
  assert.doesNotMatch(agenda, /document\.title = /);
  assert.equal(agenda.includes("in attesa"), false, "the late count is not a waiting count");
});

test("C03-F11 MB-03: appointment detail offers the closure with a reason and shows it in the timeline", () => {
  const detail = functionBody(workflow, "receptionAppointment", "patientAppointments");
  assert.match(detail, /actions\.includes\("close-administratively"\)/);
  assert.match(detail, /scheduling\.closeAdministratively\(/);
  assert.match(detail, /Chiudi amministrativamente/);
  assert.match(detail, /administratively_closed_at/);
  assert.match(detail, /receptionStatusCode\(row\)/);
});

test("C03-F12/F13/F14/F16: commands summarise the visit, require identity confirmation and report the outcome with focus", () => {
  const detail = functionBody(workflow, "receptionAppointment", "patientAppointments");
  assert.match(detail, /acknowledgeLabel: "Ho verificato l’identità del paziente con un documento"/);
  assert.equal((detail.match(/contextRows: visitSummary/g) || []).length >= 3, true, "check-in, cancel and no-show dialogs show the visit summary");
  assert.match(detail, /reception-action-notice/);
  for (const outcome of ["Appuntamento annullato", "Assenza registrata", "Nuovo orario confermato", "Visita chiusa amministrativamente"]) {
    assert.ok(detail.includes(outcome), `missing outcome ${outcome}`);
  }
  assert.match(detail, /Il check-in si registra il giorno della visita/);
  // C03.1 F10: same-day rectification by Reception (functional tests in frontend_c031_reception.test.mjs); later, the Doctor.
  assert.match(detail, /contatta il medico responsabile/);
  const dialog = functionBody(components, "confirmationDialog", "staleDataAlert");
  assert.match(dialog, /acknowledgeLabel/);
  assert.match(dialog, /confirm\.disabled = !acknowledge\.checked/);
  const reasonDialogBody = functionBody(workflow, "reasonDialog", "allCatalog");
  assert.match(reasonDialogBody, /contextRows/);
  assert.match(reasonDialogBody, /errorMessage/);
});

test("C03-F15: rescheduling a visit whose start time has passed shows an explicit warning (server accepts it, D12)", () => {
  const panel = functionBody(workflow, "reschedulePanel", "appointmentDetailCard");
  assert.match(panel, /startedAlready\(row\)/);
  assert.match(panel, /L’orario di inizio di questa visita è già passato/);
});

test("C03-F17: the booking picker searches the server for active patients and shows distinguishing facts", () => {
  const booking = functionBody(workflow, "receptionBook", "receptionAppointment");
  assert.equal(booking.includes("reception.allPatients("), false, "no download of the whole patient registry");
  assert.match(booking, /reception\.patientPage\(query, 1, 10, \{ status: "ACTIVE" \}\)/);
  assert.match(booking, /patientChoiceFacts\(patient\)/);
  assert.match(booking, /id: "booking-patient", type: "search"/);
  assert.equal(/h\("select", \{ id: "booking-patient"/.test(booking), false, "the native select of every patient is gone");
  assert.match(booking, /Seleziona un paziente dai risultati della ricerca/);
});

test("C03-F18: after a confirmed booking the summary can no longer be edited into a second booking", () => {
  const booking = functionBody(workflow, "receptionBook", "receptionAppointment");
  assert.match(booking, /review\.querySelectorAll\("\.reception-review-modify"\)\.forEach\(\(button\) => button\.remove\(\)\)/);
  assert.match(booking, /"Nuova prenotazione"/);
});

test("C03-F19: booking failures are shown next to the confirm button, focused, and a taken slot must be chosen again", () => {
  const booking = functionBody(workflow, "receptionBook", "receptionAppointment");
  assert.match(booking, /const failure = bookingFailure\(error\)/);
  assert.match(booking, /if \(failure\.clearSlot\) scheduling\.invalidateSlot\(\)/);
  assert.match(booking, /Scegli un altro orario/);
  assert.match(booking, /alert\.focus\(\)/);
});

test("C03-F25: the patients status filter says what it sends (DECEASED), ARCHIVED stays excluded by the server", () => {
  const patients = functionBody(workflow, "receptionPatients", "appointmentActions");
  assert.match(patients, /\["DECEASED", "Deceduti"\]/);
  assert.equal(patients.includes("Non attivi"), false);
});

test("C03-F22/F23/F24: patient detail shows the portal state, revokes pending invitations and leaves edit mode after saving", () => {
  const detail = functionBody(receptionPages, "receptionPatientDetail");
  assert.match(detail, /portalAccessView\(patient\.portal_access, patient\)/);
  assert.match(detail, /view\.revokeLabel/);
  assert.match(detail, /Reinvia invito/);
  assert.match(detail, /Invia invito/);
  assert.equal(detail.includes("portalCard.prepend(alertBox("), false, "no stacked stale alerts");
  assert.match(detail, /portalFailure\(error, "revoke"\)/);
  assert.match(detail, /setEditing\(false\)/);
  assert.match(detail, /"aria-expanded"/);
  assert.match(detail, /staleDataAlert\(/);
  assert.match(detail, /text: "Scheda paziente"/);
  const css = read("../frontend/v2/styles/components.css");
  assert.ok(css.includes(".state-dialog--danger .dialog__body>.alert,.state-dialog--danger .dialog__body>.state-dialog__acknowledge{grid-column:1/-1"), "dialog errors span the whole dialog (C03-F23)");
});

test("C03-F20/F21: creation warns about homonyms, clears corrected inline errors and confirms the new patient", () => {
  const create = functionBody(receptionPages, "receptionPatientNew", "receptionPatientDetail");
  assert.match(create, /homonymMatches\(/);
  assert.match(create, /Crea comunque/);
  assert.match(create, /form\.addEventListener\("input"/);
  assert.match(create, /pendingNotice = \{ id: row\.public_id/);
  assert.match(functionBody(receptionPages, "receptionPatientDetail"), /pendingNotice\?\.id === id/);
});

/** CSS rules outside any at-rule block (base layer, applied at every width). */
function topLevelCss(css) {
  let out = ""; let depth = 0; let skipFrom = -1;
  for (let i = 0; i < css.length; i += 1) {
    const char = css[i];
    if (depth === 0 && css.startsWith("@media", i)) skipFrom = i;
    if (char === "{") depth += 1;
    if (skipFrom === -1) out += char;
    if (char === "}") { depth -= 1; if (depth === 0 && skipFrom !== -1) skipFrom = -1; }
  }
  return out;
}

test("C03-F27: Reception notifications use the designed layout: search next to its button, filters with order, status in the rail", () => {
  const notifications = functionBody(workflow, "notificationsPage");
  for (const token of ["reception-notification-layout", "reception-notification-main", "reception-notification-search", "reception-notification-controls__top", "reception-notification-controls__bottom", "reception-notification-order"]) {
    assert.ok(notifications.includes(token), `missing ${token}`);
  }
  // Mark-all stays the recipient-scoped bulk endpoint (not page-limited, Codex Phase 7).
  assert.ok(notifications.includes("api.markAllNotificationsRead()"));
  const pages = read("../frontend/v2/styles/pages.css");
  // Counters must be laid out at every width (the 430 px "0Non lette" defect).
  assert.match(topLevelCss(pages), /\.reception-notification-counts\{display:grid/);
  assert.match(topLevelCss(pages), /\.reception-notification-counts span\{/);
});

test("C03-F28/F29/F30: Reception narrow-width fixes and 24 px text-link targets, scoped to Reception selectors", () => {
  const pages = read("../frontend/v2/styles/pages.css");
  const base = topLevelCss(pages);
  // MB-13: the status badge inside a mini visit is not turned into a grid (dot on its own line).
  assert.ok(!pages.includes(".reception-mini-visits__service>span{"), "badge still matched by the mini-visit span rule");
  assert.ok(pages.includes(".reception-mini-visits__service>span:not(.badge)"));
  // Long badges keep their dot when the label wraps (320 px).
  assert.match(base, /\.reception-page \.badge:before\{flex:none/);
  // The patients sort select is not truncated at 320 px.
  assert.match(pages, /@media \(max-width:24rem\)\{[^@]*\.reception-patient-search\{grid-template-columns:minmax\(0,1fr\)/);
  // MB-16 (Reception part): text links offer a 24 px target (WCAG 2.5.8).
  assert.match(base, /\.reception-section-title a,\.reception-back-link,\.reception-form-actions>a\{[^}]*min-height:1\.5rem/);
});

test("C03: every class introduced by the C03 Reception pages has a style rule", () => {
  const css = read("../frontend/v2/styles/pages.css") + read("../frontend/v2/styles/components.css");
  for (const name of ["reception-patient-options", "reception-patient-option", "reception-patient-option__copy", "reception-patient-option__action",
    "reception-booking-patient-hint", "reception-booking-failure", "reception-closure-card", "reception-closure-card--to-close", "reception-closure-card--closed",
    "reception-action-notice", "reception-homonym-warning", "reception-homonym-list", "reception-patient-loading-title", "reception-closure-callout", "reception-closures__section",
    "reception-portal-error", "reception-form-error", "reception-create-error", "state-dialog__acknowledge"]) {
    assert.match(css, new RegExp(`\.${name}[{:,. >\[]`), `no CSS rule for .${name}`);
  }
});

test("C03 review R1: invite is offered only to active patients with an e-mail; invite and revoke errors follow the server codes", () => {
  const none = { status: "NONE", invitation_expires_at: null };
  assert.equal(portalAccessView(none, { status: "ACTIVE", email: "a@example.test" }).canInvite, true);
  const noEmail = portalAccessView(none, { status: "ACTIVE", email: null });
  assert.equal(noEmail.canInvite, false); assert.match(noEmail.inviteBlocked, /indirizzo e-mail/);
  const deceased = portalAccessView({ status: "REVOKED" }, { status: "DECEASED", email: "a@example.test" });
  assert.equal(deceased.canInvite, false); assert.match(deceased.inviteBlocked, /non è attivo/);
  // Revoking stays possible for a non-active patient (the server does not require ACTIVE to revoke).
  assert.equal(portalAccessView({ status: "ACTIVE" }, { status: "DECEASED", email: "a@example.test" }).canRevoke, true);
  assert.match(portalFailure({ status: 409 }, "invite"), /accesso attivo oppure non ha un indirizzo e-mail/);
  assert.match(portalFailure({ status: 404 }, "invite"), /non è più attivo/);
  assert.match(portalFailure({ status: 404 }, "revoke"), /Non c’è più un invito o un accesso da revocare/);
  assert.match(portalFailure({ status: 403 }, "invite"), /autorizzazione/);
  assert.match(portalFailure({ status: 0 }, "revoke"), /Verifica la connessione/);
  const detail = functionBody(receptionPages, "receptionPatientDetail");
  assert.match(detail, /portalAccessView\(patient\.portal_access, patient\)/);
  assert.match(detail, /portalFailure\(error, "invite"\)/);
  assert.match(detail, /portalFailure\(error, "revoke"\)/);
  assert.match(detail, /view\.inviteBlocked/);
});

test("C03 review R2/R12: no check-in for a patient who is not active; the hint distinguishes future and past visit days", () => {
  const today = { status: "BOOKED", starts_at: "2026-08-31T09:00:00Z" };
  assert.ok(appointmentActions(today, { actor: "RECEPTION", now: NOW }).includes("check-in"));
  assert.equal(appointmentActions(today, { actor: "RECEPTION", now: NOW, patientActive: false }).includes("check-in"), false);
  assert.equal(visitDayHint("2026-09-01T09:00:00Z", NOW), "future");
  assert.equal(visitDayHint("2026-08-30T09:00:00Z", NOW), "past");
  assert.equal(visitDayHint("2026-08-31T20:00:00Z", NOW), null);
  const appointment = functionBody(workflow, "receptionAppointment", "patientAppointments");
  assert.match(appointment, /patientActive: patient\.status === "ACTIVE"/);
  assert.match(appointment, /visitDayHint\(row\.starts_at, now\)/);
  assert.match(appointment, /il paziente non risulta attivo/);
});

test("C03 review R3/R4: reschedule and booking failures name a taken slot and a resource that is gone", () => {
  assert.match(commandFailure({ status: 409, code: "SLOT_ALREADY_BOOKED" }), /appena occupato/);
  assert.match(commandFailure({ status: 404 }), /non è più disponibile/);
  assert.deepEqual(bookingFailure({ status: 404, code: "RESOURCE_NOT_FOUND" }),
    { message: "Il paziente, la prestazione o la sede non sono più prenotabili. Aggiorna la ricerca e riprova.", clearSlot: false });
  assert.doesNotMatch(bookingFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }).message, /stato attuale del paziente|Verifica la scheda del paziente/);
  // A slot taken during a reschedule refreshes the visible options.
  const panel = functionBody(workflow, "reschedulePanel");
  assert.match(panel, /error\?\.code === "SLOT_ALREADY_BOOKED"/);
});

test("C03 review R5/R7: the identity tick cannot re-enable a busy confirm; choosing a patient cancels a pending search", () => {
  const dialog = functionBody(components, "confirmationDialog", "staleDataAlert");
  assert.match(dialog, /if \(confirm\.getAttribute\("aria-busy"\) === "true"\) return;/);
  assert.match(dialog, /acknowledge\.disabled = true/);
  const book = functionBody(workflow, "receptionBook", "receptionAppointment");
  assert.match(book, /const choosePatient = \(patient\) => \{\s*clearTimeout\(patientTimer\); patientGeneration \+= 1;/);
});

test("C03 FASE J J-BUG-01 + review R3/R4: one focused save outcome per attempt; 'Rivedi dati' reports the reload and moves focus", () => {
  const detail = functionBody(receptionPages, "receptionPatientDetail");
  const start = detail.indexOf("form.onsubmit = async");
  const submit = detail.slice(start, detail.indexOf("// C03-F22/F23", start));
  assert.ok(start > -1 && submit.length > 0, "contact submit handler not found");
  // R4 (seen in real Chrome, J33): the previous attempt's outcome is cleared before validation, so an invalid
  // resubmit never shows the old 412/network alert next to the validation summary.
  assert.match(submit, /event\.preventDefault\(\); form\.querySelector\("\.reception-form-error"\)\?\.remove\(\); if \(validationSummary\(form\)\) return;/);
  assert.equal(submit.split('querySelector(".reception-form-error")').length - 1, 1, "outcome removed in one place only");
  // J-BUG-01: the failed outcome is prepended and focused (statement not commented out).
  assert.match(submit, /^\s*form\.prepend\(failure\); failure\.focus\(\);/m);
  // R3 (J33: focus fell to BODY and the typed values vanished silently): the reload is reported through the notice
  // path, which focuses the outcome after load().
  assert.match(submit, /staleDataAlert\(\(\) => \{ report\("Dati aggiornati", "Sono mostrati i contatti attuali: ripeti la modifica se è ancora necessaria\.", "warning"\); load\(\); \}\)/);
  assert.doesNotMatch(submit, /staleDataAlert\(\(\) => load\(\)\)/);
});

test("C03 FASE J J-UI-06/08/11: booking and creation copy match the state the operator is in", () => {
  const book = functionBody(workflow, "receptionBook", "receptionAppointment");
  assert.ok(!book.includes("Hai selezionato il paziente e la prestazione"), "rail claims a selection at step 1");
  assert.ok(book.includes("Scegli il paziente e la prestazione: nel passaggio successivo vedrai le disponibilità"));
  // The success badge already has a dot: no second check glyph.
  assert.ok(book.includes("badge badge--success\", text: \"Selezionato\""));
  // J-UI-19 / review R12: no check glyph in the selected badge or slot button (it wrapped onto its own line in the
  // 8.5rem slot-button column and is read aloud); the selected state is aria-pressed plus the highlighted row.
  // (The stepper's completed-step marker is a separate, pre-existing element.)
  assert.ok(!book.includes("✓ Selezionato"), "check glyph in the selected label");
  assert.match(book, /button\.textContent = active \? "Selezionato" : "Seleziona";/);
  const create = functionBody(receptionPages, "receptionPatientNew", "receptionPatientDetail");
  assert.match(create, /text: values\.email \? "Ora puoi prenotare una visita o inviare l’invito al portale\." : "Ora puoi prenotare una visita\. Per l’invito al portale aggiungi un indirizzo e-mail\."/);
});

test("C03 FASE J J-UI-01/02/07/10: Reception rail, row action, search focus and booking success polish, scoped to Reception selectors", () => {
  const base = topLevelCss(read("../frontend/v2/styles/pages.css"));
  // Round-4 review S8: the operator context card was removed (U1), so its rail rules (C03-added, never committed) are gone too.
  // Round-4b R4B-01: checked on the whole stylesheet, media queries included.
  assert.doesNotMatch(read("../frontend/v2/styles/pages.css"), /\.reception-dashboard__rail \.reception-contact-list/);
  // "Check-in" row button does not split at the hyphen.
  assert.match(base, /\.reception-table \.reception-row-actions \.button\{white-space:nowrap\}/);
  // Search field: one focus ring on the whole control (icon included), visible in forced colours (outline, not shadow).
  assert.match(base, /\.reception-search-input:focus-within\{[^}]*outline:var\(--focus-width,2px\) solid var\(--salus-focus\)/);
  assert.match(base, /\.reception-search-input input:focus-visible\{outline:0\}/);
  // Booking success actions stacked in the review rail at every width.
  assert.match(base, /\.reception-review-side \.reception-booking-success__actions\{grid-template-columns:1fr\}/);
  // Review T3: every selector of the FASE J block (media block included) is a Reception selector.
  const pages = read("../frontend/v2/styles/pages.css");
  const block = pages.slice(pages.indexOf("/* C03 FASE J polish"));
  const selectors = [...block.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{/g)].map((m) => m[1].trim()).filter((sel) => !sel.startsWith("@media"));
  assert.ok(selectors.length >= 8, "FASE J block not found");
  for (const group of selectors) for (const sel of group.split(",")) assert.match(sel.trim(), /^\.reception-/, `non-Reception selector ${sel}`);
});

test("C03 FASE J J-UI-14/15/16 + review R1/R2/R9/R10/R11: agenda date control at tablet widths, absences copy, greeting above the title", () => {
  const agenda = functionBody(workflow, "receptionAgenda({", "receptionAgendaTable");
  assert.ok(!agenda.includes('no-show registrato${noShow.length > 1 ? "i" : ""}'), "plural built as registrato+i");
  // R11: the highlight uses the Reception vocabulary ("Assenze registrate oggi", badge "Assente").
  assert.ok(!agenda.includes("no-show registrat"), "highlight still says no-show");
  assert.ok(agenda.includes('noShow.length === 1 ? "1 assenza registrata" : `${noShow.length} assenze registrate`'));
  const pages = read("../frontend/v2/styles/pages.css");
  // R9: no 0.01rem gap with the <=56.25rem rules (premium.css uses 56.251rem); 72rem is the desktop boundary.
  const tablet = pages.match(/@media \(min-width:56\.251rem\) and \(max-width:72rem\)\{([\s\S]*?)\n\}/);
  assert.ok(tablet, "tablet date-control block (56.251rem..72rem) not found");
  const rule = (selector) => { const at = tablet[1].indexOf(`${selector}{`); return at === -1 ? "" : tablet[1].slice(at + selector.length + 1, tablet[1].indexOf("}", at)); };
  // J-UI-14: the native input is hidden under the custom label (date shown once).
  assert.match(rule(".reception-date-control__input"), /position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer/);
  // R1 (J32: label 25 px, invisible input 44 px sticking out below): the label keeps the control height, the input does not add its own.
  assert.match(rule(".reception-date-control"), /min-height:var\(--control-height\)/);
  assert.match(rule(".reception-date-control__input"), /min-height:0/);
  // R2: a click anywhere on the label opens the picker (same pattern as premium.css at <=56.25rem).
  assert.match(rule(".reception-date-control__input::-webkit-calendar-picker-indicator"), /position:absolute;inset:0;width:auto;height:auto;cursor:pointer/);
  // R10: focus ring width from the token.
  assert.match(rule(".reception-date-control:focus-within"), /outline:var\(--focus-width,2px\) solid var\(--salus-focus\);outline-offset:2px/);
  // Between 48 and 72rem the dashboard header is a wrapping flex row (shells.css): the greeting takes its own line.
  assert.match(topLevelCss(pages), /\.reception-dashboard>\.page-header>\.reception-greeting\{flex-basis:100%\}/);
});

test("C03 review R1 + re-review RR1 (browser component): from 901 to 1440 px the agenda date label is the whole target, contains its input and shows focus (:focus-within)", async () => {
  await browserContract("C03.1");
});

test("C03 re-review RR1: on desktop (>=72.01rem) the CSS lays the date input over its label, stretches the picker indicator and rings the label on focus (picker opening: real Chrome J43)", () => {
  // Real Chrome on rc8 at 1440 px: the input was 1 px, pointer-events:none, opacity 0 -> a click opened no calendar and
  // keyboard focus on #agenda-date was invisible (no :focus-within rule above 72rem; WCAG 2.4.7).
  const pages = read("../frontend/v2/styles/pages.css");
  const start = pages.indexOf("@media (min-width:72.01rem) {");
  assert.notEqual(start, -1, "desktop Reception block not found");
  const desktop = pages.slice(start, pages.indexOf("\n}", start));
  const rule = (selector) => { const at = desktop.indexOf(`  ${selector}{`); return at === -1 ? "" : desktop.slice(at + selector.length + 3, desktop.indexOf("}", at)); };
  const input = rule(".reception-date-control__input");
  assert.doesNotMatch(input, /pointer-events:none|width:1px/);
  assert.match(input, /position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;min-height:0/);
  assert.match(rule(".reception-date-control__input::-webkit-calendar-picker-indicator"), /position:absolute;inset:0;width:auto;height:auto;cursor:pointer/);
  assert.match(rule(".reception-date-control:focus-within"), /outline:var\(--focus-width,2px\) solid var\(--salus-focus\);outline-offset:2px/);
});

test("C03 re-review RR4/RR5/RR6: patient fields carry the server lengths, Modifica only for active patients, slot button name contains its visible label", () => {
  // RR4: organization/api.py PatientInput / PatientUpdate (names 100, e-mail 320, phone 64, address 320).
  const form = functionBody(receptionPages, "patientForm");
  for (const [id, max] of [["first-name", 100], ["last-name", 100], ["email", 320], ["phone", 64], ["address", 320]]) {
    assert.match(form, new RegExp(`h\\("input", \\{ id: "${id}", [^}]*maxlength: "${max}"`), id);
  }
  // RR5: update_patient answers 409 for a patient who is not ACTIVE (organization/service.py), so no edit is offered.
  const detail = functionBody(receptionPages, "receptionPatientDetail");
  assert.match(detail, /statusBadge\(patient\.status \|\| "ACTIVE"\), patient\.status === "ACTIVE" \? editButton : null\)/);
  // RR6 (WCAG 2.5.3): the pressed slot button says "Selezionato" and its accessible name must contain it.
  const book = functionBody(workflow, "receptionBook");
  assert.match(book, /button\.setAttribute\("aria-label", `\$\{active \? "Selezionato:" : "Seleziona"\} \$\{button\.dataset\.description\}`\);/);
  assert.match(book, /"aria-label": "Seleziona " \+ description, "data-description": description/);
});

test("C03 review R5: a failed contact save names the server reason; only an unanswered request suggests the connection", () => {
  // PATCH /patients/{id} (organization/service.py update_patient): 404 not found / other organization, 409 patient not
  // ACTIVE, 412 stale (staleDataAlert), 422 field lengths (organization/api.py PatientUpdate).
  const denied = "Salvataggio non riuscito: non hai l’autorizzazione per questa operazione. Accedi di nuovo o contatta l’amministratore.";
  assert.equal(contactSaveFailure({ status: 401 }), denied);
  assert.equal(contactSaveFailure({ status: 403 }), denied);
  assert.equal(contactSaveFailure({ status: 404 }), "Salvataggio non riuscito: la scheda non è più disponibile o non rientra più nel tuo perimetro. Ricarica la pagina.");
  assert.equal(contactSaveFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }), "Salvataggio non riuscito: il paziente non è più attivo, quindi i contatti non possono essere modificati.");
  assert.equal(contactSaveFailure({ status: 422, code: "VALIDATION_ERROR" }), "Salvataggio non riuscito: controlla i dati inseriti (e-mail e indirizzo fino a 320 caratteri, telefono fino a 64 caratteri).");
  assert.equal(contactSaveFailure(new TypeError("Failed to fetch")), "Salvataggio non riuscito. Verifica la connessione e riprova.");
  // Re-review RR2: a server that answered is not a connection problem (5xx, 429 throttling, 428 and any other code).
  const unavailable = "Salvataggio non riuscito: il servizio non è momentaneamente disponibile. Riprova tra qualche istante.";
  for (const status of [500, 502, 503, 504, 429]) assert.equal(contactSaveFailure({ status }), unavailable, String(status));
  assert.equal(contactSaveFailure({ status: 428, code: "PRECONDITION_REQUIRED" }), "Salvataggio non riuscito. Ricarica la pagina e riprova.");
  assert.equal(contactSaveFailure({ status: 400 }), "Salvataggio non riuscito. Ricarica la pagina e riprova.");
  const detail = functionBody(receptionPages, "receptionPatientDetail");
  assert.match(detail, /: alertBox\(contactSaveFailure\(error\), "danger"\)\);/);
  assert.ok(!detail.includes('"Salvataggio non riuscito. Verifica la connessione e riprova."'), "fixed connection message for every status");
});

test("C03 FASE J J-UI-03 (browser component): the identity tick label reads left to right next to its checkbox in the check-in dialog", async () => {
  // The acknowledge row exists only when acknowledgeLabel is passed (Reception check-in, workflow-pages.mjs).
  const css = read("../frontend/v2/styles/components.css");
  assert.match(css, /\.state-dialog__acknowledge\{[^}]*justify-self:stretch;text-align:left\}/);
  await browserContract("C03.2");
});

test("C03 FASE J J-UI-18: the patients page subtitle does not name a fixed organization", () => {
  const page = functionBody(workflow, "receptionPatients({", "appointmentActions");
  // Reception B (org 2) saw "del Centro Salus" under a header naming its real organization.
  assert.ok(!page.includes("Centro Salus"), "hard-coded organization name in the subtitle");
  assert.ok(page.includes('"Ricerca e gestione dei pazienti della tua organizzazione."'));
});

test("C03 FASE J J-BUG-02: the reschedule panel never renders a missing late-start warning as the text null", () => {
  const panel = functionBody(workflow, "reschedulePanel(", "appointmentDetailCard");
  // replaceChildren(null) inserts the text "null": seen in real Chrome on a not-yet-started visit (Reception) and
  // reachable for every Patient reschedule (actor PATIENT never gets the warning).
  assert.doesNotMatch(panel, /replaceChildren\(h\("h2", \{ text: "Sposta appuntamento" \}\), started,/);
  assert.ok(panel.includes('panel.replaceChildren(...[h("h2", { text: "Sposta appuntamento" }), started, form, slots].filter(Boolean));'));
  // Review J2: "started" reaches the DOM only through that filtered spread.
  const inserts = [...panel.matchAll(/\b(?:append|prepend|replaceChildren|before|after)\([^;]*\bstarted\b[^;]*;/g)].map((m) => m[0]);
  assert.equal(inserts.length, 1, `started inserted elsewhere: ${inserts.join(" | ")}`);
  assert.match(inserts[0], /\.filter\(Boolean\)\);$/);
});
test("C03 specialist review U1/U2: organization and site appear once outside the header and the reception queue comes before the closures", () => {
  const today = functionBody(receptionPages, "receptionToday(", "patientForm(");
  // U1 (ui-ux-designer, H01 at 1440 px): organization and site appeared in the header, the subtitle and a "Contesto operativo" rail card.
  assert.ok(!today.includes("Contesto operativo"), "duplicate operator context card");
  assert.match(today, /h\("aside", \{ className: "reception-dashboard__rail" \}, quick\)/);
  // The subtitle keeps organization and site: below 64rem the header context is hidden (shells.css), so it is the only place left.
  assert.match(today, /place\?\.organization \|\| session\?\.organization\?\.name, place\?\.site\]/);
  // U2: "Da accogliere" (the desk queue) first; closures of invalidated visits after it, with their count in the day summary.
  assert.match(today, /h\("div", \{ className: "reception-dashboard__main" \}, welcome, closing\)/);
  // Round-4 review S7: the first counter's detail comes from dayTotalDetail (closed visits included, cancelled ones excluded).
  assert.match(today, /dayTotalDetail\(summary\)/);
});

test("C03 specialist review A2/A7: the homonym warning is described by its message and a stale creation error is cleared on every submit", () => {
  const page = functionBody(receptionPages, "receptionPatientNew(", "receptionPatientDetail(");
  // A2 (accessibility-specialist): the focused section announced only its title, not what to check.
  assert.match(page, /"aria-describedby": "reception-homonym-message"/);
  assert.match(page, /h\("p", \{ id: "reception-homonym-message", text: message \}\)/);
  // A7: a network error followed by a submit that stopped on the homonym warning left the old alert above the form.
  const submit = page.slice(page.indexOf("form.onsubmit"));
  const clear = submit.indexOf('form.querySelector(".reception-create-error")?.remove()');
  assert.ok(clear !== -1 && clear < submit.indexOf("validationSummary(form)"), "creation error not cleared before validation");
});

test("C03 specialist review A1 (browser component): after a failed confirmation the focus is on the error inside the dialog, not on the page body", async () => {
  // setBusy disables the focused confirm button during the request; on failure nothing gave the focus back.
  await browserContract("C03.3");
});

test("C03 round-4 review S7: the first counter's detail accounts for every visit of its total and keeps cancelled visits out", () => {
  // J44/J47 on rc10: 19 visits, detail "8 arrivati · 1 annullata · 1 da chiudere"; the visit closed earlier was in no sub-count.
  assert.equal(dayTotalDetail({ arrived: 8, toClose: 1, closed: 1, cancelled: 1 }), "8 arrivati · 1 da chiudere · 1 chiusa · esclusa 1 annullata");
  assert.equal(dayTotalDetail({ arrived: 1, toClose: 0, closed: 2, cancelled: 3 }), "1 arrivato · 2 chiuse · escluse 3 annullate");
  assert.equal(dayTotalDetail({ arrived: 0, toClose: 2, closed: 0, cancelled: 0 }), "0 arrivati · 2 da chiudere");
  // ADR-043 D3: a closed visit stays CHECKED_IN with its slot, so it is part of the day total and counted as closed.
  const rows = [
    { status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: "2026-12-05T10:00:00Z", starts_at: "2026-12-05T09:00:00+01:00" },
    { status: "CHECKED_IN", clinical_access_invalidated: true, administratively_closed_at: null, starts_at: "2026-12-05T09:30:00+01:00" },
    { status: "FULFILLED", starts_at: "2026-12-05T08:00:00+01:00" },
    { status: "CANCELLED", starts_at: "2026-12-05T11:00:00+01:00" },
  ];
  const summary = daySummary(rows, "2026-12-05T12:00:00+01:00");
  assert.equal(summary.total, 3);
  assert.equal(dayTotalDetail(summary), "1 arrivato · 1 da chiudere · 1 chiusa · esclusa 1 annullata");
});

test("C03 round-4 review S4: a failed patient creation focuses its error, like the contact save (J-BUG-01)", () => {
  const page = functionBody(receptionPages, "receptionPatientNew(", "receptionPatientDetail(");
  const failure = page.slice(page.indexOf("catch (error) {", page.indexOf("form.onsubmit")));
  // The error is prepended above the fields; without focus a keyboard user stays on the re-enabled submit or on <body>.
  assert.match(failure, /const failure = h\("div", \{ className: "reception-create-error", tabindex: "-1" \}/);
  assert.match(failure, /form\.prepend\(failure\); failure\.focus\(\);/);
});

test("C03 round-4 review S1 (browser component): at <=72rem the only rail card of the overview fills the rail", async () => {
  // Real Chrome J50 on rc10: at 1024 and 800 px "Azioni rapide" took half of a two-column rail and left the other half empty.
  await browserContract("C03.4");
});

test("C03 round-4 review S2 (browser component): after a failed reason dialog (cancel, no-show, reschedule, MB-03 closure) the focus is on the error", async () => {
  // Real Chrome J51 on rc10: stale cancellation, Tab to the confirm button, Enter -> 412 and document.activeElement BODY.
  await browserContract("C03.5");
});

test("C03 round-4b R4B-07: every non-cancelled visit of the day is counted in exactly one counter", () => {
  // Statuses of app/v2/appointments/models.py; closure flags only matter for CHECKED_IN (closureState).
  const statuses = ["BOOKED", "CHECKED_IN", "FULFILLED", "CANCELLED", "NO_SHOW"];
  for (const status of statuses) for (const invalidated of [false, true]) for (const closed of [null, "2026-12-05T10:00:00Z"]) {
    const row = { status, clinical_access_invalidated: invalidated, administratively_closed_at: closed, starts_at: "2026-12-05T09:00:00+01:00" };
    const s = daySummary([row], "2026-12-05T12:00:00+01:00");
    const buckets = s.arrived + s.toWelcome + s.noShow + s.toClose + s.closed;
    assert.equal(buckets, s.total, `${status} invalidated=${invalidated} closed=${Boolean(closed)}`);
    assert.equal(s.total + s.cancelled, 1, `${status}: counted in the total or as cancelled`);
  }
});

test("C03 round-4b R4B-02 (browser component): at <=72rem the agenda highlight card fills its rail", async () => {
  // Real Chrome J53 on rc11, 1024 px, agenda of 5 Dec: "In evidenza" took 352 of 719 px (pre-existing, same rule as S1).
  await browserContract("C03.6");
});
