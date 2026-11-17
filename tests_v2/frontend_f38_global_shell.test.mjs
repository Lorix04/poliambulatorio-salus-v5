import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../frontend/v2/styles/shells.css", import.meta.url), "utf8");
const components = fs.readFileSync(new URL("../frontend/v2/styles/components.css", import.meta.url), "utf8");
const icons = fs.readFileSync(new URL("../frontend/v2/js/icons.mjs", import.meta.url), "utf8");
const app = fs.readFileSync(new URL("../frontend/v2/js/app.mjs", import.meta.url), "utf8");

test("F38 defines the canonical patient navigation and fixes the missing PATIENT_NAV symbol", () => {
  assert.match(shells, /const PATIENT_NAV = Object\.freeze\(\[/);
  for (const route of ["/app/patient/home", "/app/patient/appointments", "/app/patient/reports", "/app/patient/profile"]) {
    assert.ok(shells.includes(route), `missing patient route ${route}`);
  }
  const navBlock = shells.match(/const PATIENT_NAV = Object\.freeze\(\[[\s\S]*?\]\);/)?.[0] || "";
  assert.equal(navBlock.includes('/app/patient/privacy'), false, "privacy must not be a primary patient destination");
  assert.match(shells, /aria-label": "Portale Paziente"/);
});

test("F38 keeps role context passive and exposes no role switch, settings or invented password-change action", () => {
  const forbidden = ["Cambia ruolo", "switchRole", "role-switch", "Impostazioni", "Cambia password"];
  for (const token of forbidden) assert.equal(shells.includes(token), false, `forbidden shell action: ${token}`);
  assert.match(shells, /text: "Esci"/);
  assert.match(shells, /role_display_name/);
});

test("F38 notification drawer uses real notification data and only supported actions", () => {
  assert.match(shells, /row\.title/);
  assert.match(shells, /row\.message/);
  assert.match(shells, /row\.created_at/);
  assert.match(shells, /markNotificationRead/);
  assert.match(shells, /text: "Segna come letta"/);
  assert.match(shells, /text: "Vedi tutte"/);
  // F49: without a bulk API, the control must use individual conditional writes.
  assert.match(shells, /Segna tutte come lette/);
  assert.match(shells, /state: "UNREAD", page: 1, page_size: 100/);
  assert.match(shells, /markNotificationRead\(item\.public_id/);
});

test("F38 shell landmarks include labelled navigation, main content and persistent footer", () => {
  assert.match(shells, /h\("nav", \{ "aria-label": isAdmin \? "Administration" : "Area staff" \}/);
  assert.match(shells, /className: "patient-nav", "aria-label": "Portale Paziente"/);
  assert.match(shells, /h\("footer", \{ className: `app-footer/);
  assert.match(styles, /\.app-content-column/);
  assert.match(styles, /\.patient-content-column/);
  assert.match(styles, /\.app-footer/);
});

test("F38 responsive shell uses off-canvas staff navigation and a true viewport-fixed patient bottom navigation", () => {
  assert.match(styles, /\.sidebar\[data-open=true\]/);
  assert.match(styles, /\.sidebar-backdrop:not\(\[hidden\]\)/);
  assert.match(styles, /\.patient-nav\{position:fixed/);
  assert.match(styles, /grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(styles, /\.patient-nav \.nav-link>\.icon\{display:block/);
  assert.match(styles, /\.patient-header\{grid-template-columns:1fr auto;height:4\.25rem;backdrop-filter:none/);
  assert.match(styles, /\.app-header\{height:4\.25rem;backdrop-filter:none/);
});

test("F38 account popup follows disclosure semantics instead of claiming an ARIA menu", () => {
  assert.match(shells, /"aria-expanded": "false"/);
  assert.match(shells, /"aria-controls": id/);
  assert.equal(shells.includes('"aria-haspopup": "true"'), false);
});

test("F38 shared account and notification surfaces are locally styled and icon-backed", () => {
  for (const className of [".account-menu__popover", ".account-menu__identity", ".notification-drawer", ".notification-item__dot", ".notification-item__icon"]) {
    assert.ok(components.includes(className), `missing ${className}`);
  }
  for (const iconName of ["log-out", "map-pin", "circle-help"]) {
    assert.ok(icons.includes(`\"${iconName}\"`), `missing icon ${iconName}`);
  }
});

test("F38 patient header uses compact identity copy while preserving full account identity", () => {
  assert.match(shells, /compactHeaderName = false/);
  assert.match(shells, /compactHeaderName: true/);
  assert.match(shells, /triggerName = compactHeaderName/);
});

test("F38 patient footer follows the CURRENT Patient Portal shell copy and no production harness is shipped", () => {
  assert.match(shells, /Un’organizzazione più sana, insieme\./);
  assert.equal(fs.existsSync(new URL("../frontend/v2/f38-harness.html", import.meta.url)), false);
});

test("F38 patient shell receives the route AbortSignal so account-menu document listeners are cleaned up", () => {
  assert.match(app, /patientShell\(\{ session, store, api: routeApi, signal, path: location\.pathname, logout, content \}\)/);
});
