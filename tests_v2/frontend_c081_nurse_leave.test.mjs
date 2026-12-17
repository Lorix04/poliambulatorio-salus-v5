// C08.1 (C08-Q11): the values typed by a Nurse are never dropped without asking. A missing Playwright runtime FAILS.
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
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c081_nurse_leave_contracts.py"), "--case", name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C08.1 contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

for (const [key, title] of [
  ["ACTIVITY", "another activity, of the same or of another patient, asks first"],
  ["NAVIGATION", "a link, back and closing the page ask first"],
  ["FIELDS", "every field that can become a reading counts, an emptied one does not"],
  ["EMPTY", "an empty form asks nothing"],
  ["LOGOUT", "«Esci» asks first"],
  ["EXPIRY", "a mandatory exit is never stopped and nothing is kept or offered back"],
  ["SENDING", "a value being sent and a value typed meanwhile are two different facts"],
  ["PARTIAL", "after a partial save only what was not recorded is left to lose"],
  ["REREAD", "the re-read after an uncertain outcome asks before it drops the other values"],
  ["SAVED", "nothing is asked once everything is recorded"],
  ["REVIEW", "going back from the review leaves the values protected"],
  ["ROUTES", "the routes of the application give the page the guard of the router"],
  ["KEYBOARD", "Escape stays and focus comes back"],
]) test(`C08.1 ${key}: ${title}`, () => contract(key));
