// C04.1 accessibility review A11Y-2, confirmed by axe on rc6 (label-content-name-mismatch, WCAG 2.5.3, booking step 2):
// the date tabs showed «08 dic / mar» but were named only «martedì 8 dicembre 2026». The accessible name now starts with the
// visible text and keeps the full date as visually hidden text.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");
const start = source.indexOf('className: `patient-slot-date-tab');
const tab = source.slice(start, source.indexOf("dateTabs.append", start) > 0 ? source.indexOf("));", start) + 3 : start + 600);

test("the date tab has no aria-label that hides its visible text", () => {
  assert.ok(start > 0, "date tab not found");
  assert.doesNotMatch(tab, /"aria-label": fullDate\.format\(date\)/);
});

test("the date tab keeps the full date for assistive technology after the visible text", () => {
  assert.match(tab, /h\("strong", \{ text: dayMonth \}\), h\("small", \{ text: weekday \}\), h\("span", \{ className: "sr-only", text: `, \$\{fullDate\.format\(date\)\}` \}\)/);
});
