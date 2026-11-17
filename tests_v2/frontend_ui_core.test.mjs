import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { landingPath, matchRoute, ROUTES } from "../frontend/v2/js/router.mjs";
import { createSchedulingController } from "../frontend/v2/js/scheduling-appointments.mjs";

test("router resolves deep links and keeps route parameters internal", () => {
  assert.deepEqual(matchRoute("/app/reception/patients/patient-1"), {
    pattern: "/app/reception/patients/:id", name: "reception-patient-detail",
    role: "RECEPTION", params: { id: "patient-1" },
  });
  assert.equal(matchRoute("/app/patient/reports/report-1").name, "patient-report");
  assert.equal(matchRoute("/unknown"), null);
});

test("post-login landing is derived from the single server role", () => {
  const session = (role) => ({ active_role: { role_code: role } });
  assert.equal(landingPath(session("PATIENT")), "/app/patient/home");
  assert.equal(landingPath(session("RECEPTION")), "/app/reception/today");
  assert.equal(landingPath(session("SYSADMIN")), "/administration/users");
  assert.equal(landingPath(session("DOCTOR")), "/app/doctor/today");
  assert.equal(landingPath(session("NURSE")), "/app/nurse/today");
  assert.equal(landingPath(session("AUDITOR")), "/app/auditor/audit");
  assert.equal(landingPath(session("HEALTH_MANAGER")), "/app/manager/organization");
});

test("F31 route catalog covers authentication, Reception and Patient Portal", () => {
  const paths = new Set(ROUTES.map(([path]) => path));
  for (const path of [
    "/patient/login", "/staff/login", "/administration/login",
    "/app/reception/today", "/app/reception/agenda", "/app/reception/patients",
    "/app/reception/book", "/app/patient/home", "/app/patient/appointments",
    "/app/patient/book", "/app/patient/reports", "/app/patient/profile", "/app/patient/privacy",
  ]) assert.equal(paths.has(path), true, `missing ${path}`);
});

test("booking retry reuses the same idempotency key until commit", async () => {
  const keys = [];
  let attempt = 0;
  const controller = createSchedulingController({ api: {
    createAppointment: async (_body, key) => {
      keys.push(key); attempt += 1;
      if (attempt === 1) throw new Error("temporary failure");
      return { payload: { data: { public_id: "a1" } }, headers: { get: () => '"appointment:a1:1"' } };
    },
  } });
  controller.selectSlot({ healthcare_service_public_id: "s", location_public_id: "l", practitioner_public_id: "p", starts_at: "2026-09-21T08:00:00Z", slot_id: "a".repeat(64) });
  await assert.rejects(controller.book());
  await controller.book();
  assert.equal(keys.length, 2);
  assert.equal(keys[0], keys[1]);
});

test("design tokens and accessibility foundations are versioned without forbidden visual effects", async () => {
  const [tokens, base, shells, html, app] = await Promise.all([
    readFile(new URL("../frontend/v2/styles/tokens.css", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/styles/base.css", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/styles/shells.css", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/index.html", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8"),
  ]);
  for (const color of ["#126b5b", "#0b5146", "#e8f4f1", "#f5f7f7", "#dde5e3", "#162521", "#b42318"]) assert.match(tokens, new RegExp(color));
  for (const token of ["--salus-primary-strong", "--salus-primary-surface", "--salus-page-bg", "--salus-text-secondary", "--control-height"]) assert.match(tokens, new RegExp(token));
  assert.match(html, /class="skip-link"/);
  assert.match(base, /:focus-visible/);
  assert.match(shells, /max-width:63\.99rem/);
  assert.doesNotMatch(tokens + base + shells, /gradient|glass|neon/i);
  assert.doesNotMatch(app + html, /Cambia ruolo|role-switch|role-picker/);
});

test("shells expose passive role, off-canvas and keyboard-close overlays", async () => {
  const [shells, components, pages] = await Promise.all([
    readFile(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/js/components.mjs", import.meta.url), "utf8"),
    readFile(new URL("../frontend/v2/js/reception-pages.mjs", import.meta.url), "utf8"),
  ]);
  assert.match(shells, /role_display_name/);
  assert.match(shells, /aria-expanded/);
  assert.match(shells, /event\.key === "Escape"/);
  assert.match(shells, /notificationButton/);
  assert.match(components, /error-summary/);
  assert.match(components, /showModal/);
  assert.doesNotMatch(shells + pages, /Cambia ruolo|role-picker|role-switch/);
  assert.doesNotMatch(pages, /\(UUID\)|ETag|request.?id|JSON\.stringify/i);
});
