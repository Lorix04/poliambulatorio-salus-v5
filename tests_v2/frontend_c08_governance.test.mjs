// C08-E (FE-81, ARC-11): administrative commands of the Health Manager. A missing Playwright runtime FAILS.
import assert from "node:assert/strict";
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
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c08_governance_contracts.py"), "--case", name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C08-E contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

for (const [key, title] of [
  ["PRACTITIONER_REACTIVATION", "a practitioner is reactivated with a listed reason and nothing else is revived"],
  ["PRACTITIONER_ARCHIVE", "archive and restore are separate steps, with their own list of archived professionals"],
  ["STAFF_DEACTIVATION", "a staff deactivation confirms the counts of the server"],
  ["STAFF_IMPACT_CHANGED", "a changed impact voids the confirmation"],
  ["STAFF_LIFECYCLE", "staff members can be reactivated and restored"],
  ["SITE_MANAGER", "a site manager is offered only the rooms of the site"],
  ["NO_CAPABILITY", "without the capability no command is offered"],
  ["ROOMS", "rooms: creation, deactivation, reactivation"],
  ["LOCATIONS", "locations: creation, deactivation, archive"],
  ["SERVICES", "services: creation as a draft, explicit activation, deactivation"],
  ["OUTCOMES", "every failed command says what is certain"],
  ["CREATE_OUTCOMES", "a failed creation keeps the form and never repeats an uncertain one"],
  ["DIALOG_READING", "a step with consequences opens on its title and an error belongs to its field"],
  ["DOUBLE_SUBMIT", "one click, one command; the dialog waits for the answer"],
  ["PRIVACY_DRAFT", "R02-8: a failed creation of a notice says what is certain"],
  ["PRIVACY_DRAFT_CLOSED_ANYWAY", "RV9-2: a draft dialog closed by the browser still gives its outcome"],
  ["CARE_REVOKE_SENDING", "RV9-4: the revocation being sent holds its dialog"],
  ["PRIVACY_DRAFT_SENDING", "RV8-1: the dialog stays while the draft is being sent"],
  ["PRIVACY_PUBLISH_CERTAIN", "R02-7, BL-22: a refusal of the publication is never an uncertain outcome"],
  ["CARE_CONFIRMED_UNREAD", "R02-7: an accepted revocation stays accepted when the list cannot be read"],
  ["CLOSE_BEFORE_REREAD", "R01-BL-06: the dialog closes on the outcome, not on the new list"],
  ["REFLOW", "the commands reflow at 320 px and the dialog returns the focus"],
]) test(`C08-E ${key}: ${title}`, () => contract(key));

test("R01-BL-22: a failed availability rule is told apart by what the server guarantees", async () => {
  const { availabilityFailure } = await import("../frontend/v2/js/governance-availability.mjs");
  const of = (status, code) => availabilityFailure(Object.assign(new Error("x"), status ? { status, code } : {}));
  for (const [status, code, text, blocked] of [[409, "LOCK_WAIT_TIMEOUT", /Un’altra operazione stava usando gli stessi dati/, false], [409, "APPOINTMENT_CONFLICT", /Conflitto con una regola/, false],
    [429, "RATE_LIMITED", /Troppe richieste/, false], [401, "AUTHENTICATION_REQUIRED", /Sessione scaduta/, true], [403, "FORBIDDEN", /rifiutata/, false], [201, undefined, /accettata dal server/, true],
    [503, "SERVICE_UNAVAILABLE", /incerto/, true], [null, undefined, /incerto/, true]]) {
    const result = of(status, code); assert.match(result.text, text, String(status)); assert.equal(result.blocked, blocked, String(status));
  }
});
