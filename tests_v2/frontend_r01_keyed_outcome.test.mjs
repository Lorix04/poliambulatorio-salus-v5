// R01-BL-17: the outcome of a record made by the Doctor is shown and announced only on the page that made it.
// A missing Playwright runtime FAILS (it is never skipped).
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function contract(name) {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_r01_keyed_outcome_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`R01-BL-17 contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

const KEYS = [
  ["SAME_PAGE", "confirmed, confirmed with a failed re-read and refused outcomes stay visible on the page that asked for them"],
  ["LEFT_DURING_RELOAD", "nothing is shown, announced or focused on the patient opened during the re-read"],
  ["LEFT_DURING_WRITE", "nothing is shown, announced or focused on the patient opened during the write"],
  ["LEFT_BEFORE_ANNOUNCEMENT", "a delayed announcement is dropped when the page has changed meanwhile"],
];
for (const [key, title] of KEYS) for (const flow of ["observations", "allergies", "problems", "medications"])
  test(`R01-BL-17 ${key} (${flow}): ${title}`, () => contract(`${key}@${flow}`));
for (const flow of ["upload", "invalidation", "finalization"])
  test(`R01-BL-17 shared helper (${flow}): the outcome is not announced on the page opened meanwhile`, () => contract(`SHARED_HELPER@${flow}`));
