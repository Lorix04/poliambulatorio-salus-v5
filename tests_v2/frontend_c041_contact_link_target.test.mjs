// C04.1 reviews UX-2 / A11Y-3 (WCAG 2.5.8): on the wide booking layout the «Vai ai contatti» link of the help card is a
// stand-alone control (not a link inside a sentence) at .72rem with no minimum height, so its target is under 24 CSS px.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");

test("the help-card contacts link keeps a 24 px minimum target on the wide layout", () => {
  const rule = css.match(/\.patient-booking-help__contact \.patient-inline-link\{([^}]*)\}/);
  assert.ok(rule, "help-card link rule not found");
  assert.match(rule[1], /min-height:1\.5rem/);
});
