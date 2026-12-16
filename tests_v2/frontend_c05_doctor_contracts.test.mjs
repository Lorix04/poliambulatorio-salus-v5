// C05 Doctor — browser component contracts (production modules and CSS in Chromium, fake API, no backend).
// Runtime resolution mirrors browser_contract_test.mjs: SALUS_PLAYWRIGHT_PYTHON or the Python on PATH; a missing
// runtime FAILS (it is never skipped).
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function doctorContract(name) {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c05_doctor_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C05 doctor contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

const CASES = [
  ["C052.ALLERGY_TIERS", "C05.2 ADR-048 §4: documented allergens say verified/not verified; to-verify never reads «Allergia documentata»"],
  ["C052.ASSESS_VERIFY", "C05.2 ADR-048 A: verification dialog repeats the patient, sends If-Match of the version read"],
  ["C052.ASSESS_412_ALREADY", "C05.2 ADR-048: a lost response (412 after commit) is reconciled by re-reading, never resent"],
  ["C052.ASSESS_412_STALE_RELOAD", "C05.2 §12: after a stale 412 the reload closes the dialog and focus lands on the heading"],
  ["C052.ASSESS_412_STALE_ENTER", "C05.2 final a11y F1: after a stale 412, Enter in the resolve date field never resends"],
  ["C052.ASSESS_HISTORY", "C05.2 decisions 4-5: provenance label, recorder and assessment history; no action outside IN_PROGRESS"],
  ["C052.EIE_NOTICE", "C05.2 CS-C051-11: an invalidated encounter shows an explicit, accessible notice at every width"],
  ["C052.OBS_REFRESH_FAIL", "C05.2 EXT-C051-02: a recorded value whose page refresh failed is reported as recorded, never repeated"],
  ["C052.ASSERT_REFRESH_FAIL", "C05.2 EXT-C051-02: a recorded allergy statement whose page refresh failed is reported as recorded"],
  ["C052.COMPLETE_REFRESH_FAIL", "C05.2 EXT-C051-02: a confirmed completion whose refresh failed is not announced over an error page"],
  ["C052.REPLAY", "C05.2 §9: a replayed create says nothing new was created and that the record is now invalidated"],
  ["R01.NURSE_LOCK_TIMEOUT", "R01 closure Q05: an assignment refused after a lock wait was not registered; a new click is a new operation"],
  ["C052.NURSE_IDEM", "C05.2 EXT-C051-02 / C05.2-final ADR-049: an uncertain nurse assignment is never duplicated by the retry"],
  ["C052F.OPS_COMPLETED", "C05.2-final ADR-049: an earlier completed submission blocks the write until «Registra come nuovo valore»"],
  ["C052F.OPS_DOUBLE", "C05.2-final RV21 A1: a double click on «Registra come nuovo valore» sends one write with one token"],
  ["C052F.NURSE_FOCUS", "C05.2-final RV21 A2: the nurse panel notice and error take focus after the feedback is replaced"],
  ["C052F.NURSE_PENDING", "C05.2-final review N3 (characterization): the end-assignment dialog stays modal while its write is in flight"],
  ["C052F.OPS_IN_PROGRESS", "C05.2-final ADR-049: an earlier submission still in progress blocks the write"],
  ["C05.W1024", "C031-BL-DOC-W: the worklist never overflows its card from 1920 to 320 px"],
  ["C051.UX02", "C05.1 C05-UX-02: the Accessi patient column stays readable from 1000 to 1440 px"],
  ["C051.NEXT_FAIL", "C05.1 PF-03: a failed request for today's accesses is shown as an error, not as an empty day"],
  ["C051.BR02", "C05.1 BR-02 option C: the last valid value is shown as history, never as current"],
  ["C051.DIALOG_OUTCOME", "C05.1 A11Y-C051-02: a write that may already be applied is not shown as an error and cannot be confirmed again"],
  ["C051.ACC_COMPACT","C05.1 C051-UX-04: in compact cards the Accessi date never overlaps the patient name (320-1024 px)"],
  ["C05.NEXT", "D-04: a late checked-in patient is the next access, flagged as late"],
  ["C05.ACC", "D-03: the accesses list shows the date of each row (Europe/Rome, DST day)"],
  ["C05.H1", "D-08 + C04-F44: the encounter summary has one h1 and the banner says «Data di nascita»"],
  ["C05.ALLERGY", "CS-08: the confirmed allergy banner is visible at every width"],
  ["C05.IDENTITY", "CS-07: patient identity stays visible while scrolling on desktop"],
  ["C05.OBS", "D-07: invalidated values are struck through; actions only on current rows of this encounter"],
  ["C05.OBS_EIE", "FE-42: an observation is invalidated with a reason from the closed list"],
  ["C05.OBS_CORRECT", "FE-42: an observation is corrected with a new value and a closed-list reason"],
  ["C05.OBS_TEXT", "RV-FE F6: a free-text note is invalidated, never corrected through the numeric dialog"],
  ["C05.RECORD_FOCUS", "CH-F6: recording a value returns focus to the page heading"],
  ["C05.OBS_320", "CH-F7: at 320 px status badges wrap inside the observation cards"],
  ["C05.DRAFT_SAVE_FOCUS", "CH-F6 + R01-A: after saving a draft focus stays on the button used, never on the body"],
  ["C05.OBS_ACTIONS_VISIBLE", "C05-UX-01: the observation history keeps its actions column visible from 1100 to 1440 px"],
  ["C05.OBS_STALE", "RV-FE F4: an observation failure is worded as an observation failure"],
  ["C05.ALLERGYFORM", "D-01/FE-45: a known absence of allergies needs no allergen"],
  ["C05.MB02", "MB-02: a duplicate active allergen is explained"],
  ["C05.REPORT_FAILURES", "CS-04/FE-49 and CS-03: stale save and lost response keep the text and say what happened"],
  ["C05.DRAFT_UPLOAD", "CS-06: an upload on a draft keeps the unsaved text and does not reload the page"],
  ["C05.UPLOAD_REFRESH", "RV-CS CS-C05-03: a stored file whose list was not refreshed is not reported as failed"],
  ["C05.FINALIZE_CONFIRM", "D-C05-04: finalization needs an explicit confirmation"],
  ["C05.FINALIZE_FAIL", "review RV-2: a refused finalization announces nothing and focuses the alert"],
  ["C05.COMPLETE_CONFIRM", "D-C05-04: completion needs confirmation and reports open drafts without blocking"],
  ["C05.EIE_ENCOUNTER", "FE-42: the responsible doctor invalidates an access with a closed-list reason"],
  ["C05.EIE_REPORT", "FE-42: a released report is invalidated with a closed-list reason"],
  ["C05.LINES", "D-05/FE-44 + D-17: report lines are kept and an amended report reads «Corretto»"],
  ["C05.INVALID_DRAFT", "CS-11: a draft of an invalidated access is kept read-only"],
  ["C05.AMEND_GUARD", "FE-48: the amendment route refuses a report that is not released"],
  ["C05.AMEND_REASONS", "D-C05-01/D-20: the amendment reason is chosen from the closed list"],
];

for (const [name, title] of CASES) test(`${name} ${title}`, () => doctorContract(name));
