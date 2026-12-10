// C04.1 design polish: the bell on every Patient page (one shared unread count), F65 focus order on phones
// (header controls, then the page, then the bottom navigation), F64 safe-area insets (viewport-fit=cover).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const shells = read("../frontend/v2/js/shells.mjs");
const shell = shells.slice(shells.indexOf("export function patientShell("), shells.indexOf("function authStory("));

test("the bell is in the header of every Patient page", () => {
  assert.doesNotMatch(shell, /isHome && store\.hasCapability\("notification\.read"\)/);
  assert.match(shell, /store\.hasCapability\("notification\.read"\) \? notificationButton\(api, \{ allHref: "\/app\/patient\/notifications", showCount: true, signal \}\)/);
  const premium = read("../frontend/v2/styles/premium.css");
  assert.match(premium, /\.patient-header \.notification-trigger \{/);
  assert.doesNotMatch(premium, /\.patient-header--home \.notification-trigger/);
});

test("F65: on phones the bottom navigation follows the page in the DOM; on desktop it stays in the header", () => {
  assert.match(shell, /const compactNav = window\.matchMedia\("\(max-width: 63\.99rem\)"\);/);
  assert.match(shell, /contentColumn\.after\(nav\)/);
  assert.match(shell, /brandNode\.after\(nav\)/);
  assert.doesNotMatch(read("../frontend/v2/styles/premium.css"), /\.patient-header--home \.patient-nav/);
});

test("F64: the viewport extends under the notch so the safe-area insets apply", () => {
  assert.match(read("../frontend/v2/index.html"), /<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">/);
});
