// C04.1 QA (real Chrome, 1024 CSS px): the report row of the full layout overflowed its card by ~28 px between 64rem and
// ~68rem, because its fixed column floors (15rem + 16rem + 9rem + 10rem + icon + gaps) exceeded the content width.
// The text columns keep a readable floor that fits the narrowest full-layout width.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");

test("the full-layout report row fits a 64rem viewport", () => {
  const rule = css.match(/\n\.patient-report-row\{grid-template-columns:([^;}]+)/);
  assert.ok(rule, "base report row rule not found");
  const floors = [...rule[1].matchAll(/minmax\(([\d.]+)rem/g)].map((m) => Number(m[1]));
  const fixed = [...rule[1].matchAll(/(?:^|\s)([\d.]+)rem(?=\s|$)/g)].map((m) => Number(m[1]));
  // 64rem viewport - 2 x 1.5rem page margins - 2 x 1.45rem row padding - 5.2rem icon - 4 x 1.35rem gaps
  const available = 64 - 3 - 2.9 - 5.2 - 4 * 1.35;
  assert.ok(floors.reduce((a, b) => a + b, 0) + fixed.reduce((a, b) => a + b, 0) <= available,
    `column floors ${floors} + fixed ${fixed} exceed ${available}rem`);
});
