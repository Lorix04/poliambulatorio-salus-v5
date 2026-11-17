import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
const reception = fs.readFileSync(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");

function body(source, name, next = null) {
  const start = source.indexOf(`export function ${name}`);
  assert.notEqual(start, -1, `missing ${name}`);
  const end = next ? source.indexOf(`export function ${next}`, start + 1) : source.length;
  return source.slice(start, end === -1 ? source.length : end);
}

test("F40 Fidelity Fix 2 gives duplicate fiscal code errors field-level feedback", () => {
  const create = body(reception, "receptionPatientNew");
  for (const token of ["reception-validation-banner", "Ci sono dati da correggere", "Controlla il codice fiscale e inserisci un valore valido.", 'aria-invalid', "reception-field--invalid"]) {
    assert.ok(create.includes(token), `missing inline validation token: ${token}`);
  }
  assert.match(css, /\.reception-validation-banner\{/);
  assert.match(css, /\.reception-field--invalid input/);
  assert.match(css, /\.reception-field-error\{/);
});

test("F40 Fidelity Fix 2 renders only truthful administrative timeline events", () => {
  const appointment = body(workflow, "receptionAppointment", "patientAppointments");
  assert.ok(appointment.includes("Cronologia amministrativa"));
  assert.ok(appointment.includes("Prenotazione registrata"));
  assert.ok(appointment.includes("Check-in registrato"));
  assert.ok(appointment.includes("cronologia completa non è esposta dal contratto API corrente"));
  assert.equal(appointment.includes("Appuntamento spostato"), false);
  assert.match(css, /\.reception-admin-timeline\{/);
  assert.match(css, /\.reception-admin-timeline__dot\{/);
});

test("F40 Fidelity Fix 2 upgrades Reception notifications without inventing a bulk endpoint", () => {
  const notifications = body(workflow, "notificationsPage");
  for (const token of ["Segna tutte come lette", "Carica altre notifiche", "reception-notification-mark-all", "reception-notification-load-more"]) {
    assert.ok(notifications.includes(token), `missing notification fidelity token: ${token}`);
  }
  assert.ok(notifications.includes("api.markNotificationRead"));
  assert.equal(notifications.includes("markAllNotificationsRead"), false);
  assert.match(css, /reception-notification-mark-all/);
  assert.match(css, /reception-notification-load-more/);
});

test("F40 Fidelity Fix 2 retains responsive rules for the corrected surfaces", () => {
  assert.match(css, /@media \(max-width: 72rem\)/);
  assert.match(css, /@media \(max-width: 47\.99rem\)/);
  for (const token of ["reception-validation-banner", "reception-admin-timeline-card", "reception-notification-layout"]) {
    assert.ok(css.includes(token), `missing responsive surface selector ${token}`);
  }
});
