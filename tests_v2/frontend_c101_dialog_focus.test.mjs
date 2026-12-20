// C10.1 C10-Z04: focus after a dialog closes (Escape, fast close, focus moved, fast Enter+Tab, sequential dialogs) on the
// production components.mjs in real Chromium. A missing Playwright runtime FAILS (it does not skip).
import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

for (const name of ["ESCAPE", "FAST_CLOSE", "MOVED_FOCUS", "FAST_ENTER", "SEQUENTIAL"]) {
  test(`C10-Z04 dialog focus: ${name}`, async () => {
    let stdout;
    try {
      ({ stdout } = await execute(python, [resolve(root, "tests_v2/browser_c101_dialog_focus.py"), "--case", name, "--repeat", "3"],
        { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true }));
    } catch (error) {
      assert.fail(`${name}: ${error.stdout?.trim().split("\n").at(-1) || error.message}`);
    }
    const result = JSON.parse(stdout.trim().split("\n").at(-1))[name];
    assert.equal(result.pass, true, JSON.stringify(result));
    assert.equal(result.runs, 3);
  });
}
