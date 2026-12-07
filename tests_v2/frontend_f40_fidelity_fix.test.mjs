import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
const reception = fs.readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");

function body(source, name, next = null) {
  const start = source.indexOf(`export function ${name}`);
  assert.notEqual(start, -1, `missing ${name}`);
  const end = next ? source.indexOf(`export function ${next}`, start + 1) : source.length;
  return source.slice(start, end === -1 ? source.length : end);
}

test("F40 Fidelity makes agenda navigation and table composition match the approved reference", () => {
  const agenda = body(workflow, "receptionAgenda", "receptionPatients");
  for (const token of ["Giorno precedente", "Giorno successivo", "Appuntamenti della giornata", "In evidenza", "Stanza"]) {
    assert.ok(agenda.includes(token), `agenda fidelity missing ${token}`);
  }
  assert.match(css, /reception-date-control__text/);
  assert.match(css, /reception-agenda-table-card/);
});

test("F40 Fidelity patient surfaces retain real semantics while adopting the mockup hierarchy", () => {
  const patients = body(workflow, "receptionPatients", "receptionBook");
  const detail = body(reception, "receptionPatientDetail");
  for (const token of ["Ordina per", "Nessun risultato per la ricerca", "Nessun risultato per i filtri"]) assert.ok(patients.includes(token));
  assert.ok(detail.includes("Consensi"));
  // C03.1 R8 / F34 (review C031-R1): the consent card is rendered and checked in the real patient page by the browser case
  // C031.R1C (frontend_c031_reception.test.mjs); no source-string check here.
  assert.ok(detail.includes("reception-patient-hero--detail"));
});

test("F40 Fidelity booking collapses completed steps into a summary and exposes a truthful review", () => {
  const booking = body(workflow, "receptionBook", "receptionAppointment");
  for (const token of ["reception-booking-summary", "Orario selezionato", "Prima di confermare"]) {
    assert.ok(booking.includes(token), `booking fidelity missing ${token}`);
  }
  // C03-F17: the native select became a server search; the step still advances once a patient is chosen.
  assert.match(booking, /setStep\(chosenPatient \? 2 : 1\)/);
  assert.equal(booking.includes("note_prenotazione"), false);
});

test("F40 Fidelity appointment and check-in keep the service title visible with a truthful administrative timeline", () => {
  const appointment = body(workflow, "receptionAppointment", "patientAppointments");
  assert.match(appointment, /replaceChildren\(row\.service_name \|\| "Visita"\)/);
  assert.ok(appointment.includes("Cronologia amministrativa"));
  assert.ok(appointment.includes("Check-in registrato"));
  // C03.1 R8 (review C031-R1): the timeline is the server history, rendered and checked in the real page by the browser
  // case C031.R1A3 (frontend_c031_reception.test.mjs); no source-string check here.
  assert.match(css, /reception-appointment-page>\.page-header\{display:flex/);
});

test("F40 Fidelity notifications and shell add visual hierarchy without unsupported bulk mutations", () => {
  const notifications = body(workflow, "notificationsPage");
  for (const token of ["Cerca nelle notifiche", "Più recenti", "Stato notifiche", "Nessun elemento corrisponde ai criteri selezionati."]) assert.ok(notifications.includes(token));
  assert.ok(notifications.includes("api.markAllNotificationsRead"));
  assert.ok(shells.includes("showCount: role === \"RECEPTION\""));
  assert.match(css, /reception-notification-group/);
});
