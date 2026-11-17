import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F41 Doctor primary navigation and routes match the clinical workspace", async () => {
  const [shells, router, app] = await Promise.all([
    read("../frontend/v2/js/shells.mjs"),
    read("../frontend/v2/js/router.mjs"),
    read("../frontend/v2/js/app.mjs"),
  ]);
  for (const label of ["Oggi", "Accessi", "Pazienti assegnati", "Referti", "Notifiche"]) assert.match(shells, new RegExp(label));
  assert.match(router, /\/app\/doctor\/accesses/);
  assert.match(router, /\/app\/doctor\/patients/);
  assert.match(app, /case "doctor-accesses"/);
  assert.match(app, /case "doctor-patients"/);
  assert.match(shells, /staffNavIsCurrent/);
});

test("F41 Doctor pages provide the approved worklist, encounter and clinical sections", async () => {
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  for (const fragment of [
    "doctorTodayPage", "doctorSafetyBanner", "doctorTabs", "Prossimi accessi",
    "Prossimo accesso", "Referti in bozza", "Allergia documentata", "Motivo della visita",
    "Ultimi parametri", "Problemi attivi", "Parametri e osservazioni", "Problemi e allergie",
  ]) assert.match(pages, new RegExp(fragment));
  assert.match(pages, /api\.getDossier/);
  assert.match(pages, /api\.createObservation/);
  assert.match(pages, /api\.createClinicalAssertion/);
});

test("F41 report editor preserves draft/final/amend contracts without browser persistence", async () => {
  const pages = await read("../frontend/v2/js/doctor-pages.mjs");
  for (const fragment of ["Salva bozza", "Finalizza referto", "Versioni", "Documenti", "Crea correzione", "Storico versioni", "Integrità della documentazione"]) assert.match(pages, new RegExp(fragment));
  assert.match(pages, /api\.changeReport\(report\.public_id,\s*"amendments"/);
  assert.match(pages, /reportEditState/);
  assert.doesNotMatch(pages, /localStorage|sessionStorage|indexedDB/i);
});

test("F41 Doctor visual layer uses semantic tokens and responsive collapse", async () => {
  const [css, shellCss] = await Promise.all([
    read("../frontend/v2/styles/pages.css"),
    read("../frontend/v2/styles/shells.css"),
  ]);
  for (const selector of [".doctor-today-layout", ".doctor-safety", ".doctor-encounter-layout", ".doctor-two-column", ".doctor-report-layout", ".doctor-version-timeline"]) assert.ok(css.includes(selector), `missing ${selector}`);
  assert.match(css, /@media\(max-width:63\.99rem\)/);
  assert.match(css, /@media\(max-width:47\.99rem\)/);
  assert.ok(shellCss.includes(".staff-shell--doctor"));
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(css), false);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(shellCss), false);
});

test("F41 keeps Doctor specialization isolated from Nurse generic clinical pages", async () => {
  const clinical = await read("../frontend/v2/js/clinical-pages.mjs");
  assert.match(clinical, /if \(role === "DOCTOR"\) return doctorTodayPage/);
  assert.match(clinical, /if \(role === "DOCTOR"\) return doctorEncounterPage/);
  assert.match(clinical, /doctorReportDetailPage/);
});
