import assert from "node:assert/strict";
import { readFile, stat } from "node:fs/promises";
import test from "node:test";

const read = (path, encoding = "utf8") => readFile(new URL(path, import.meta.url), encoding);
const asset = (path) => new URL(`../frontend/v2/assets/${path}`, import.meta.url);

const ILLUSTRATIONS = [
  "illustrations/auth-activation-geometric-leaves.png",
  "illustrations/auth-admin-geometric-bg.png",
  "illustrations/auth-admin-shield-gear.png",
  "illustrations/auth-botanical-leaves.png",
  "illustrations/auth-organic-background.png",
  "illustrations/auth-patient-landscape.png",
  "illustrations/auth-patient-organic-shapes.png",
  "illustrations/auth-staff-arcs.png",
  "illustrations/auth-staff-campus.png",
];

test("F36 versions the curated Salus brand and illustration asset inventory", async () => {
  for (const relative of ILLUSTRATIONS) {
    const info = await stat(asset(relative));
    assert.ok(info.size > 0, `${relative} must not be empty`);
    const bytes = await readFile(asset(relative));
    assert.deepEqual([...bytes.subarray(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10], `${relative} must be PNG`);
    let offset = 8, sawIHDR = false, sawIDAT = false, sawIEND = false;
    while (offset < bytes.length) {
      assert.ok(offset + 12 <= bytes.length, `${relative} truncated PNG chunk header`);
      const length = bytes.readUInt32BE(offset);
      const type = bytes.subarray(offset + 4, offset + 8).toString("ascii");
      const end = offset + 12 + length;
      assert.ok(end <= bytes.length, `${relative} truncated ${type} chunk`);
      if (type === "IHDR") {
        sawIHDR = true;
        assert.equal(length, 13, `${relative} invalid IHDR`);
        assert.equal(bytes[offset + 16], 8, `${relative} must use 8-bit channels`);
        assert.equal(bytes[offset + 17], 6, `${relative} must be RGBA/transparent-capable`);
      }
      if (type === "IDAT") sawIDAT = true;
      if (type === "IEND") { sawIEND = true; assert.equal(end, bytes.length, `${relative} contains bytes after IEND`); break; }
      offset = end;
    }
    assert.ok(sawIHDR && sawIDAT && sawIEND, `${relative} must contain complete IHDR/IDAT/IEND structure`);
  }
  for (const relative of ["brand/salus-mark.svg", "brand/favicon.svg", "manifest.sha256", "README.md"]) {
    assert.ok((await stat(asset(relative))).size > 0, `${relative} must exist`);
  }
  const manifest = await read("../frontend/v2/assets/manifest.sha256");
  for (const relative of [...ILLUSTRATIONS, "brand/salus-mark.svg", "brand/favicon.svg"]) {
    assert.match(manifest, new RegExp(relative.replaceAll("/", "\\/")), `manifest missing ${relative}`);
  }
});

test("F36 brand mark is vector, text-free and the runtime uses it with a real wordmark", async () => {
  const [mark, components, index] = await Promise.all([
    read("../frontend/v2/assets/brand/salus-mark.svg"),
    read("../frontend/v2/js/components.mjs"),
    read("../frontend/v2/index.html"),
  ]);
  assert.match(mark, /viewBox="0 0 64 64"/);
  assert.match(mark, /linearGradient/);
  assert.doesNotMatch(mark, /<text\b/i);
  assert.match(components, /\/assets\/brand\/salus-mark\.svg/);
  assert.match(components, /className: "brand__word", text: "Salus"/);
  assert.doesNotMatch(components, /brand__mark[^\n]*text:\s*"\+"/);
  assert.match(index, /rel="icon" href="\/assets\/brand\/favicon\.svg"/);
});

test("F36 ships a local Lucide-compatible subset without CDN or runtime icon dependency", async () => {
  const [icons, provenance, license] = await Promise.all([
    read("../frontend/v2/js/icons.mjs"),
    read("../frontend/v2/assets/icons/lucide/README.md"),
    read("../frontend/v2/assets/icons/lucide/LICENSE"),
  ]);
  for (const name of ["house", "calendar-days", "users", "bell", "file-text", "shield", "shield-check", "menu", "info", "triangle-alert"]) {
    assert.match(icons, new RegExp(`["']?${name.replaceAll("-", "\\-")}["']?\\s*:`), `missing ${name}`);
  }
  assert.match(icons, /createElementNS/);
  assert.match(icons, /stroke-linecap/);
  assert.doesNotMatch(icons, /https?:\/\/(?:[^\s]+\.)?(?:unpkg\.com|jsdelivr\.net|lucide\.dev)/i);
  assert.match(provenance, /Lucide/i);
  assert.match(license, /ISC License/i);
});

test("F36 replaces improvised shared Unicode glyphs with the reviewed SVG icon helper", async () => {
  const [components, shells, reception, patient] = await Promise.all([
    read("../frontend/v2/js/components.mjs"),
    read("../frontend/v2/js/shells.mjs"),
    read("../frontend/v2/js/reception-pages.mjs"),
    read("../frontend/v2/js/patient-pages.mjs"),
  ]);
  const shared = components + shells + reception + patient;
  assert.match(shared, /from "\.\/icons\.mjs"/);
  assert.doesNotMatch(shared, /[⌂▣♙♢◇↔☰▥⌄×○✓◷]/u);
  assert.match(shells, /icon\("bell"\)/);
  assert.match(shells, /icon\("menu"\)/);
  assert.match(reception, /icon\("calendar-days"\)/);
  assert.match(patient, /icon\("arrow-right"\)/);
});

// C11 D-FIG-23 (user decision 2026-12-21): the stack is now the local Geist face with system fallbacks; Inter is removed.
test("F36 retains a resilient typography stack and does not add font binaries", async () => {
  const tokens = await read("../frontend/v2/styles/tokens.css");
  assert.match(tokens, /--font: Geist, ui-sans-serif, system-ui, sans-serif;/);
  assert.doesNotMatch(tokens, /\bInter\b/);
  const readme = await read("../frontend/v2/assets/README.md");
  assert.match(readme, /font binaries/i);
});
