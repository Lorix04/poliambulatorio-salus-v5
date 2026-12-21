import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const patient = fs.readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");
const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
const icons = fs.readFileSync(new URL("../frontend/v2/js/icons.mjs", import.meta.url), "utf8");

test("F39 gives Patient Portal a dedicated patient-owned booking surface", () => {
  assert.match(app, /case "patient-book": return patientBook\(shared\)/);
  assert.equal(app.includes("patientMode: true"), false);
  assert.match(patient, /export function patientBook/);
  assert.equal(patient.includes("patient_public_id"), false);
  assert.match(patient, /scheduling\.book\(\)/);
  assert.match(patient, /Passaggi prenotazione/);
  assert.match(patient, /Prestazione/);
  assert.match(patient, /Disponibilità/);
  assert.match(patient, /Conferma/);
});

test("Patient home prioritizes its next appointment and uses existing data sources", () => {
  for (const token of ["Prossimo appuntamento", "Cerca e prenota una visita", "Ultimo referto"]) {
    assert.ok(patient.includes(token), `missing ${token}`);
  }
  assert.match(patient, /portal\.loadProfile\(\)/);
  assert.match(patient, /scheduling\.listAll\(\)/);
  assert.match(patient, /api\.listReports\(1\)/);
  // C04.1 (approved design polish): the bell moved from Home only to every Patient page; it stays capability-gated.
  assert.match(shells, /store\.hasCapability\("notification\.read"\) \? notificationButton\(api, \{ allHref: "\/app\/patient\/notifications"/);
  // C04.2 review L06 item 4: the regex above is unanchored, so it must also be impossible to gate the bell on Home again
  assert.doesNotMatch(shells, /isHome\s*&&\s*store\.hasCapability\("notification\.read"\)/);
});

test("F39 appointment views preserve patient-only actions and server scheduling contracts", () => {
  assert.match(workflow, /export function patientAppointments/);
  assert.match(workflow, /patient-segmented/);
  assert.match(workflow, /Prossimi/);
  assert.match(workflow, /Passati/);
  assert.match(workflow, /Vedi tutti/);
  assert.match(workflow, /appointmentActions\(row, \{ actor: "PATIENT"/);
  // C11 P1/P2/P3: the Patient commands run in the change sheet opened from the detail, with the same server contracts
  const sheet = fs.readFileSync(new URL("../frontend/v2/js/patient-change-sheet.mjs", import.meta.url), "utf8");
  assert.match(sheet, /scheduling\.cancel\("PATIENT_REQUEST"\)/);
  assert.match(sheet, /scheduling\.reschedule\("PATIENT_REQUEST"\)/);
  assert.match(workflow, /patientChangeSheet\(\{ kind, api, scheduling, row, /);
});

test("F39 reports expose only patient-visible finalized states and protected downloads", () => {
  for (const status of ["FINAL", "AMENDED", "ENTERED_IN_ERROR"]) {
    assert.ok(patient.includes(status) || workflow.includes(status), `missing report state ${status}`);
  }
  assert.match(workflow, /collectAllPages\(\(page, size\) => api\.listReports/);
  assert.match(patient, /api\.downloadDocument\(document\.public_id\)/);
  assert.match(patient, /Questo referto contiene dati sanitari personali/);
});

test("F39 privacy uses only the patient projections and does not expose staff identity", () => {
  assert.match(workflow, /api\.getCurrentPrivacyNotice\(\)/);
  assert.match(workflow, /api\.listOwnConsents/);
  assert.match(workflow, /api\.listOwnAccessLog/);
  assert.match(workflow, /Identità degli operatori e dettagli tecnici restano riservati/);
  assert.equal(workflow.includes("staff_email"), false);
  assert.equal(workflow.includes("actor_email"), false);
  assert.equal(workflow.includes("tel:+390000000000"), false);
});

test("F39 profile keeps canonical ETag update flow and does not invent account settings", () => {
  assert.match(patient, /portal\.loadProfile\(\)/);
  assert.match(patient, /portal\.updateProfile\(Object\.fromEntries\(new FormData\(form\)\)\)/);
  assert.match(patient, /Vai alla Privacy/);
  assert.equal(patient.includes("Cambia password"), false);
  assert.equal(patient.includes("Cambia ruolo"), false);
});



test("F39 privacy is a child of Profile rather than a primary patient destination", () => {
  const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");
  const navBlock = shells.match(/const PATIENT_NAV = Object\.freeze\(\[[\s\S]*?\]\);/)?.[0] || "";
  assert.equal(navBlock.includes('/app/patient/privacy'), false);
  assert.match(shells, /href === "\/app\/patient\/profile" && path === "\/app\/patient\/privacy"/);
  assert.match(workflow, /patient-privacy-back-link/);
  assert.match(workflow, /href: "\/app\/patient\/profile"/);
});
test("F39 patient forms keep visible labels and instructions", () => {
  for (const id of ["booking-service-search", "booking-location", "booking-date", "booking-practitioner"]) {
    assert.ok(patient.includes(`for: "${id}"`), `missing label for ${id}`);
    assert.ok(patient.includes(`id: "${id}"`), `missing control ${id}`);
  }
  assert.match(patient, /patient-help-note/);
  assert.match(patient, /aria-live": "polite"/);
});

test("F39 visual layer covers all Patient Portal CURRENT surfaces and responsive collapse", () => {
  for (const selector of [
    ".patient-home-grid", ".patient-appointment-row", ".patient-booking-layout",
    ".patient-report-row", ".patient-report-detail", ".patient-profile-layout",
    ".patient-privacy-callout",
  ]) assert.ok(css.includes(selector), `missing ${selector}`);
  assert.match(css, /@media\(max-width:63\.99rem\)/);
  assert.match(css, /@media\(max-width:47\.99rem\)/);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(css), false, "F39 must keep semantic design tokens");
});

test("F39 icon additions stay local and cover the patient visual language", () => {
  for (const name of ["calendar-check", "phone", "heart-pulse", "download"]) {
    assert.ok(icons.includes(`"${name}"`) || icons.includes(`${name}:`), `missing local icon ${name}`);
  }
});
