import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const baselineRoot = path.join(root, "tests_v2", "visual_baselines", "f46");
const manifestPath = path.join(baselineRoot, "manifest.json");
const runnerPath = path.join(root, "tests_v2", "run_browser_f46_visual_regression.py");
const visualRequirementsPath = path.join(root, "requirements.visual.txt");

const sha256 = (file) => crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));


test("F46 manifest freezes the reviewed 3x3 route/viewport matrix", () => {
  assert.equal(manifest.phase, "F46");
  assert.equal(manifest.schema_version, 1);
  assert.equal(manifest.cases.length, 9);
  assert.deepEqual(
    new Set(manifest.cases.map((entry) => entry.scenario)),
    new Set(["patient-home", "reception-agenda", "doctor-encounter"]),
  );
  assert.deepEqual(
    new Set(manifest.cases.map((entry) => entry.viewport.name)),
    new Set(["desktop", "tablet", "mobile"]),
  );
});


test("F46 baseline inventory is checksum-protected", () => {
  for (const entry of manifest.cases) {
    const target = path.join(baselineRoot, entry.baseline);
    assert.equal(fs.existsSync(target), true, `missing ${entry.baseline}`);
    assert.equal(sha256(target), entry.sha256, `checksum drift ${entry.baseline}`);
    assert.deepEqual(entry.dimensions, [entry.viewport.width, entry.viewport.height]);
  }
});


test("F46 threshold is intentionally narrow and documented in the manifest", () => {
  assert.ok(manifest.policy.pixel_delta_threshold <= 24);
  assert.ok(manifest.policy.max_diff_ratio <= 0.0002);
  assert.equal(manifest.policy.animations, "disabled");
  assert.equal(manifest.policy.screenshot_scale, "css");
  assert.equal(manifest.policy.full_page, false);
});


test("F46 baseline updates are explicit and cannot happen on a normal gate run", () => {
  const source = fs.readFileSync(runnerPath, "utf8");
  assert.match(source, /--update-baselines/);
  assert.match(source, /--acknowledge-visual-change/);
  assert.match(source, /F46_VISUAL_CHANGE_REVIEWED/);
  assert.match(source, /normal runs never create baselines/i);
});


test("F46 visual tooling is pinned separately from the production dependency lock", () => {
  const source = fs.readFileSync(visualRequirementsPath, "utf8");
  assert.match(source, /^playwright==1\.57\.0$/m);
  assert.match(source, /^Pillow==12\.3\.0$/m);
  assert.match(source, /^pyee==13\.0\.1$/m);
});
