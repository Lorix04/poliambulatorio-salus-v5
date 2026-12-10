// C04.1 axe on rc7 (target-size, WCAG 2.5.8, prenota at 390/375): the «Preferenza professionista» disclosure was a
// text-height <summary> next to the taller mobile action bar (UX-1). It keeps a 24 px minimum target at every width.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");

test("the booking disclosure summary has a 24 px minimum target", () => {
  const rule = css.match(/\.patient-booking-advanced>summary\{([^}]*)\}/);
  assert.ok(rule, "summary rule not found");
  assert.match(rule[1], /min-height:1\.5rem/);
  assert.doesNotMatch(rule[1], /display:/);  // the native list-item display keeps the disclosure marker
});
