// R01-A (DR-DRAFT-WINDOW): the Doctor report editor never loses or misreports text while requests are in flight.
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
    const { stdout } = await execute(python, [resolve(root, "tests_v2/browser_r01_report_draft_contracts.py"), "--case", name],
      { cwd: root, timeout: 180000, maxBuffer: 1024 * 1024, windowsHide: true });
    const result = JSON.parse(stdout.trim().split("\n").at(-1));
    if (result.case !== name || result.status !== "PASS") throw Error(`Invalid browser result: ${stdout}`);
  } catch (error) {
    throw new Error(`R01-A contract ${name} failed.\n${error.stderr || error.message}`, { cause: error });
  }
}

const CASES = [
  ["TYPE_DURING_SAVE", "text typed while the save is in flight stays, is shown as not saved and needs its own save"],
  ["TYPE_DURING_SAVE@encounter", "the same contract holds in the report section of the access"],
  ["TYPE_DURING_REREAD", "text, caret and focus survive the re-read that follows a save"],
  ["TYPE_DURING_REREAD@encounter", "the same contract holds in the report section of the access (re-read)"],
  ["FOCUS_AFTER_SAVE", "after a save focus stays on the control used and the outcome is announced"],
  ["MULTI_SAVE_STALE_REREAD", "a stale re-read never rolls back a later save; the finalization carries the last version"],
  ["FINALIZE_RULES", "no finalization with unsaved edits, during a save or of content changed under the dialog"],
  ["FINALIZE_LOCK", "the text is read-only while the finalization is in flight"],
  ["FINALIZE_REFUSED", "a refused finalization is visible and focused and the report stays a draft"],
  ["FINALIZE_LOST", "an uncertain finalization is verified, never repeated"],
  ["CONFLICT_KEEP", "412: comparison on request, own text kept, nothing written until an explicit save"],
  ["CONFLICT_SERVER", "412: the saved version replaces the text only on explicit choice"],
  ["CONFLICT_STATE", "412: the report was finalized elsewhere, nothing can overwrite it"],
  ["LOST_AFTER_COMMIT", "lost response after commit: no success claimed, no resend, verified on request"],
  ["LOST_BEFORE_COMMIT", "request never applied: the verification says so and the text stays"],
  ["LOST_AFTER_COMMIT_OTHER", "the version advanced with another text: never reported as our save"],
  ["VERIFY_FAILS", "a verification that fails keeps the uncertain state"],
  ["REFUSALS", "400, 422, 429, invalid CSRF, 500, 502 and network loss keep the text and never resend"],
  ["ACCESS_LOST", "404/403 remove the clinical content from the page"],
  ["ACCESS_LOST@encounter", "404/403 remove the clinical content from the access page too"],
  ["ENCOUNTER_INVALIDATED", "access invalidated meanwhile: the editor becomes read-only and says why"],
  ["CONTEXT_REFRESH", "a save refreshes the safety context without rebuilding the editor; a failed refresh is stated"],
  ["CONTEXT_REFRESH@encounter", "the same context refresh in the report section of the access"],
  ["REPORT_CHANGED", "an answer for another report changes nothing on the current page"],
  ["NEW_DRAFT_LOCK", "a new draft cannot be edited while it is being created"],
  ["AMEND_LOCK", "a correction cannot be edited while it is being created and survives a refusal"],
  ["NO_PERSISTENCE", "no clinical text in storage, history, URL, cookies, caches or console"],
  ["TYPE_DURING_FAILURE", "a late refusal or uncertain outcome is shown and announced without moving the caret"],
  ["REFRESH_VS_VERIFY", "the page refresh never cancels a verification in progress"],
  ["STATE_REFUSAL", "409 is a visible refusal with an explicit check, never a version conflict"],
  ["FINALIZE_BLANK", "an empty report cannot be finalized and the reason is reachable from the button"],
  ["CONFLICT_UNDER_DIALOG", "a conflict found under the finalize dialog keeps the comparison available"],
  ["ACCESS_LOST_OUTCOME", "when the access is lost the page says what is known of the last operation, and nothing more"],
  ["ORIGIN_REFUSED", "403 INVALID_ORIGIN keeps the text"],
  ["TYPE_DURING_VERIFY", "the answer to a check never moves the caret of a Doctor who is typing"],
  ["ACTION_REASON", "the reason why a button is not available stands next to it and is announced once"],
  ["STICKY_FOCUS", "the sticky action bar never covers the focused control"],
  ["VERIFY_UNDER_DIALOG", "the answer to a check that arrives under a dialog takes the focus when the dialog closes"],
  ["STALE_CONTEXT_CONFLICT", "a conflict does not hide that the safety context was not refreshed"],
  ["FINALIZE_OTHER_VERSION", "a report closed with another version never looks like the finalization confirmed here"],
  ["LEFT_DURING_RELOAD", "the outcome of a finalization never appears on the page opened meanwhile"],
  ["SOURCE_INVALIDATED", "an attachment of an invalidated report never discards unsaved text"],
];
for (const [name, title] of CASES) test(`R01-A ${name}: ${title}`, () => contract(name));
