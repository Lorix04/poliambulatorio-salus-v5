// C04.1 UI/UX review UX-1 (screenshots prenota_390 / prenota_320, rc5): on phones the booking form actions are a sticky
// two-column bar (auto + 1fr) designed for «Annulla» + «Mostra disponibilità». The C04.1 «Trova la prima disponibilità»
// button became a third item in the narrow auto column and broke mid-word (one character wide at 320 px).
// First fix (rc6-rc8): a full-width first row inside the sticky bar. The bar then grew to two rows (120 px) and, at the
// initial scroll position, covered the «Preferenza professionista» summary at 390/375 px (axe target-size, partially
// obscured: K81, K90; independent review F-2). Final fix: the first-availability action leaves the sticky bar and sits in
// the form flow just before it, so the bar is again the one-row «Annulla» + «Mostra disponibilità» of C04.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8").replace(/\r\n/g, "\n");
const css = read("../frontend/v2/styles/mobile-workflows.css");
const pages = read("../frontend/v2/js/patient-pages.mjs");
const start = css.indexOf("@media (max-width: 47.99rem) {");
const mobile = css.slice(start, css.indexOf("\n@media", start + 10));

test("the first-availability action is not inside the sticky booking actions bar", () => {
  const actions = pages.match(/h\("div", \{ className: "form-actions patient-booking-form__actions"[^\n]*/);
  assert.ok(actions, "booking actions bar not found");
  assert.doesNotMatch(actions[0], /firstButton/);
  assert.match(pages, /firstButton,\n\s*h\("div", \{ className: "form-actions patient-booking-form__actions"/,
    "the first-availability action should come right before the actions bar");
});

test("the sticky bar keeps only «Annulla» + «Mostra disponibilità» on one row (no extra mobile row rule)", () => {
  assert.ok(start >= 0 && mobile.length > 1000, "mobile block not found");
  assert.doesNotMatch(mobile, /\.patient-booking-form__actions \.patient-first-button/);
  assert.match(mobile, /\.patient-book-page \.patient-booking-form__actions,\n\s+\.patient-book-page \.patient-confirmation-card__actions \{[^}]*grid-template-columns: auto minmax\(0, 1fr\);/);
});

test("C04.2 review L06 item 9: in the form flow the first-availability action stays a full-width, centred button", () => {
  const pagesCss = read("../frontend/v2/styles/pages.css");
  assert.match(pagesCss, /\.patient-booking-form>\.patient-first-button\{width:100%;justify-content:center\}/);
});
