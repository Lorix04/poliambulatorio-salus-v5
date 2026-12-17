// C07 Health Manager — browser component contracts (production modules and CSS in Chromium, fake API, no backend).
// Runtime resolution mirrors frontend_c06_nurse_contracts.test.mjs: SALUS_PLAYWRIGHT_PYTHON or the Python on PATH;
// a missing runtime FAILS (it is never skipped).
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function managerContract(name) {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c07_manager_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C07 manager contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

const CASES = [
  ["C07.PRIV_CONFIRM", "C07-T7: publishing a privacy notice asks for an explicit confirmation naming the version retired; cancelling sends nothing; success is stated from the server answer"],
  ["C07.PRIV_412", "C07-T7: a stale version (412) is stated in the dialog and the list is re-read"],
  ["C07.PRIV_409", "C07-T7: a notice that is no longer a draft (409) is stated distinctly"],
  ["C07.PRIV_UNCERTAIN", "C07-T7: a lost answer is uncertain, never «pubblicata»"],
  ["C07.PRIV_CURRENT_OFFPAGE", "EXT-C07-01: the confirmation names and sends the version in force even when it is not on the page shown"],
  ["C07.PRIV_CURRENT_NONE", "EXT-C07-01: «Nessuna versione pubblicata» only when the server says so; null is sent"],
  ["C07.PRIV_CURRENT_UNKNOWN", "EXT-C07-01: if the version in force cannot be read no dialog opens and nothing is sent"],
  ["C07.PRIV_CURRENT_CHANGED", "DEC-C07-16: 409 PRIVACY_NOTICE_CURRENT_CHANGED is explicit, not retried, and the list is re-read"],
  ["C07.PRIV_DETAIL_CLEARED", "EXT-C07-01: a failed re-read clears the detail instead of leaving a version the server did not return"],
  ["C07.GUARD_PRIVACY", "INT-06: without privacy.notice.manage the Privacy page renders a denial state and requests nothing"],
  ["C07.GUARD_CARE", "INT-06: without care_relationship.manage the relationships page renders a denial state and requests nothing"],
  ["C07.GUARD_SERVICES", "INT-06: without catalog.manage the services page renders a denial state and requests nothing"],
  ["C07.GUARD_ALLOWED", "INT-06 control: with the capability the guard steps aside"],
  ["C07.PRIV_READONLY", "C07-T7/T9: without privacy.notice.manage no create or publish control is offered"],
  ["C07.OVERVIEW_KPI", "C07-T8/DEC-C07-17: directional overview — one server aggregate for today's appointments (Europe/Rome), one for expiring longitudinal relationships, credentials, structure; counts only"],
  ["C07.OVERVIEW_RETRY", "C07-T8: a failed indicator offers a retry and does not hide the others"],
  ["C07.OVERVIEW_CAPABILITIES", "C07-T8/T9: indicators needing a missing capability are neither requested nor shown"],
  ["C07.OVERVIEW_CATALOG_GATE", "C07-T8/RV01-2: the services count needs catalog.manage, the permission GET /governance/services requires"],
  ["C07.OVERVIEW_ZERO", "C07-T8: zero is shown as 0, not as missing"],
  ["C07.OVERVIEW_SITE_FILTER", "DEC-C07-10: an organization-wide manager narrows appointments and relationships to one site; a site-bound one has no filter"],
  ["C07.OVERVIEW_INVALID", "EXT-C07-04: null, empty, missing, negative or fractional counts are «Non disponibile», never 0"],
  ["C07.OVERVIEW_PARTIAL", "EXT-C07-04: one malformed status makes the total unavailable, valid statuses stay shown"],
  ["C07.PAGER_FOCUS_STAFF", "C07-T9: after a page change on Staff focus stays in the pager and the page is announced"],
  ["C07.PAGER_FOCUS_PRACTITIONERS", "C07-T9: after a page change on Professionisti focus stays in the pager and the page is announced"],
  ["C07.CARE_412_REFETCH", "C07-T10: a stale relationship (412) is stated and the list is re-read"],
  ["C07.CARE_409_REFETCH", "C07-T10: a relationship no longer active (409) is stated distinctly and the list is re-read"],
  ["C07.CARE_REREAD_FAIL", "EXT-C07-02: a conflict followed by a failed re-read is stated and retry stays disabled"],
  ["C07.CARE_UNCERTAIN", "EXT-C07-02: a lost answer is uncertain and is not retried blindly"],
  ["C07.CARE_5XX", "RV-C07-07 F4: a 5xx answer is uncertain and is not retried blindly"],
  ["C07.PRIV_422", "RV-C07-08 N4: a 422 on publish says nothing was published and leaves the correction possible"],
  ["C07.CONFIRM_BLOCKED_ACK", "RV-C07-08 N3: a blocked confirm stays blocked when the acknowledgement is ticked again"],
  ["C07.DETAIL_LANDMARKS", "RV-C07-08 N1/N2: no nested complementary landmarks; a detail panel is named by its current heading"],
  ["C07.DIALOG_NARROW", "RV-C07-08: deactivation dialogs readable below 27rem and with the alert shown"],
  ["C07.CARE_LANDMARKS", "rc4 axe landmark-unique: every complementary landmark of the care page has its own name"],
  ["C07.OVERVIEW_SITE_RACE", "RV-C07-07 F2: a stale site answer never overwrites the counts of the selected site"],
  ["C07.CARE_NO_CREATE", "DEC-C07-04: no creation control from this page; the reason is stated"],
  ["C07.CARE_VALIDATION", "C07-T10 control: 422 VALIDATION_ERROR keeps the generic validation message"],
  ["C07.AVAIL_DEACTIVATE", "DEC-C07-05: deactivation shows the server impact count, needs a closed reason and sends the previewed count with If-Match"],
  ["C07.AVAIL_CONFLICTS_CHANGED", "DEC-C07-05: a count changed since the preview is stated and the confirmation is not retried"],
  ["C07.AVAIL_IMPACT_FAIL", "DEC-C07-05: without an impact count no dialog opens and nothing is sent"],
  ["C07.PRACT_SITE_NO_ACTION", "DEC-C07-01: a site-bound manager is offered no practitioner deactivation"],
  ["C07.PRACT_DEACTIVATE", "DEC-C07-06: counts preview, closed reason, If-Match of the preview, outcome kept after the re-read"],
  ["C07.PRACT_IMPACT_INVALID", "DEC-C07-06 / EXT-04: an invalid count opens no dialog and sends nothing"],
  ["C07.PRACT_STALE", "DEC-C07-06: a 412 blocks the confirmation (re-preview, no blind retry)"],
  ["C07.SERVICES_SPECIALTY_FAIL", "C07-T11: a failed specialty catalog does not hide the services list"],
  ["C07.SERVICES_ONE_SPECIALTY_CALL", "C07-T11: the specialty catalog is read once for the filter and the side card"],
  ["C07F.CARE_REASON_SELECT", "C07 final B2: revocation reason from a closed list of six codes; no free text; nothing sent without a choice"],
  ["C07F.CARE_DOUBLE_CLICK", "C07 final N5: a double click on the revocation sends one request"],
  ["C07F.CARE_408", "C07 final N5: 408 is uncertain, blocks the retry and reconciles with the re-read"],
  ["C07F.CARE_401", "C07 final N5: 401 is the session state, not an uncertain outcome; nothing is resent"],
  ["C07F.CARE_429", "C07 final N5: 429 states that nothing changed; no automatic retry, a deliberate one stays possible"],
  ["C07F.CARE_403", "C07 final N5: a certain refusal is stated and receives focus"],
  ["C07F.CARE_UNCERTAIN_APPLIED", "C07 final N5: a committed write with a lost answer is reconciled from the re-read (revoked), never claimed"],
  ["C07F.CARE_UNCERTAIN_NOT_APPLIED", "C07 final N5: a lost answer with the relationship still active and unchanged is stated; retry only from the list"],
  ["C07F.CARE_UNCERTAIN_UNRECONCILED", "C07 final N5: if the re-read does not return the relationship the outcome stays unknown"],
  ["C07F.CARE_UNCERTAIN_REREAD_FAIL", "C07 final N5: an uncertain outcome followed by a failed re-read is stated"],
  ["C07F.CARE_REREAD_PENDING", "C07 final N5: the re-read in progress is announced"],
  ["C07F.CARE_COMMITTED_UNREADABLE", "C07 final N5: a committed revocation with an unreadable answer is never reported as refused; re-read reconciles"],
  ["C07F.RULE_COMMITTED_UNREADABLE", "R02-11: a committed rule deactivation with an unreadable answer blocks the retry"],
  ["C07F.PRACTITIONER_COMMITTED_UNREADABLE", "R02-11: a committed practitioner deactivation with an unreadable answer blocks the retry"],
  ["C07F.DEACTIVATE_COMMITTED_UNREADABLE", "C07 final N5: committed rule and practitioner deactivations with an unreadable answer block the retry"],
  ["C07F.PRIV_COMMITTED_UNREADABLE", "C07 final N5: a committed publication with an unreadable answer is never reported as nothing published"],
  ["C07F.PRIV_401", "C07 final N5: publication refused for an expired session says nothing was published"],
  ["C07F.PRIV_429", "C07 final N5: publication rate limited says nothing was published and allows a deliberate retry"],
  ["C07F.PRIV_SITE_NO_PUBLISH", "C07 final F60: a site-bound manager creates drafts but is not offered publication"],
  ["C07F.PRIV_ORG_PUBLISH", "C07 final F60: an organization-wide manager is offered publication"],
  ["C07F.AVAIL_401_429", "C07 final N5: rule deactivation tells 401 and 429 apart from an uncertain outcome"],
  ["R01.PRACT_IMPACT_CHANGED", "R01-C: a changed impact is shown as differences, keeps the reason and needs a new confirmation with the new counts"],
  ["R01.PRACT_IMPACT_CHANGED_TWICE", "R01-C: a second change is compared with what was confirmed last"],
  ["R01.PRACT_IMPACT_HIDDEN_COUNT", "R01-C: a change that is no longer visible still needs a new confirmation"],
  ["R01.PRACT_IMPACT_REREAD_FAIL", "R01-C: when the new counts cannot be read the old ones cannot be confirmed"],
  ["R01.PRACT_IMPACT_NOW_INACTIVE", "R01-C: a professional found inactive by the re-read is not offered again"],
  ["R01.PRACT_IMPACT_CLOSED_WHILE_READING", "R01-C: closing the dialog during the re-read sends nothing and the refusal is said on the page"],
  ["R01.PRACT_IMPACT_UNCHANGED", "R01-C: a change already undone still needs a new confirmation"],
  ["R01.PRACT_OPEN_VISITS_WARNING", "RV-R01-05 F1: the dialog says what happens to the open visits"],
  ["R01.PRACT_ESCAPE_OK", "RV-R01-05 F5: Escape during the request never hides a success"],
  ["R01.PRACT_ESCAPE_412", "RV-R01-05 F5: Escape during the request never hides a refusal"],
  ["R01.PRACT_ESCAPE_NETWORK", "RV-R01-05 F5: Escape during the request never hides an uncertain outcome"],
  ["R01.PRACT_LOCK_TIMEOUT", "R01 closure Q05: a lock wait given up by the server says nothing changed, no automatic retry, an explicit one works"],
  ["R01.PRACT_STATE_CONFLICT", "R01-C: the other 409 keeps its own message and does not read the impact again"],
  ["R01.PRACT_SITE_PROJECTION", "R01-E: the minimal projection of a site shows no missing registration, the future start and the other sites"],
  ["C07F.PRACT_401_429", "C07 final N5: practitioner deactivation tells 401 and 429 apart from an uncertain outcome"],
  ["C07F.PRIV_TABLE_REFLOW", "C07 final §9: the privacy versions table fits its scroll region at 320–1920 px, no page overflow, action reachable"],
  ["C07F.PRIV_TABLE_REFLOW_LONG", "C07 final §9: the same with 64-character version codes and long titles"],
  ["C07.SERVICES_PRICE", "C07-T11 control: list and detail format the tariff the same way (0,00 € and «Non definita»)"],
];

for (const [name, title] of CASES) test(title, () => managerContract(name));
