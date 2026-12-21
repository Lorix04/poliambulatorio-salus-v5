// C11-QA phase 5: one variant per recurring component (REGOLE_DESIGN §2–§4), measured before and after
// (artifacts/Mockup/coerenza/VARIANTI_PRIMA.md, VARIANTI_DOPO.md).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { emptyState } from "../frontend/v2/js/components.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const css = read("../frontend/v2/styles/coherence.css");

test("the coherence layer is the last stylesheet of the bundle", () => {
  const imports = [...read("../frontend/v2/identity.css").matchAll(/@import url\("([^"]+)"\)/g)].map((match) => match[1]);
  assert.equal(imports.at(-1), "/styles/coherence.css");
});

test("REGOLE §2: buttons and fields 10 px and at least 44 px, cards 14 px without shadow, titles 28/20 px and 18 px", () => {
  assert.match(css, /\.button, \.nurse-button, \.icon-button[^{]*\{\s*border-radius: 10px;\s*min-height: 44px;/);
  assert.match(css, /:is\(\.button, \.nurse-button, \.admin-clear-filters, \.gov-reset\) \{\s*font-family: var\(--font\);\s*font-size: \.875rem;\s*font-weight: 600;/);
  assert.match(css, /select, textarea\) \{\s*border-radius: 10px;/);
  assert.match(css, /\.card, \.nurse-card, \.admin-card\) \{\s*border-radius: 14px;\s*border: 1px solid var\(--salus-border\);\s*box-shadow: none;/);
  assert.match(css, /--salus-page-title-size: 1\.75rem; --salus-page-title-size-mobile: 1\.25rem; --salus-section-title-size: 1\.125rem;/);
  assert.doesNotMatch(css.replaceAll(":not(#c11-coherence)", ""), /!important|#[0-9a-fA-F]{3,8}\b/, "tokens only, no !important");
});

test("REGOLE §3: no left line on alerts, notes, cards, the selected slot or the active sidebar entry", () => {
  assert.match(css, /\.alert, \.notification-item, \.metadata-item, \.nurse-review-note, \.auth-card, \.auth-card--staff\) \{\s*border-left-width: 1px;/);
  assert.match(css, /\.reception-slot-row\.is-selected \{ box-shadow: none; \}/);
  assert.match(css, /\.sidebar \.nav-link\[aria-current=page\] \{\s*box-shadow: none;/);
});

test("REGOLE §3/§4.12: an empty state never shows the empty-circle icon; it takes an icon of meaning", () => {
  const components = read("../frontend/v2/js/components.mjs");
  assert.doesNotMatch(components.slice(components.indexOf("export function emptyState"), components.indexOf("export function serviceError")), /icon\("circle"\)/);
  assert.match(components, /export function emptyState\(title, message, action, iconName = "info"\)/);
  assert.match(read("../frontend/v2/js/workflow-pages.mjs"), /emptyState\("Nessuna disponibilità", "Scegli un’altra data\.", firstDayButton\(bookingDate\.value\), "calendar-x"\)/);
  assert.equal(typeof emptyState, "function");
});

test("REGOLE §2 residuals of the after-measure: pills are 999 px, notification tabs reach 44 px on the phone", () => {
  assert.match(css, /:is\(\.admin-role-pill, \.gov-info__badge\) \{ border-radius: 999px; \}/);
  assert.match(css, /@media \(max-width: 47\.99rem\) \{[^@]*\.reception-notification-tab \{ min-height: 44px; \}/);
});

test("one field text weight (REGOLE §2 testo Geist 400/500) and one staff sidebar entry shape in every role", () => {
  assert.match(css, /select, textarea\) \{\s*border-radius: 10px;\s*font-size: \.9375rem;\s*font-weight: 500;/);
  assert.match(css, /\.sidebar \.nav-link \{ border-radius: 10px; font-size: \.9375rem; font-weight: 500; \}/);
});

test("independent review F6/F13/F15: phone fields stay 16 px, the auth side panel keeps its title, Administration keeps its selected tokens", () => {
  assert.match(css, /@media \(max-width: 47\.99rem\) \{[^@]*input:not\([^)]*\)[^{]*select, textarea\) \{ font-size: 1rem; \}/);
  assert.match(css, /:root:not\(#c11-coherence\) main h2:not\(\.auth-companion h2\) \{/);
  assert.match(css, /\.administration-shell \.sidebar \.nav-link\[aria-current=page\] \{ background: var\(--salus-admin-navigation-selected-surface\); color: var\(--salus-admin-navigation-selected-text\); \}/);
});
