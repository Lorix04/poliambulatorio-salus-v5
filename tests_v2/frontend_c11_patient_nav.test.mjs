import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// C11: one Patient navigation on every Patient page (desktop and mobile). SALUS_NAV_SOURCES lets the same checks run on another
// copy of the sources (used once to watch them fail on the pre-change files).
const base = process.env.SALUS_NAV_SOURCES ? `${process.env.SALUS_NAV_SOURCES}/` : new URL("../frontend/v2/", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const read = (path) => readFileSync(process.env.SALUS_NAV_SOURCES ? `${base}${path.split("/").pop()}` : `${base}${path}`, "utf8");
const shellsCss = read("styles/shells.css");
const premiumCss = read("styles/premium.css");
const shellsJs = read("js/shells.mjs");
const allCss = shellsCss + premiumCss;

test("C11 nav: no page-specific variant of the Patient navigation", () => {
  assert.doesNotMatch(allCss, /patient-shell--(?:appointment-detail|home|profile)[^{,]*\.patient-nav/);
  assert.doesNotMatch(allCss, /patient-header--home[^{,]*\.patient-nav/);
  assert.doesNotMatch(shellsJs, /patient-nav--iconic/);
});

test("C11 nav: desktop item = 18 px icon + label, current item = 10 px pill in the primary tint without underline", () => {
  assert.match(shellsCss, /\.patient-nav \.nav-link>\.icon\{display:block;width:1\.125rem;height:1\.125rem\}/);
  assert.match(shellsCss, /\.patient-nav \.nav-link\{[^}]*border-radius:\.625rem[^}]*color:var\(--salus-secondary\)/);
  assert.match(shellsCss, /\.patient-nav \.nav-link:hover\{background:var\(--salus-nav-hover\)/);
  assert.match(shellsCss, /\.patient-nav \.nav-link\[aria-current=page\]\{background:var\(--salus-light\);color:var\(--salus-primary\);[^}]*box-shadow:none\}/);
  assert.match(shellsCss, /\.patient-nav\{display:flex;align-self:center\}/);              // centred, not stretched to the header edge
  assert.doesNotMatch(allCss, /\.patient-nav[^{]*aria-current[^{]*\{[^}]*box-shadow:\s*inset/); // no underline or top line anywhere
  // the bar does not move between pages: same weight for the current item, equal header sides on the 64-80rem band
  assert.match(shellsCss, /\.patient-nav \.nav-link\[aria-current=page\]\{(?![^}]*font-weight)[^}]*\}/);
  assert.match(shellsCss, /grid-template-columns: minmax\(0, 1fr\) auto minmax\(0, 1fr\);/);
  assert.match(premiumCss, /html:has\(\.patient-shell\) \{\s*scrollbar-gutter: stable;/);
});

test("C11 nav: the mobile bottom bar uses the same pill logic and keeps a forced-colors indicator", () => {
  assert.match(premiumCss, /\.patient-shell \.patient-nav \.nav-link \{[^}]*border-radius: \.625rem;/);
  assert.match(premiumCss, /\.patient-shell \.patient-nav \.nav-link\[aria-current="page"\] \{\s*background: var\(--salus-light\);\s*box-shadow: none;\s*color: var\(--salus-primary\);/);
  assert.match(premiumCss, /@media \(forced-colors: active\) \{\s*\.patient-nav \.nav-link\[aria-current="page"\] \{\s*outline: 2px solid Highlight;/);
});

test("C11 nav: «Prenota» belongs to «Appuntamenti»; «Notifiche» highlights no destination", () => {
  const current = shellsJs.slice(shellsJs.indexOf("function patientNavIsCurrent"), shellsJs.indexOf("function staffNavIsCurrent"));
  assert.match(current, /href === "\/app\/patient\/appointments" && path === "\/app\/patient\/book"/);
  assert.doesNotMatch(current, /notifications/);
});
