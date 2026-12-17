// C08-G: accessibility contracts in a real Chromium. A missing Playwright runtime FAILS.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

for (const [key, title] of [
  ["DANGER_HOVER", "R01-BL-05: a destructive button is never green under the pointer"],
  ["DIALOG_TITLE_FIRST", "R01-BL-10: the deactivation dialog opens on its title with both commands in view"],
  ["RELOAD_ERROR_HEADING", "R01-BL-25: a page replaced by an error keeps a first level heading"],
  ["DOCTOR_LISTS_READY", "the Doctor lists are not left inside a busy status region"],
  ["FORCED_FOCUS", "R01-BL-26: a focused message has an outline in forced colours"],
  ["LOW_WINDOW_HEADER", "R01-BL-26: at 400% the header does not cover the focused message"],
  ["NURSE_LANDMARKS", "R01-BL-27: no nested complementary region on the Nurse page"],
  ["REVIEW_SUMMARY_ROWS", "R01-BL-12: label and value of the booking review are apart at every width"],
  ["PLACEHOLDER", "A11Y-PLACEHOLDER: placeholder contrast with a margin"],
]) test(`C08-G ${key}: ${title}`, async () => {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c08_a11y_contracts.py"), "--case", key], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== key || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C08-G contract ${key} failed.\n${error.stderr || error.message}`, { cause: error });
  }
});

// The rule is proved by RELOAD_ERROR_HEADING; here only that the application applies it to every page it renders.
test("C08-G R01-BL-25: the application keeps the first level heading of the pages it renders", () => {
  const app = readFileSync(resolve(root, "frontend/v2/js/app.mjs"), "utf8");
  assert.match(app, /root\.replaceChildren\(shell\);[\s\S]{0,400}keepPageHeading\(\{ root, signal \}\);/);
});
