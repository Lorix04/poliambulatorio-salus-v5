// C08-C: the System Administrator area (overview, accounts, security events). A missing Playwright runtime FAILS.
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
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c08_contracts.py"), "--case", name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C08 contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

for (const [key, title] of [
  ["OVERVIEW_COUNTS", "the overview shows server totals only and links each one to its list"],
  ["OVERVIEW_UNREADABLE", "a total that cannot be read is never shown as zero"],
  ["USERS_QUERY", "the account list honours the filters of its address and ignores unknown ones"],
  ["SECURITY_LIST", "security events are readable, without identifiers of other resources and without export"],
  ["SECURITY_FILTERS", "filters are sent only on request, with Europe/Rome days"],
  ["SECURITY_ACCOUNT", "the history of one account keeps the account in every request"],
  ["SECURITY_FAILURES", "a failed or abandoned read never shows wrong events"],
  ["INVITATION", "the invitation state is visible and an invitation can be sent again"],
  ["STATUS_CHOICE", "the reason is chosen and what is permanent is said before the confirmation"],
  ["STATUS_REASON", "a status change carries the chosen reason and states its outcome"],
  ["STATUS_OUTCOMES", "every failed status change says what is certain"],
  ["CONFIRMED_BUT_UNREAD", "a confirmed change stays confirmed when the re-read fails"],
  ["OWN_ACCOUNT", "commands on the own account are explained, not offered"],
  ["SESSIONS_REVOKE", "session revocation states its outcome"],
  ["MFA_RESET_OUTCOMES", "RV8-4: an uncertain reset of the second factor is stated and not repeated"],
  ["NEW_ACCOUNT_REISSUED", "an e-mail already invited gets a renewed invitation, not a «created» account"],
  ["NEW_ACCOUNT_ERRORS", "provisioning failures keep the form and say what is certain"],
  ["ASSIGNMENT_ERRORS", "reassignment failures say what is certain"],
  ["ROLES_RETRY", "the role catalogue can be read again after a failure"],
  ["DATA_SCOPE", "EXT-C08-02: the technical data of a patient's account are told from the health data"],
  ["NAVIGATION", "the overview is a route of the System Administrator; the landing page is unchanged"],
  ["REFLOW", "the new pages reflow at 320 px with 44 px targets"],
]) test(`C08-C ${key}: ${title}`, () => contract(key));
