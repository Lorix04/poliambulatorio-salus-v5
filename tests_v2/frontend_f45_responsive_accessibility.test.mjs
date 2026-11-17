import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { browserContract } from "./browser_contract_test.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F45 announces SPA route changes without turning the whole application into a live region", async () => {
  const [html, app] = await Promise.all([
    read("../frontend/v2/index.html"),
    read("../frontend/v2/js/app.mjs"),
  ]);
  assert.match(html, /id="route-status"[^>]+role="status"[^>]+aria-live="polite"[^>]+aria-atomic="true"/);
  assert.match(html, /id="app" aria-live="off"/);
  assert.match(app, /function announceRoute\(title\)/);
  assert.match(app, /status\.textContent = `Pagina \$\{title \|\| "Salus"\}`/);
  assert.match(app, /#main-content/);
});

test("F45 keeps interactive feedback and modal focus programmatic", async () => {
  await browserContract("F45.1");
});

test("F45 exposes scrollable tables to keyboard users while preserving table semantics", async () => {
  const components = await read("../frontend/v2/js/components.mjs");
  assert.match(components, /h\("th", \{ scope: "col"/);
  assert.match(components, /h\("td", \{ dataset: \{ label: column\.label \} \}/);
  assert.match(components, /className: "table-wrap", tabindex: "0"/);
});

test("F45 mobile staff navigation behaves as a modal off-canvas disclosure", async () => {
  const shells = await read("../frontend/v2/js/shells.mjs");
  assert.match(shells, /tabindex: "-1", hidden: true, "aria-label": "Chiudi navigazione"/);
  assert.match(shells, /sidebar\.setAttribute\("role", "dialog"\)/);
  assert.match(shells, /sidebar\.setAttribute\("aria-modal", "true"\)/);
  assert.match(shells, /header\.inert = open/);
  assert.match(shells, /contentColumn\.inert = open/);
  assert.match(shells, /skipLink\.inert = open/);
  assert.match(shells, /sidebar\.inert = media\.matches && !open/);
  assert.match(shells, /event\.key === "Escape"/);
  assert.match(shells, /event\.key === "Tab"/);
});

test("F45 visual foundations cover focus, reduced motion, forced colors and compact reflow", async () => {
  await browserContract("F45.2");
});

test("F45 mobile validation refinement preserves supported workflows while matching compact boards", async () => {
  await browserContract("F45.3");
});
