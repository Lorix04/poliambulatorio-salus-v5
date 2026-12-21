// C11 Doctor › Referto clinico (owner mockup 03): browser component contracts (production modules and CSS, fake API).
// Runtime resolution as in frontend_c05_doctor_contracts.test.mjs; a missing runtime FAILS (it is never skipped).
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

const CASES = [
  ["C11R.HEADER", "one patient header with service, date, site and access state; «Riepilogo accesso» top left"],
  ["C11R.STATES", "final and corrected: one state, who and when, versions with date and reason, «Invalida referto» last"],
  ["C11R.INVALIDATED", "invalidated: warning, no editing action, historical attachments still open"],
  ["C11R.PLAIN", "a report without sections or without documents invents nothing"],
  ["C11R.AUTHOR", "the author comes from the existing list and its failure never blocks the report"],
  ["C11R.IDENTITY", "CS-07: patient name and birth date stay on screen while a long report scrolls"],
  ["C11R.TITLES", "the words of every title stay apart at 1280 and 390 px, in every state of the report"],
  ["C11R.LAYOUT", "no overflow, cut text or small target from 1920 to 320 px; decorative icons hidden"],
];

for (const [name, title] of CASES) {
  test(`${name} ${title}`, async () => {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c11_doctor_report_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true }).catch((error) => { throw new Error(`${name} failed.\n${error.stderr || error.message}`, { cause: error }); });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  });
}
