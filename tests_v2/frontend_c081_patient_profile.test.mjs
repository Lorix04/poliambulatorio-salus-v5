// C08.1 (C08-Q12): the two refusals of a concurrent save of the patient's contacts. A missing Playwright runtime FAILS.
import test from "node:test";
import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

for (const [key, title] of [
  ["BUSY", "409 LOCK_WAIT_TIMEOUT says that nothing was saved, keeps the typed values and sends nothing again"],
  ["STALE", "412 says that the data changed elsewhere, keeps the typed values and sends nothing again"],
]) test(`C08.1 ${key}: ${title}`, async () => {
  const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c081_patient_profile_contracts.py"), "--case", key], { cwd: root, timeout: 120000, windowsHide: true });
  assert.deepEqual(JSON.parse(stdout.trim().split("\n").at(-1)), { case: key, status: "PASS" });
});
