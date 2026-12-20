// C10.1 D (audit C10 A11Y, WCAG 1.4.11 non-text contrast): every form-field border uses the shared control-border token,
// and that token reaches 3:1 against white and the light page canvas. R132 (UI matrix) measured 298 of 534 fields below
// 3:1 after the first C10.1 change: governance.css (#ccdae4, 1.43:1) and the administration token (#cbd9e8, 1.44:1).
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const styles = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "frontend", "v2", "styles");
const read = (name) => fs.readFileSync(path.join(styles, name), "utf8");
const token = (css, name) => (css.match(new RegExp(`${name}:\\s*([^;]+);`)) || [])[1]?.trim();
// One level of var() is resolved, so --salus-page-bg: var(--salus-canvas) is checked as the colour it stands for.
const colour = (css, name) => { const v = token(css, name); const ref = v?.match(/^var\((--[a-z0-9-]+)\)$/i); return ref ? token(css, ref[1]) : v; };
const luminance = (hex) => {
  const [r, g, b] = hex.match(/[0-9a-f]{2}/gi).map((x) => parseInt(x, 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); };

test("the shared control border reaches 3:1 on white and on the light canvases", () => {
  const tokens = read("tokens.css");
  const border = token(tokens, "--salus-control-border");
  assert.match(border, /^#[0-9a-f]{6}$/i);
  const page = colour(tokens, "--salus-page-bg");
  assert.match(page, /^#[0-9a-f]{6}$/i, "the page canvas must resolve to a colour (review F10: no silent skip)");
  for (const canvas of ["#ffffff", page]) {
    assert.ok(ratio(border, canvas) >= 3, `${border} on ${canvas}: ${ratio(border, canvas).toFixed(2)}:1`);
  }
});

test("administration and governance fields use the shared token, not their own light border", () => {
  assert.equal(token(read("tokens.css"), "--salus-admin-control-border"), "var(--salus-control-border)");
  const governance = read("governance.css");
  const rule = governance.match(/\.gov-field input,[^{]*\{[^}]*\}/)?.[0] || "";
  assert.match(rule, /border:1px solid var\(--salus-control-border\)/);
  assert.doesNotMatch(governance, /#ccdae4/i);
});
