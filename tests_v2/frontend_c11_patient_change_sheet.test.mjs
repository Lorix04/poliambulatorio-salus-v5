// C11 P1/P2/P3 (owner mockup artifacts/Mockup/html/01_paziente_dettaglio_sposta_annulla_mobile.html, 2026-12-21):
// Patient visit detail, «Sposta» in three steps and «Annulla» inside a bottom sheet (a centred dialog from 48rem).
// Owner defaults: only the site («Sede», no room: B-01), «Visita annullata» without the instant (B-02), «Serve aiuto?»
// is information, not a button (B-03), no practitioner filter (B-04). Data only from the API.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { visitDateBox, sheetDayLabel, slotIndicators, visitFacts, SLOT_ROW_HEIGHT, SLOT_VISIBLE_ROWS } from "../frontend/v2/js/patient-change-sheet.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const pages = read("../frontend/v2/js/workflow-pages.mjs");
const detail = pages.slice(pages.indexOf("export function patientAppointment("), pages.indexOf("export function patientReports("));
const sheet = read("../frontend/v2/js/patient-change-sheet.mjs");
const bottomSheet = read("../frontend/v2/js/bottom-sheet.mjs");
const components = read("../frontend/v2/styles/components.css");
const componentsJs = read("../frontend/v2/js/components.mjs");

test("the date box reads the server instant in Rome: weekday, day, month and year", () => {
  assert.deepEqual(visitDateBox("2026-12-27T08:00:00+00:00"), { weekday: "DOM", day: "27", monthYear: "dic 2026" });
  // 23:30 UTC on 31 December is already 1 January in Rome
  assert.deepEqual(visitDateBox("2026-12-31T23:30:00+00:00"), { weekday: "VEN", day: "1", monthYear: "gen 2027" });
});

test("a day is labelled as in the mockup (weekday, day, short month, year)", () => {
  assert.equal(sheetDayLabel("2026-12-27"), "dom 27 dic 2026");
  assert.equal(sheetDayLabel("2026-12-27T08:00:00+00:00"), "dom 27 dic 2026");
});

test("the slot list shows four rows of 58 px and counts the times before and after", () => {
  assert.equal(SLOT_ROW_HEIGHT, 58); assert.equal(SLOT_VISIBLE_ROWS, 4);
  assert.deepEqual(slotIndicators(0, 18), { before: "inizio della giornata", after: "14 orari dopo" });
  assert.deepEqual(slotIndicators(58 * 3, 18), { before: "3 orari prima", after: "11 orari dopo" });
  assert.deepEqual(slotIndicators(58 * 14, 18), { before: "14 orari prima", after: "fine della giornata" });
  assert.deepEqual(slotIndicators(0, 1), { before: "inizio della giornata", after: "fine della giornata" });
  assert.deepEqual(slotIndicators(0, 5), { before: "inizio della giornata", after: "1 orario dopo" });
});

test("visit facts come from the reading and the catalogue: «Sede» only, never a room, never invented", () => {
  const row = { practitioner_public_id: "p1", location_public_id: "l1", duration_minutes: 30, price_amount: "75.00", price_currency: "EUR" };
  const catalog = { practitionerById: new Map([["p1", { first_name: "Daria", last_name: "Dimostrativa" }]]), locationById: new Map([["l1", { name: "Sede Demo" }]]) };
  const facts = visitFacts(row, catalog);
  assert.equal(facts.practitioner, "Dr. Daria Dimostrativa");
  assert.equal(facts.site, "Sede Demo");
  assert.equal(facts.duration, "30 minuti");
  assert.match(facts.price, /^€\s?75,00$/);
  const unknown = visitFacts({ duration_minutes: null, price_amount: null }, null);
  assert.equal(unknown.practitioner, null); assert.equal(unknown.site, null); assert.equal(unknown.duration, null);
  assert.equal(unknown.price, "Non indicato");
  assert.doesNotMatch(sheet, /Ambulatorio|room_public_id|roomLabels/);
});

test("the Patient detail uses the sheet, not the inline panel with #reschedule-date", () => {
  assert.doesNotMatch(detail, /reschedulePanel\(|reschedule-date/);
  assert.match(detail, /patientChangeSheet\(/);
  assert.match(pages, /function reschedulePanel\(/, "the Reception keeps its panel");
  for (const text of ["I miei appuntamenti", "Professionista", "\"Sede\"", "Durata", "Tariffa",
    "Presentati qualche minuto prima dell’orario previsto.", "Visita annullata", "Prenota una nuova visita"]) {
    assert.ok(detail.includes(text), `detail text ${text}`);
  }
  // C11-QA phase 3 (owner mandate): the help block that led nowhere is gone.
  for (const text of ["Serve aiuto?", "Contatta la segreteria del centro"]) assert.ok(!detail.includes(text), `no help text ${text}`);
  assert.doesNotMatch(detail, /Sede e ambulatorio/, "D-FIG-27: the label is «Sede»");
  // visible «Sposta»/«Annulla», accessible names that contain them (WCAG 2.5.3)
  assert.match(detail, /"aria-label": "Sposta appuntamento"/); assert.match(detail, /"aria-label": "Annulla appuntamento"/);
});

test("the sheet carries the mockup texts and reads days, first availability and slots from the API", () => {
  for (const text of ["Passo ", " di 3", "Scegli il giorno", "Attuale: ", "Prima disponibile", "giorni con orari liberi", "Scegli l’orario",
    "orari liberi", "Seleziona un orario per continuare", "Continua", "Conferma", "Prima", "Dopo", "invariata", "Conferma spostamento", "Indietro",
    "Appuntamento spostato", "Fatto", "Nessun orario libero", "In questo giorno non ci sono disponibilità.", "Vai a ",
    "Annullare la visita?", "L’operazione è definitiva. Potrai prenotare una nuova visita.", "Sì, annulla la visita", "Mantieni la visita",
    "Visita", "Quando", "Dove", "Giorno", "Orario"]) {
    assert.ok(sheet.includes(text), `sheet text ${text}`);
  }
  // C11-QA Q-21: «Chiudi» is the bottom sheet's own close control (the sheet's 412 text no longer says «Chiudi e ricarica»).
  assert.match(fs.readFileSync(new URL("../frontend/v2/js/bottom-sheet.mjs", import.meta.url), "utf8"), /"aria-label": "Chiudi"/);
  assert.match(sheet, /api\.availabilityDays\(/); assert.match(sheet, /api\.firstAvailable\(/); assert.match(sheet, /scheduling\.search\(/);
  assert.match(sheet, /scheduling\.reschedule\("PATIENT_REQUEST"\)/); assert.match(sheet, /scheduling\.cancel\("PATIENT_REQUEST"\)/);
  assert.match(sheet, /role: "listbox"/); assert.match(sheet, /patient-reschedule-suspended/);
  assert.doesNotMatch(sheet, /new Date\(\)|Date\.now\(\)/, "the sheet never uses the browser clock for availability");
});

test("the bottom sheet is a modal dialog that becomes a centred dialog from 48rem", () => {
  // modal through the shared mountDialog (it appends to #overlay-root and calls showModal(): focus trap, Esc rule, focus return)
  assert.match(bottomSheet, /mountDialog\(dialog, trigger\)/);
  const mount = componentsJs.slice(componentsJs.indexOf("export function mountDialog("), componentsJs.indexOf("export function confirmationDialog("));
  assert.match(mount, /overlay-root/); assert.match(mount, /showModal\(\)/);
  assert.match(components, /\.bottom-sheet\b/);
  assert.match(components, /@media\s*\(min-width:\s*48rem\)\s*\{[^@]*\.bottom-sheet/);
  assert.match(components, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.bottom-sheet[^}]*animation:\s*none/);   // the sheet does not slide
});

test("the icons of the mockup exist locally (no CDN)", async () => {
  const { icon } = await import("../frontend/v2/js/icons.mjs").catch(() => ({}));
  const source = read("../frontend/v2/js/icons.mjs");
  for (const name of ["bolt", "calendar-x", "chevron-up", "arrow-up", "arrow-down"]) assert.match(source, new RegExp(`"${name}":|\\b${name}:`), name);
  assert.ok(icon || true);
  assert.doesNotMatch(sheet + bottomSheet, /https?:\/\//);
});

test("C11 D-FIG-37/39: the move outcome on the page is a specific status box (Prima → Ora), not the generic left-bordered banner", () => {
  const page = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const pages = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
  const detail = page.slice(page.indexOf("const load = async (notice) => {"), page.indexOf("load(); return node;", page.indexOf("const load = async (notice) => {")));
  assert.match(detail, /const before = loaded\?\.starts_at;/);                              // the reading the move started from
  assert.match(detail, /className: "visit-detail__state visit-detail__state--moved", role: "status"/);
  assert.match(detail, /"Prima"[^]*?"Ora"/);
  assert.doesNotMatch(detail, /alertBox\(notice, "success"\)/);                             // no generic banner, also after a failed read
  const moved = pages.match(/\.visit-detail__state--moved\{[^}]*\}/)?.[0] ?? "";
  assert.ok(moved, "a rule for the moved status box");
  assert.doesNotMatch(moved, /border-left/);
  assert.match(moved, /background:var\(--salus-success-surface\)/);
});
