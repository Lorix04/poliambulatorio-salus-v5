import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F35 exposes the canonical Salus semantic token contract", async () => {
  const tokens = await read("../frontend/v2/styles/tokens.css");
  for (const token of [
    "--salus-primary", "--salus-primary-strong", "--salus-primary-surface",
    "--salus-page-bg", "--salus-surface", "--salus-border", "--salus-control-border",
    "--salus-heading", "--salus-text", "--salus-text-secondary",
    "--salus-success", "--salus-warning", "--salus-danger", "--salus-info",
    "--space-1", "--space-7", "--radius-sm", "--radius-lg", "--radius-pill",
    "--control-height", "--focus-width", "--focus-offset",
    "--shadow-card", "--shadow-floating", "--shadow-drawer",
    "--header-height", "--sidebar-width", "--content-max",
    "--breakpoint-compact", "--breakpoint-shell",
  ]) assert.match(tokens, new RegExp(token.replaceAll("-", "\\-")), `missing ${token}`);

  for (const value of ["#126b5b", "#0b5146", "#e8f4f1", "#f5f7f7", "#dde5e3", "#162521", "#b42318"]) {
    assert.match(tokens, new RegExp(value));
  }
});

test("F35 Tailwind theme is an adapter over runtime tokens and keeps Preflight off", async () => {
  const [input, generated] = await Promise.all([
    read("../frontend/v2/styles/tailwind.input.css"),
    read("../frontend/v2/styles/tailwind.generated.css"),
  ]);
  assert.match(input, /prefix\(tw\)/);
  assert.match(input, /@theme\s+static/);
  assert.match(input, /--color-salus-600:\s*var\(--salus-primary\)/);
  assert.match(input, /--radius-card:\s*var\(--radius-md\)/);
  assert.match(input, /--breakpoint-compact:\s*48rem/);
  assert.match(input, /--breakpoint-shell:\s*64rem/);
  assert.doesNotMatch(input, /tailwindcss\/preflight\.css/);
  assert.match(generated, /--tw-color-salus-600:\s*var\(--salus-primary\)/);
  assert.match(generated, /--tw-radius-card:\s*var\(--radius-md\)/);
});

test("F35 component layer consumes semantic tokens instead of duplicate palette literals", async () => {
  const [components, shells, pages, base] = await Promise.all([
    read("../frontend/v2/styles/components.css"),
    read("../frontend/v2/styles/shells.css"),
    read("../frontend/v2/styles/pages.css"),
    read("../frontend/v2/styles/base.css"),
  ]);
  for (const token of [
    "--salus-control-border", "--shadow-card", "--salus-info-surface",
    "--salus-warning-surface", "--salus-danger-surface", "--radius-pill",
    "--z-popover", "--z-drawer", "--salus-overlay",
  ]) assert.match(components, new RegExp(token.replaceAll("-", "\\-")), `components missing ${token}`);
  assert.match(shells, /--z-header/);
  assert.match(shells, /--salus-nav-hover/);
  assert.match(pages, /--z-clinical-context/);
  assert.match(base, /--focus-width/);
  assert.match(base, /--focus-offset/);
  assert.doesNotMatch(components + shells + pages + base, /#[0-9a-f]{3,8}/i);
});
