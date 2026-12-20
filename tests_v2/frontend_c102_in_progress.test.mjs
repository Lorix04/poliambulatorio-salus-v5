// C10.2 B (BL-C101-03): 409 IDEMPOTENCY_REQUEST_IN_PROGRESS means «the same request is still running, outcome not known yet».
// It is never a data conflict, never «nothing changed», and the remedy never invites a blind second submission.
// Every remedy stays distinct: in progress, uncertain, true conflict, window closed, 412, 401, 403.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { blocksRetry, commandOutcome, isConflict } from "../frontend/v2/js/manager-logic.mjs";
import * as receptionLogic from "../frontend/v2/js/reception-logic.mjs";
const { bookingFailure, commandFailure, rectificationFailure } = receptionLogic;
import { dialogOutcome, recordMutationFailure } from "../frontend/v2/js/doctor-logic.mjs";
import { patientAppointmentError } from "../frontend/v2/js/scheduling-appointments.mjs";

const err = (status, code) => Object.assign(new Error(code || String(status)), { status, code });
const IN_PROGRESS = err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS");
const CONFLICT = err(409, "INVALID_STATE_TRANSITION");
const DUPLICATE = err(409, "RESOURCE_CONFLICT");          // duplicate fiscal code (IntegrityError, app/v2/main.py)
const LOCK = err(409, "LOCK_WAIT_TIMEOUT");
const WINDOW = err(409, "BOOKING_WINDOW_CLOSED");
const STALE = err(412, "PRECONDITION_FAILED");
const SESSION = err(401, "AUTHENTICATION_REQUIRED");
const FORBIDDEN = err(403, "FORBIDDEN");
const SERVER = err(503, "SERVICE_UNAVAILABLE");
// «riprova», «ripeti», «rinvia», «inviala di nuovo» without first checking: the texts may name a retry only after a check;
// a negated «Non inviarla di nuovo» is the opposite remedy and is not a retry (review F8: wider verb list).
const BLIND_RETRY = /^(?:(?!verifica|ricarica|controlla|cerca).)*\b(riprova(?:re)?|ripet(?:i|ere)|rinvi\w*|(?<!non )invia\w* (?:di nuovo|ancora))\b/i;

test("isConflict agrees with commandOutcome: an in-progress request is not a data conflict", () => {
  assert.equal(commandOutcome(IN_PROGRESS), "uncertain");
  assert.equal(isConflict(IN_PROGRESS), false);
  assert.equal(blocksRetry(commandOutcome(IN_PROGRESS)), true);
  for (const error of [CONFLICT, DUPLICATE, WINDOW]) assert.equal(isConflict(error), true, error.code);
  for (const error of [LOCK, STALE, SESSION, FORBIDDEN, SERVER]) assert.equal(isConflict(error), false, error.code);
});

test("Reception rectification: in progress has its own remedy, distinct from the conflict and the other refusals", () => {
  const shown = rectificationFailure(IN_PROGRESS);
  // button behaviour as the Doctor's reason dialogs: a warning and no Confirm left to send the same command again
  assert.equal(shown.settled, true);
  assert.equal(shown.tone, "warning");
  const inProgress = shown.text;
  const texts = new Map([CONFLICT, STALE, SESSION, FORBIDDEN].map((error) => [error.code, rectificationFailure(error)]));
  for (const text of texts.values()) assert.equal(typeof text, "string");     // refusals answered before any change keep Confirm
  // C10.2.1 (DECISIONS_C10_2_1 §3): an unknown outcome (503) settles the dialog too; it was a string that kept Confirm.
  const unknown = rectificationFailure(SERVER);
  assert.deepEqual(unknown, { text: receptionLogic.UNCONFIRMED_TEXT, tone: "warning", settled: true });
  texts.set(SERVER.code, unknown.text);
  texts.set("IDEMPOTENCY_REQUEST_IN_PROGRESS", inProgress);
  assert.match(inProgress, /ancora in elaborazione/);
  assert.match(inProgress, /Non inviarla di nuovo/);
  assert.match(inProgress, /ricarica il dettaglio/i);
  assert.doesNotMatch(inProgress, /non è più possibile|nulla è stato modificato|Verifica la connessione e riprova/);
  assert.doesNotMatch(inProgress, BLIND_RETRY);
  for (const [code, text] of texts) if (code !== "IDEMPOTENCY_REQUEST_IN_PROGRESS") assert.notEqual(text, inProgress, code);
  // C10.2.1 (DECISIONS_C10_2_1 §3): 401 (session, handled centrally) and 403 (permission) now have distinct remedies; they
  // shared «Accedi di nuovo o contatta l’amministratore». Every remedy is distinct (was size - 1).
  assert.notEqual(texts.get("AUTHENTICATION_REQUIRED"), texts.get("FORBIDDEN"));
  assert.match(texts.get("AUTHENTICATION_REQUIRED"), /accedi di nuovo/i);
  assert.match(texts.get("FORBIDDEN"), /autorizzazione/);
  assert.doesNotMatch(texts.get("FORBIDDEN"), /accedi di nuovo/i);
  assert.equal(new Set(texts.values()).size, texts.size, [...texts.values()].join("\n"));
  assert.equal(commandFailure(IN_PROGRESS), inProgress);       // every Reception command dialog says the same
});

test("Reception patient registration: in progress is neither «codice fiscale già registrato» nor a blind retry", () => {
  const { patientCreateFailure } = receptionLogic;
  assert.equal(typeof patientCreateFailure, "function", "the page decides through a tested classifier");
  const inProgress = patientCreateFailure(IN_PROGRESS);
  assert.equal(inProgress.duplicate, false);
  assert.match(inProgress.text, /ancora in elaborazione/);
  assert.match(inProgress.text, /elenco dei pazienti/);
  assert.doesNotMatch(inProgress.text, BLIND_RETRY);
  assert.equal(inProgress.lock, true);                  // C10.2.1: no second creation before the list is checked
  assert.deepEqual(patientCreateFailure(DUPLICATE), { duplicate: true, text: null, lock: false });     // the fiscal-code message stays
  assert.match(patientCreateFailure(LOCK).text, /Un’altra operazione stava usando gli stessi dati/);
  // C10.2.1 (DECISIONS_C10_2_1 §3): a 503 is an unknown outcome that locks the form (was «Non è stato possibile creare…»).
  assert.deepEqual(patientCreateFailure(SERVER), { duplicate: false, text: receptionLogic.UNCONFIRMED_TEXT, lock: true });
  assert.notEqual(patientCreateFailure(SERVER).text, inProgress.text);
});

test("Doctor invalidation (no Idempotency-Key): in progress is uncertain, settles the dialog and never claims a safe retry", () => {
  const outcome = recordMutationFailure(IN_PROGRESS, "encounter");
  assert.equal(outcome.kind, "uncertain");
  assert.equal(outcome.retrySafe, false);
  assert.doesNotMatch(outcome.detail, /non verrà registrato due volte|^Riprova/);
  assert.match(outcome.detail, /Ricarica la pagina e verifica lo stato/);
  const shown = dialogOutcome(outcome);
  assert.equal(shown.settled, true);                 // the Confirm button is removed: the user cannot send it twice
  assert.equal(shown.tone, "warning");
  // the true conflict keeps its own message (the page's isConflict branch)
  assert.equal(recordMutationFailure(CONFLICT, "encounter").kind, "conflict");
});

test("bookings, where the code is reachable, keep their distinct in-progress remedies (no regression)", () => {
  const reception = bookingFailure(IN_PROGRESS);
  assert.match(reception.message, /ancora in elaborazione/);
  assert.equal(reception.clearSlot, false);          // the chosen slot and the key are kept: the retry is the same request
  assert.notEqual(bookingFailure(LOCK).message, reception.message);
  assert.notEqual(bookingFailure(err(409, "SLOT_ALREADY_BOOKED")).message, reception.message);
  assert.match(patientAppointmentError(WINDOW), /24 ore/);
});

test("the three isConflict callers route an in-progress answer to its own remedy (source contract)", () => {
  const read = (name) => fs.readFileSync(new URL(`../frontend/v2/js/${name}`, import.meta.url), "utf8");
  assert.match(read("reception-pages.mjs"), /patientCreateFailure\(error\)/);
  assert.match(read("doctor-pages.mjs"), /isConflict\(error\) \? "L’accesso non può essere invalidato/);
  // C10.2.1: the branch before isConflict now covers in progress, unknown outcome and accepted-unreadable (commandSettles).
  assert.match(read("reception-logic.mjs"), /export function rectificationFailure\(error\) \{\n.*\n  if \(commandSettles\(error\)\)[^\n]*\n  if \(isConflict\(error\)\)/);
});

test("Reception reason and check-in dialogs (review B4): in progress settles the dialog, the other refusals keep Confirm", async () => {
  const { commandDialogFailure } = receptionLogic;
  assert.equal(typeof commandDialogFailure, "function", "cancel, no-show, closure and staff reschedule decide through it");
  const settled = commandDialogFailure(IN_PROGRESS);
  assert.deepEqual(settled, { text: commandFailure(IN_PROGRESS), tone: "warning", settled: true });
  for (const error of [CONFLICT, STALE, SESSION, FORBIDDEN]) assert.equal(commandDialogFailure(error), commandFailure(error), error.code);
  // C10.2.1 (DECISIONS_C10_2_1 §3): an unknown outcome settles too (503 was in the list above).
  assert.deepEqual(commandDialogFailure(SERVER), { text: commandFailure(SERVER), tone: "warning", settled: true });
  const { readFile } = await import("node:fs/promises");
  const pages = await readFile(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.match(pages, /export function reasonDialog\(\{[^)]*errorMessage = commandDialogFailure \}\)/);
  // check-in uses the shared confirmation dialog: an in-progress answer forbids the retry from that dialog
  // C10.2.1 (DECISIONS_C10_2_1 §3): the retry is now forbidden for every possibly applied write (commandSettles: in progress,
  // unknown outcome, accepted-unreadable), not only in progress; the text comes from commandDialogFailure (warning tone).
  assert.match(pages, /confirmLabel: "Registra check-in",\s*errorMessage: commandDialogFailure,\s*retryAfter: \(error\) => !commandSettles\(error\),/);
  assert.equal(receptionLogic.commandSettles(IN_PROGRESS), true);
});
