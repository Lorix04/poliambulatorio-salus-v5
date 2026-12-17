// C08-F: Doctor and Nurse contracts (R01-BL-03, 11, 13, 18, 19, 20, 21, 22). A missing Playwright runtime FAILS.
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
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_c08_clinical_contracts.py"), "--case", name], { cwd: root, timeout: 120000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`C08-F contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

for (const [key, title] of [
  ["LEAVE.observations", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.allergies", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.problems", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.medications", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.upload", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.participant", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.correct", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.invalidate", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.encounter", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE.complete", "BL-19 leaving while this write is in progress asks first, and only then"],
  ["LEAVE_BACK", "BL-19 the Doctor may leave anyway; the outcome is never shown on the other page"],
  ["LEAVE_ENDS_MEANWHILE", "BL-19 the question changes when the outcome arrives"],
  ["LEAVE_ENDS_UNKNOWN", "RV5-2 the question never says that a refused or unknown outcome was recorded"],
  ["DIALOG_STAYS", "RV5-3 the dialog of a running command stays until its outcome is shown"],
  ["PARTICIPANT_END_UNCERTAIN", "RV5-4 an unanswered end of a Nurse activity is stated as unknown"],
  ["ASSERTION_BUSY", "RV5-9 a given up wait is not a state that forbids the operation"],
  ["LEAVE_REFUSED", "BL-19 no question once the outcome is known"],
  ["LEAVE_PREPARING", "BL-19 the check of earlier submissions is part of the operation"],
  ["LEAVE_FORCED", "BL-19 a mandatory exit is never stopped"],
  ["LEAVE_WITH_DRAFT", "BL-19 the guard of an unsaved draft is kept beside the one of the write"],
  ["LEAVE_SAVING_DRAFT", "BL-19 a draft being saved states both facts"],
  ["NO_STORAGE", "BL-19 nothing is kept in the browser"],
  ["UPLOAD_REFRESH_FAILED", "BL-18 an attachment recorded whose re-read fails is stated on the page"],
  ["PARTICIPANT_REFUSED", "BL-03 a refused Nurse assignment says that nothing was recorded"],
  ["DRAFT_BADGE", "BL-11 a closed editor is no longer labelled as a draft"],
  ["DRAFT_LIMIT", "BL-13 the refusal of a draft names the text and its limit"],
  ["ACCESS_LOST_STATUS", "BL-21 clearing the live region never erases a later announcement"],
  ["CONTENTION_TEXTS", "BL-22 a given up wait and a refused token have their own words"],
  ["NURSE_LATE_START", "BL-20 a late answer about A leaves B and its values in place"],
  ["NURSE_LATE_LISTS", "RV5-1 the late lists of A leave B and its values in place"],
  ["NURSE_START_REPEATED", "RV5-7 an unknown start is not repeated, a changed state is stated"],
  ["NURSE_LEFT_PREPARING", "a reading still being prepared is not sent after leaving (RV8-2)"],
  ["NURSE_TWO_STARTS", "the late answer about A does not cancel the opening of B (RV8-5)"],
  ["LEAVE_LOGOUT_AFTER", "«Esci» replaces the destination of a question already open (RV8-3)"],
  ["NURSE_BATCH", "RV5-5/RV5-8 a notice about one reading never denies or continues the others"],
  ["NURSE_START", "BL-20 the activity just started is still opened"],
  ["NURSE_START_UNCERTAIN", "a start without an answer is not reported as refused"],
  ["NURSE_LEAVE", "BL-19 readings being sent are protected also inside the page"],
  ["NURSE_CONTENTION", "BL-22 a contention is not a problem of the value"],
]) test(`C08-F ${key}: ${title}`, () => contract(key));
