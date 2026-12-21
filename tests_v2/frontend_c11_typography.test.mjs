// C11 D-FIG-23: one typography for the whole application, defined only by tokens
// (Geist for text, Manrope 700 for headings, no Inter / Segoe UI fallback).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";

const stylesDir = new URL("../frontend/v2/styles/", import.meta.url);
const read = (name) => readFile(new URL(name, stylesDir), "utf8");
const hand_written = async () =>
  (await readdir(stylesDir)).filter((name) => name.endsWith(".css") && !name.startsWith("tailwind."));

test("D-FIG-23 tokens define Geist for text and Manrope for headings", async () => {
  const tokens = await read("tokens.css");
  assert.match(tokens, /--font:\s*Geist,\s*ui-sans-serif,\s*system-ui,\s*sans-serif;/);
  assert.match(tokens, /--font-display:\s*Manrope,\s*var\(--font\);/);
  assert.match(tokens, /@font-face\s*\{[^}]*font-family:\s*Geist;[^}]*geist-sans\.woff2[^}]*font-weight:\s*100 900;/);
  assert.match(tokens, /@font-face\s*\{[^}]*font-family:\s*Manrope;[^}]*manrope-latin\.woff2[^}]*font-weight:\s*200 800;/);
});

test("D-FIG-23 no stylesheet names Inter or Segoe UI", async () => {
  for (const name of [...(await hand_written()), "tailwind.generated.css"]) {
    const css = await read(name);
    assert.doesNotMatch(css, /\bInter\b|Segoe UI/, name);
  }
});

test("D-FIG-23 fonts are chosen only through tokens outside tokens.css", async () => {
  for (const name of await hand_written()) {
    if (name === "tokens.css") continue;
    const css = await read(name);
    assert.doesNotMatch(css, /@font-face/, `${name} declares a font face`);
    assert.doesNotMatch(css, /--font(-display)?\s*:/, `${name} redefines a font token`);
    for (const [, value] of css.matchAll(/font-family\s*:\s*([^;}]+)/g)) {
      assert.match(value.trim(), /^var\(--font(-display)?\)$/, `${name}: font-family ${value}`);
    }
  }
});

test("D-FIG-23 h1-h3 use the display font at weight 700", async () => {
  const base = await read("base.css");
  const rule = base.match(/(^|\n)h1,\s*h2,\s*h3\s*\{([^}]*)\}/);
  assert.ok(rule, "base.css has an h1, h2, h3 rule");
  assert.match(rule[2], /font-family:\s*var\(--font-display\)/);
  assert.match(rule[2], /font-weight:\s*700/);
  assert.match(base, /body\s*\{[^}]*font-family:\s*var\(--font\)/);
});

test("D-FIG-23 the Reception filter sheet title has no local 650 weight", async () => {
  const premium = await read("premium.css");
  const rule = premium.match(/\.reception-filter-sheet h2\s*\{([^}]*)\}/);
  if (rule) assert.doesNotMatch(rule[1], /font-weight:\s*650/);
});
