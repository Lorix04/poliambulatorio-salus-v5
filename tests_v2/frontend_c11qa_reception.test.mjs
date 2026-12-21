// C11-QA (collaudo realistico): Reception findings fixed in the frontend.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { greeting, sameIdentityRows } from "../frontend/v2/js/reception-logic.mjs";
import { patientGreeting } from "../frontend/v2/js/patient-logic.mjs";
// The page modules are imported too, so a syntax slip in an edited page fails here, not only in the browser contracts.
import "../frontend/v2/js/workflow-pages.mjs";
import "../frontend/v2/js/reception-pages.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const receptionPages = read("../frontend/v2/js/reception-pages.mjs");
const workflow = read("../frontend/v2/js/workflow-pages.mjs");
const slice = (source, from, to) => { const start = source.indexOf(from); assert.notEqual(start, -1, `missing ${from}`); const end = source.indexOf(to, start + from.length); return source.slice(start, end === -1 ? source.length : end); };

const row = (id, first, last, dob) => ({ public_id: id, patient: { first_name: first, last_name: last, date_of_birth: dob } });

test("Q-03: today's rows whose patients share name and date of birth are marked, others are not", () => {
  const rows = [
    row("a", "Luca", "Bianchi", "1975-11-30"), row("b", "luca ", "BIANCHI", "1975-11-30"),
    row("c", "Maria", "Rossi", "1980-03-12"), row("d", "Maria", "Rossi", "1992-07-04"), row("e", "Anna", "Verdi", "1990-01-01"),
  ];
  assert.deepEqual([...sameIdentityRows(rows)].sort(), ["a", "b"]);
  assert.equal(sameIdentityRows([row("x", "", "", null), row("y", "", "", null)]).size, 0);
});

test("Q-03: the today table warns on look-alike rows and the check-in dialog shows the masked fiscal code", () => {
  const table = slice(receptionPages, "function receptionAppointmentTable", "export function receptionToday");
  assert.match(table, /sameIdentityRows\(rows\)/);
  assert.match(table, /reception-homonym/);
  assert.match(table, /verifica il codice fiscale/);
  const summary = slice(workflow, "const visitSummary =", "\n");
  assert.match(summary, /staffPatientIdentity\(patient\)/, "the check-in dialog must show the masked fiscal code to tell homonyms apart");
});

const patientPages = read("../frontend/v2/js/patient-pages.mjs");

test("Q-02: Reception screens never show the practitioner's registration scheme code (e.g. ORDINE-MEDICI)", () => {
  assert.doesNotMatch(receptionPages, /registration_scheme/);
  assert.doesNotMatch(workflow, /registration_scheme/);
});

test("Q-04: the today table names the site of each visit, as the agenda does", () => {
  const table = slice(receptionPages, "function receptionAppointmentTable", "export function receptionToday");
  assert.match(table, /catalog\?\.locations\?\.find\(\(location\) => location\.public_id === row\.location_public_id\)/);
});

test("Q-05: after «Cerca disponibilità» (and «Scegli un altro orario», which resubmits) focus moves to the results heading", () => {
  const submit = slice(workflow, "const resetBooking = () => {", "body.replaceChildren(stepper, bookingLayout, slots, review);");
  assert.match(submit, /focusResults\(\)/);
  assert.match(workflow, /const focusResults = \(\) => \{ const heading = slots\.querySelector\("h2"\); if \(heading\) \{ heading\.tabIndex = -1; heading\.focus\(\{ preventScroll: true \}\); \} \};/);
});

test("Q-08: «Continua» without a chosen time explains why instead of showing an empty bar", () => {
  const card = slice(workflow, "const resultCard =", "\n");
  assert.doesNotMatch(card, /else selectedBar\.hidden = false/);
  assert.match(card, /selectedBar, continueHint, /);
  assert.match(card, /else \{ continueHint\.hidden = false; continueHint\.focus\(\); \}/);
  assert.match(workflow, /const continueHint = h\("p", \{ className: "field__error", role: "alert", tabindex: "-1", hidden: true, text: "Scegli un orario dall’elenco per continuare\." \}\);/);
});

test("Q-10: after a confirmed booking the page title, path and step say so (Reception and Patient)", () => {
  const confirm = slice(workflow, "const appointment = await scheduling.book(chosenPatient.public_id);", "} catch (error) {");
  // The page leaves «Conferma…»; the one heading «Prenotazione confermata» is the success card's h2 (the h1 returns to the
  // page name: the browser contracts phase5/mobile found two headings with the same text, REGOLE §3).
  assert.match(confirm, /setPageCopy\("Nuova prenotazione", "La visita è stata registrata in agenda\.", "Agenda"\)/);
  assert.doesNotMatch(confirm, /setPageCopy\("Prenotazione confermata"/);
  assert.match(confirm, /setStep\(5\)/);
  const patient = slice(patientPages, "const appointment = await scheduling.book();", "} catch (error) {");
  assert.match(patient, /heroTitle\.textContent = "Prenota una visita"/);
  assert.doesNotMatch(patient, /heroTitle\.textContent = "Prenotazione confermata"/);
});

test("Q-07: the date strip marks the days with free times and an empty day offers the first available day", () => {
  const strip = slice(workflow, "const markStrip = async () => {", "\n");
  assert.match(strip, /api\.availabilityDays\(\{ \.\.\.filters\(dates\[0\]\), date_to: dates\.at\(-1\) \}\)/);
  assert.match(strip, /date-picker__dot/);
  assert.match(slice(workflow, "const buildTabs = () => {", "\n"), /markStrip\(\);/);
  const rows = slice(workflow, "const renderSlotRows = (rows) => {", "const choices");
  assert.match(rows, /firstDayButton\(bookingDate\.value\)/);
  assert.match(slice(workflow, "const firstDayButton = (from) =>", "const renderSlotRows"), /Vai al primo giorno disponibile/);
  assert.match(workflow, /api\.firstAvailable\(\{ \.\.\.filters\(from\), date_to: addCivilDays\(from, 59\) \}\)/);
  const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
  assert.match(css, /\.reception-date-tab\{position:relative\}/);
});

test("Q-27: the check-in outcome does not assume the patient's gender", () => {
  assert.doesNotMatch(workflow, /registrat[oa] come presente/);   // review F9: also the status box of the visit detail
  assert.match(workflow, /report\("Check-in registrato", `\$\{patientName\}: presenza registrata\. La visita è ora disponibile nel flusso assistenziale previsto\.`\)/);
});

test("Q-22: a cancelled visit does not tell the patient to arrive early", () => {
  assert.match(workflow, /const tip = cancelled \? null : row\.status === "CHECKED_IN"/);
});

test("Q-01: from 900 to 1280 px the Oggi rail goes below the queue, as on the Agenda page, so the Azioni column is not clipped", () => {
  const premium = fs.readFileSync(new URL("../frontend/v2/styles/premium.css", import.meta.url), "utf8");
  const block = premium.slice(premium.indexOf("@media (min-width: 56.251rem) and (max-width: 80rem)"));
  assert.match(block.slice(0, block.indexOf("\n}") + 2), /\.reception-dashboard__grid \{ grid-template-columns: minmax\(0, 1fr\); \}/);
  assert.match(block.slice(0, block.indexOf("\n}") + 2), /\.reception-dashboard__rail \{ grid-template-columns: repeat\(2, minmax\(0, 1fr\)\); \}/);
});

test("Q-26: Reception and the patient portal greet the same way at the same hour (night before 05:00 is «Buonasera»)", () => {
  for (const iso of ["2026-12-21T01:30:00Z", "2026-12-21T03:59:00Z", "2026-12-21T04:00:00Z", "2026-12-21T09:00:00Z", "2026-12-21T14:00:00Z", "2026-12-21T20:00:00Z"]) {
    assert.equal(greeting(Date.parse(iso), "Giulia Ferri").split(",")[0], patientGreeting(Date.parse(iso), "Maria").split(",")[0], iso);
  }
  assert.equal(greeting(Date.parse("2026-12-21T01:30:00Z"), "Giulia Ferri"), "Buonasera, Giulia");
});
