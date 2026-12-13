// C06 Nurse — browser component contracts (production modules and CSS in Chromium, fake API, no backend).
// Runtime resolution mirrors frontend_c05_doctor_contracts.test.mjs: SALUS_PLAYWRIGHT_PYTHON or the Python on PATH;
// a missing runtime FAILS (it is never skipped).
import test from "node:test";
import { execFile } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const execute = promisify(execFile);
const python = process.env.SALUS_PLAYWRIGHT_PYTHON || (process.platform === "win32" ? "python" : "python3");

async function nurseContract(name) {
  try {
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c06_nurse_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C06 nurse contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

const CASES = [
  ["C061.PA_DIA_UNCERTAIN", "C06.1 EXT-C06-01: systolic saved, diastolic uncertain: never «registrata solo in parte» nor «non salvata»"],
  ["C061.PA_DIA_REJECTED", "C06.1 EXT-C06-01: systolic saved, diastolic refused: partial pressure stated (certain)"],
  ["C061.PA_SYS_UNCERTAIN", "C06.1 EXT-C06-01: systolic uncertain, diastolic not sent: uncertainty stated, nothing claimed saved"],
  ["C061.PA_THIRD_UNCERTAIN", "C06.1 EXT-C06-01: error at the third operation (uncertain): complete pressure, no partial claim"],
  ["C061.PA_THIRD_REJECTED", "C06.1 EXT-C06-01: error at the third operation (refused): only the refused reading is not saved"],
  ["C061.REVIEW_DESKTOP", "C06.1 PD-07: review dialog on desktop with patient, access, values and units; «Torna ai campi» sends nothing"],
  ["C061.REVIEW_MOBILE", "C06.1 PD-07: the same review dialog on a phone, without horizontal overflow"],
  ["C061.NO_AUTO_OPEN", "C06.1 PD-07: no encounter or dossier is read before the Nurse chooses an activity"],
  ["C061.HOMONYMS", "C06.1 PD-12: same name and birth date in the Nurse's list: flagged, distinguishable, warned in detail and review"],
  ["C061.STALE_SWITCH", "C06.1 PD-12: a late answer for the previous activity never replaces the activity chosen afterwards"],
  ["C061.PATIENT_MISMATCH", "C06.1 PD-12: clinical data of another patient than the access's are not shown"],
  ["C061.PRESSURE_SPLIT", "C06.1 PD-09: unpaired pressure components in the access: prudential warning, no automatic pairing"],
  ["C061.PRESSURE_EXISTING", "C06.1 PD-09: pressure already recorded in the access: the review asks to verify it is not the same value sent again"],
  ["C061.NO_RESTORE_401", "C06.1 closure (user decision BQ-06/EXT-C061-01..03): unsent values are not kept after a session expiry, nothing is sent automatically, no earlier half completes a pair"],
  ["C061.NO_RESTORE_OTHER_ACCOUNT", "C06.1 closure: another account never sees the previous Nurse's values"],
  ["C061.NO_RESTORE_TOKEN_401", "C06.1 closure: a 401 on the token request keeps no values either"],
  ["C061.NO_RESTORE_EXTRA", "C06.1 closure: an extra parameter, its unit and code are not kept after a session expiry"],
  ["C061.UNSENT_VALUES_PREDICATE", "C06.1 closure: the session-expiry notice is chosen from the values on screen; no draft state exists"],
  ["C061.NO_UNDEFINED_HALF", "C06.1 closure EXT-C061-01: a non-pressure reading saved before an expiry is never presented as a pressure half"],
  ["C061.PA_IN_PROGRESS", "C06.1 review CS-1: 409 IDEMPOTENCY_REQUEST_IN_PROGRESS is uncertain, never «non salvata»"],
  ["C061.PRESSURE_LIVE", "C06.1 review A11Y-1: the split warning appearing after a save is in a live region"],
  ["C061.DOSSIER_NO_PATIENT", "C06.1 review CS-12: a dossier without patient id is not shown (fail closed)"],
  ["C061.HOMONYM_UNAVAILABLE", "C06.1 review CS-11/FE-8: a failed homonym check is stated, not silent"],
  ["C061.PRESSURE_LIVE_BEFORE", "C06.1 re-review A11Y-1/NEW-3: the pressure live region exists before the first change"],
  ["C061.REVIEW_FOCUS_SHORT", "C06.1 re-review NEW-2: short desktop viewport: initial focus on «Torna ai campi», actions reachable"],
  ["C061.NO_RESTORE_REVIEW", "C06.1 closure: after an expiry and a new sign-in the review carries no restore notes"],
  ["C06.N01_EIE", "C051-N-01: after the latest value is entered in error no older value is listed as current"],
  ["C06.N01_ENC", "C051-N-01: after the access of the latest value is invalidated no older value is listed as current"],
  ["C06.N01_PRELIM", "C051-N-01: a newer preliminary value stays listed and marked; the older FINAL does not come back"],
  ["C06.N01_CORRECTED", "C051-N-01 control: a valid correction is the current value, without notice"],
  ["C06.N01_CHAIN", "C051-N-01: a correction chain whose last link is invalidated has no current value, one notice"],
  ["C06.N01_NONE", "C051-N-01 control: no previous value, the notice alone"],
  ["C06.N01_LAST_UPDATE", "C051-N-01: «Ultimo aggiornamento» never reports the date of a value that is not current"],
  ["C06.N04_GONE", "C06-AUTH-01 UX: a masked 404 on the activity says it is not available and leads back to today, disclosing nothing"],
  ["C06.N03_TIERS", "Nurse allergies (characterization): verified, unverified and to-verify tiers with causes, read-only"],
  ["C06.N03_CHAIN_M3B", "Nurse allergies (characterization): a chain whose last statement was invalidated is to re-evaluate (M3b)"],
  ["C06.N03_CHAIN_M3C", "Nurse allergies (characterization): a correction in an invalidated access is to re-evaluate (M3c)"],
  ["C06.N03_NONE_UNAVAILABLE", "Nurse allergies (characterization): «Nessuna allergia nota» vs «non disponibile»"],
  ["C06.N03_NO_ACTIONS", "Nurse allergies: no verify/correct/invalidate/resolve control and no assertion call (no A–D)"],
  ["C06.N01_ALL_INVALID", "Review R03 CS-N8: with no current value the last-update line does not claim nothing was recorded"],
  ["C06.N02_ALL_SAVED", "ADR-049 Rev2 Nurse: one token per parameter, issue → write → acknowledged, sequentially"],
  ["C06.N02_PARTIAL_REJECT", "ADR-049 Rev2 Nurse: a refused reading is listed as not saved; later ones not sent; typed values kept"],
  ["C06.N02_RESUBMIT_NO_RESEND", "ADR-049 Rev2 Nurse: a resubmission never resends a reading already saved"],
  ["C06.N02_UNCERTAIN", "ADR-049 Rev2 Nurse: a lost response is uncertain; nothing is resent and saving waits for a re-read"],
  ["C06.N02_PENDING_ELSEWHERE", "ADR-049 Rev2 Nurse: OPERATION_PENDING from another tab: no write, no new token, values kept"],
  ["C06.N02_COMPLETED_BEFORE", "ADR-049 Rev2 Nurse: an earlier recorded submission blocks until «Registra come nuovo valore»"],
  ["C06.N02_UNBLOCK_EDITED", "ADR-049 Rev2 Nurse: «Registra come nuovo valore» sends the values on screen, re-read and validated"],
  ["C06.N02_UNBLOCK_MOBILE_REVIEW", "ADR-049 Rev2 Nurse: on a phone the explicit action goes through the review dialog again"],
  ["C06.N05_FEEDBACK_VISIBLE", "C06-BQ-01/02 (real Chrome 1076x466): every outcome notice of the editor is focused and on screen; focus never falls to the page body after Save"],
  ["C06.N06_PAGE_HEADING", "C06-A11Y-01: the encounter route has exactly one (screen-reader only) h1 and no heading-level skip; the visible title is unchanged; the detail embedded in Oggi keeps a single h1"],
  ["C06.N06_ERROR_AFTER_SUCCESS", "Review R07-R5: a reload that fails after an earlier success leaves no stale screen-reader h1; the error heading is the single page h1"],
  ["C06.N02_A11Y_NOTICE", "Review R05-A1/A3/A4, R04-F2: the notice is inserted complete, focus goes to the action described by it and is kept after it"],
  ["C06.N02_UI_ERROR_AFTER_SAVE", "Review R04-F1: a UI error after a saved reading never aborts the batch nor leaves an unhandled rejection"],
  ["C06.N02_MIDBATCH_WORDING", "Review R03 CS-N3/N4: a batch stopped after a saved reading never says nothing was sent; a split pressure is stated"],
  ["C06.N02_RESUME_CHECK", "Review R03 CS-N2: a resumed diastolic follows the existing rule against the saved systolic"],
  ["C06.N02_REREAD_GONE", "Review R03 CS-N5: a masked 404 on the re-read says the activity is no longer available"],
  ["C06.N02_SESSION_WORDING", "Review R03 CS-N9: the session-expired refusal does not promise the values stay in the form"],
  ["C06.N02_ACK_RETRY", "ADR-049 Rev2 Nurse: a failed acknowledgement of this batch's own saved reading does not block the next"],
  ["C06.N02_REVOKED", "ADR-049 Rev2 Nurse / C06-AUTH-01: a masked 404 refusal keeps the value and explains the assignment"],
];

for (const [name, title] of CASES) test(title, () => nurseContract(name));
