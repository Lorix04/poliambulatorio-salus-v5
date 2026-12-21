import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const reception = fs.readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
const shellCss = fs.readFileSync(new URL("../frontend/v2/styles/shells.css", import.meta.url), "utf8");

function functionBody(source, exportName, nextExport = null) {
  const start = source.indexOf(`export function ${exportName}`);
  assert.notEqual(start, -1, `missing ${exportName}`);
  const end = nextExport ? source.indexOf(`export function ${nextExport}`, start + 1) : source.length;
  return source.slice(start, end === -1 ? source.length : end);
}

test("F40 keeps Reception primary navigation aligned to the approved workspace", () => {
  const nav = shells.match(/RECEPTION:\s*\[[\s\S]*?\],\n\s*DOCTOR:/)?.[0] || "";
  for (const [href, label] of [
    ["/app/reception/today", "Oggi"],   // C11-QA Q-29: REGOLE R1 renamed «Panoramica» to «Oggi»
    ["/app/reception/agenda", "Agenda"],
    ["/app/reception/patients", "Pazienti"],
    ["/app/reception/book", "Prenotazioni"],
    ["/app/reception/notifications", "Notifiche"],
  ]) {
    assert.ok(nav.includes(href), `missing ${href}`);
    assert.ok(nav.includes(label), `missing ${label}`);
  }
  assert.match(shells, /staff-shell--reception/);
});

test("F40 dashboard follows the CURRENT reception information hierarchy", () => {
  // C03 (F02/F03/F04/F35): one whole-day agenda projection replaces the per-row detail requests (N+1),
  // "Pazienti recenti" (today's first rows, without patient ids in the projection) and the fixed notes.
  // C03 specialist review U1: the C03-added "Contesto operativo" card is gone (header + subtitle carry the context).
  for (const token of [
    "Agenda di oggi", "Da accogliere", "Azioni rapide",
    "reception-metrics", "reception-dashboard__rail",
  ]) assert.ok(reception.includes(token), `missing ${token}`);
  assert.match(reception, /reception\.todayAgenda/);
});

test("F40 agenda and patient list use rich administrative tables and real filters", () => {
  const agenda = functionBody(workflow, "receptionAgenda", "receptionPatients");
  for (const token of ["Sede", "Professionista", "Prestazione", "Stato", "Azzera filtri", "reception-agenda-rail"]) {
    assert.ok(agenda.includes(token), `agenda missing ${token}`);
  }
  assert.match(agenda, /row\.location_public_id === location/);
  assert.match(agenda, /row\.service_public_id === service/);
  assert.match(agenda, /row\.practitioner_public_id === practitioner/);
  assert.match(agenda, /row\.status === status/);

  const patients = functionBody(workflow, "receptionPatients", "receptionBook");
  for (const token of ["Nome, codice fiscale, e-mail o telefono", "Data di nascita", "Codice fiscale", "Contatto", "Nuovo paziente"]) {
    assert.ok(patients.includes(token), `patients missing ${token}`);
  }
});

test("F40 patient detail stays administrative and reuses supported portal actions", () => {
  const detail = functionBody(reception, "receptionPatientDetail");
  for (const token of ["Contatti", "Accesso portale", "Prossime visite", "Visite recenti", "Accesso limitato"]) {
    assert.ok(detail.includes(token), `patient detail missing ${token}`);
  }
  assert.match(detail, /portal\.invite/);
  assert.match(detail, /portal\.revoke/);
  assert.match(detail, /api\.listAppointments/);
  assert.match(detail, /contenuti clinici non sono disponibili/);
});

test("F40 Reception booking is a four-step assisted flow using the existing scheduling controller", () => {
  const booking = functionBody(workflow, "receptionBook", "receptionAppointment");
  for (const token of ["Paziente", "Prestazione", "Disponibilità", "Conferma", "Prenotazione assistita", "reception-slot-row", "Conferma prenotazione"]) {
    assert.ok(booking.includes(token), `booking missing ${token}`);
  }
  assert.match(booking, /scheduling\.search/);
  assert.match(booking, /scheduling\.first/);
  assert.match(booking, /scheduling\.selectSlot/);
  assert.match(booking, /scheduling\.book/);
  assert.equal(booking.includes("note_prenotazione"), false);
  assert.equal(booking.includes("booking_notes"), false);
});

test("F40 appointment detail exposes only capability/state-aware administrative actions", () => {
  const appointment = functionBody(workflow, "receptionAppointment", "patientAppointments");
  assert.match(appointment, /appointmentActions\(row, \{ actor: "RECEPTION"/);
  assert.match(appointment, /store\.hasCapability\("appointment\.manage"\)/);
  assert.match(appointment, /store\.hasCapability\("appointment\.check_in"\)/);
  assert.match(appointment, /scheduling\.checkIn/);
  assert.match(appointment, /scheduling\.cancel/);
  assert.match(appointment, /scheduling\.noShow/);
  assert.match(appointment, /reception-checkin-success/);
  assert.ok(appointment.includes("Cronologia amministrativa"));
  // C03.1 R8 (review C031-R1): the timeline is the server history, rendered and checked in the real page by the browser
  // case C031.R1A3 (frontend_c031_reception.test.mjs); no source-string check here.
});

test("F40 Reception notifications uses paginated listing and the recipient-scoped bulk-read", () => {
  const notifications = functionBody(workflow, "notificationsPage");
  assert.match(notifications, /role_code === "RECEPTION"/);
  assert.match(notifications, /api\.listNotifications/);
  assert.match(notifications, /api\.markNotificationRead/);
  assert.match(notifications, /reception-notification-tabs/);
  assert.ok(notifications.includes("api.markAllNotificationsRead"));
});

test("F40 visual layer covers Reception surfaces and responsive collapse without literal colors", () => {
  for (const selector of [
    ".reception-dashboard__grid", ".reception-agenda-layout", ".reception-table",
    ".reception-two-column", ".reception-booking-steps", ".reception-slot-row",
    ".reception-appointment-layout", ".reception-notification-layout",
  ]) assert.ok(css.includes(selector), `missing ${selector}`);
  assert.match(css, /@media \(max-width: 72rem\)/);
  assert.match(css, /@media \(max-width: 47\.99rem\)/);
  assert.match(css, /@media \(max-width: 24rem\)/);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(css), false, "F40 must use semantic design tokens");
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(shellCss), false, "F40 shell polish must use semantic design tokens");
});
