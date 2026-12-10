// C04 D7 (C04-F21): the Patient reaches a full notifications page (search, state filter, order, pagination) from the
// Home bell («Vedi tutte»); every row opens its own appointment or report. The bell stays on Home (F39 approved design).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { notificationTarget } from "../frontend/v2/js/audit-notifications.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");

test("a notification opens the resource of the role that reads it", () => {
  const row = (resource_type) => ({ resource_type, resource_public_id: "r1" });
  assert.equal(notificationTarget(row("Appointment"), "PATIENT"), "/app/patient/appointments/r1");
  assert.equal(notificationTarget(row("Report"), "PATIENT"), "/app/patient/reports/r1");
  assert.equal(notificationTarget(row("Patient"), "PATIENT"), null);
  assert.equal(notificationTarget(row("Appointment"), "RECEPTION"), "/app/reception/appointments/r1");
  assert.equal(notificationTarget(row("Patient"), "RECEPTION"), "/app/reception/patients/r1");
  assert.equal(notificationTarget(row("Report"), "RECEPTION"), null);
  assert.equal(notificationTarget(row("Appointment"), "DOCTOR"), null);
  assert.equal(notificationTarget({ resource_type: "Report", resource_public_id: null }, "PATIENT"), null);
});

test("the Patient notifications page exists and is reached from the Home bell", () => {
  assert.match(read("../frontend/v2/js/router.mjs"), /\["\/app\/patient\/notifications", "notifications", "PATIENT"\]/);
  const shells = read("../frontend/v2/js/shells.mjs");
  // C04.1: the bell is on every Patient page (was Home only)
  assert.match(shells, /store\.hasCapability\("notification\.read"\) \? notificationButton\(api, \{ allHref: "\/app\/patient\/notifications"/);
  const workflow = read("../frontend/v2/js/workflow-pages.mjs");
  assert.match(workflow, /patient-main patient-notifications-page/);
  assert.match(workflow, /notificationTarget\(row, role\)/);
  // a patient row without a destination shows no fake control
  assert.match(workflow, /openAction = target\s+\? h\("a"[\s\S]{0,200}: isReception \? h\("button"[^\n]*\n\s*: null;/);
});

test("C04-F42: after marking one or all notifications as read the result is said and focus does not fall to the page body", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const mutate = source.slice(source.indexOf("const mutate = async (operation, targetPage, bulk = false)"), source.indexOf("const load = async (requestedPage = 1)"));
  assert.match(mutate, /else feedback\.textContent = "Notifica segnata come letta\.";/);
  assert.match(mutate, /await load\(targetPage\);\s*\n\s*if \(!document\.activeElement \|\| document\.activeElement === document\.body\) results\.focus\(\);/);
});

test("C04-F46: marking one notification as read is an explicit, labelled action; read rows get no inert control", () => {
  const source = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  const start = source.indexOf("export function notificationsPage(");
  const page = source.slice(start, source.indexOf("\nexport function", start + 10));
  assert.equal(page.includes("⋮"), false);
  assert.equal(page.includes("reception-kebab-button"), false);
  // review R7: titles repeat («Disdetta dal portale» x2), so the time keeps every button name distinct
  assert.match(page, /const markRead = row\.state === "UNREAD"\s*\? h\("button", \{ className: "button button--quiet button--compact reception-notification__mark-read", type: "button", "aria-label": `Segna come letta: \$\{row\.title\}\$\{row\.created_at \? `, \$\{dateTime\(row\.created_at\)\}` : ""\}`/);
  assert.match(page, /icon\("check"\), h\("span", \{ text: "Segna come letta" \}\)\)\s*: null;/);
  const css = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
  assert.match(css, /\.reception-notification__actions\{flex-wrap:wrap\}/);
  assert.equal(css.includes("reception-kebab-button"), false);   // review R8: no dead rules for the removed control
});
