// C10.2.1 EXT-C102-02 / Q-C102-04: what a Reception command or a patient registration tells after an answer that is not a
// plain refusal. A 2xx whose body cannot be read was accepted (never «failed», never a new id); a 5xx, a 408 or a lost answer
// has an unknown outcome and asks to verify before repeating; 401 (session) and 403 (permission) are distinct; the other
// refusals (409, LOCK_WAIT_TIMEOUT, 412, 422, 429) keep their contracts.
import assert from "node:assert/strict";
import test from "node:test";
import * as receptionLogic from "../frontend/v2/js/reception-logic.mjs";

const { commandFailure, commandDialogFailure, patientCreateFailure, rectificationFailure } = receptionLogic;
const err = (status, code) => Object.assign(new Error(code || String(status)), { status, code });
const unreadable = (status) => Object.assign(err(status), { bodyUnreadable: true });
const lost = () => Object.assign(new TypeError("Failed to fetch"));
const timeout = () => Object.assign(new Error("timeout"), { name: "TimeoutError" });

const UNCONFIRMED = "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione.";
const BLIND = /Verifica la connessione e riprova/;
const FAILED = /non è stato possibile creare|non completata|non riuscit|errore/i;
const UNKNOWN_CASES = [["503", err(503, "SERVICE_UNAVAILABLE")], ["500", err(500)], ["502 proxy", err(502)], ["408", err(408)],
  ["lost", lost()], ["timeout", timeout()], ["status 0", err(0)]];

test("the exact unknown-outcome sentence is exported once (U+2019 in «l’operazione»)", () => {
  assert.equal(receptionLogic.UNCONFIRMED_TEXT, UNCONFIRMED);
  assert.ok(UNCONFIRMED.includes("l\u2019operazione"));
});

test("visit commands: 5xx, 408 and a lost answer are «Esito non confermato», settled in the dialog", () => {
  for (const [label, error] of UNKNOWN_CASES) {
    assert.equal(commandFailure(error), UNCONFIRMED, label);
    assert.deepEqual(commandDialogFailure(error), { text: UNCONFIRMED, tone: "warning", settled: true }, label);
    assert.deepEqual(rectificationFailure(error), { text: UNCONFIRMED, tone: "warning", settled: true }, label);
    assert.doesNotMatch(commandFailure(error), BLIND, label);
  }
});

test("visit commands: a 2xx with an unreadable body was accepted; verify, never «failed», never repeat", () => {
  for (const status of [200, 201]) {
    const text = commandFailure(unreadable(status));
    assert.match(text, /accettata/);
    assert.match(text, /Verifica/);
    assert.match(text, /dettaglio/);
    assert.doesNotMatch(text, FAILED);
    assert.doesNotMatch(text, /ripet|riprova|rinvia/i);
    assert.doesNotMatch(text, BLIND);
    assert.notEqual(text, UNCONFIRMED);
    assert.deepEqual(commandDialogFailure(unreadable(status)), { text, tone: "warning", settled: true });
  }
});

test("visit commands: in progress keeps its own remedy, distinct from the unknown outcome", () => {
  const inProgress = commandFailure(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS"));
  assert.match(inProgress, /ancora in elaborazione/);
  assert.notEqual(inProgress, UNCONFIRMED);
  assert.equal(commandDialogFailure(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS")).settled, true);
});

test("visit commands: 401 (sign in again) and 403 (permission) are distinct and keep Confirm off the session path", () => {
  const session = commandFailure(err(401, "AUTHENTICATION_REQUIRED"));
  const forbidden = commandFailure(err(403, "FORBIDDEN"));
  assert.notEqual(session, forbidden);
  assert.match(session, /sessione/i);
  assert.match(session, /accedi di nuovo/i);
  assert.doesNotMatch(session, /autorizzazione|amministratore/);
  assert.match(forbidden, /autorizzazione/);
  assert.doesNotMatch(forbidden, /accedi di nuovo|sessione/i);
});

test("visit commands: 409, LOCK_WAIT_TIMEOUT, 412, 422 and 429 keep their pre-existing texts and Confirm", () => {
  const keep = new Map([
    [err(412, "PRECONDITION_FAILED"), "I dati della visita sono cambiati nel frattempo. Chiudi e ricarica il dettaglio."],
    [err(409, "INVALID_STATE_TRANSITION"), "Lo stato della visita non consente più questa operazione. Chiudi e ricarica il dettaglio."],
    [err(409, "SLOT_ALREADY_BOOKED"), "L’orario scelto è stato appena occupato. Chiudi e scegli un altro orario tra quelli aggiornati."],
    [err(422, "VALIDATION_ERROR"), "Il motivo indicato non è valido: usa da 1 a 64 caratteri."],
  ]);
  for (const [error, text] of keep) {
    assert.equal(commandFailure(error), text, error.code);
    assert.equal(commandDialogFailure(error), text, error.code);       // a plain string: the dialog keeps Confirm
  }
  assert.match(commandFailure(err(409, "LOCK_WAIT_TIMEOUT")), /Un’altra operazione stava usando gli stessi dati/);
  assert.equal(typeof commandDialogFailure(err(409, "LOCK_WAIT_TIMEOUT")), "string");
  assert.equal(typeof commandDialogFailure(err(429, "RATE_LIMITED")), "string");
  assert.match(rectificationFailure(err(409, "RECTIFICATION_NOT_ALLOWED")), /La rettifica non è più possibile/);
});

test("patient registration: unknown outcome and accepted-unreadable lock the form until it is verified", () => {
  for (const [label, error] of UNKNOWN_CASES) {
    const shown = patientCreateFailure(error);
    assert.deepEqual(shown, { duplicate: false, text: UNCONFIRMED, lock: true }, label);
  }
  for (const status of [200, 201]) {
    const shown = patientCreateFailure(unreadable(status));
    assert.equal(shown.duplicate, false);
    assert.equal(shown.lock, true);
    assert.match(shown.text, /accettata/);
    assert.match(shown.text, /elenco dei pazienti/);
    assert.doesNotMatch(shown.text, FAILED);
    assert.doesNotMatch(shown.text, /ripet|riprova|rinvia/i);
    assert.doesNotMatch(shown.text, BLIND);
  }
  const inProgress = patientCreateFailure(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS"));
  assert.equal(inProgress.lock, true);
  assert.match(inProgress.text, /ancora in elaborazione/);
});

test("patient registration: refusals answered before any change do not lock; 401 and 403 are distinct", () => {
  assert.deepEqual(patientCreateFailure(err(409, "RESOURCE_CONFLICT")), { duplicate: true, text: null, lock: false });
  const busy = patientCreateFailure(err(409, "LOCK_WAIT_TIMEOUT"));
  assert.equal(busy.lock, false);
  assert.match(busy.text, /Un’altra operazione stava usando gli stessi dati/);
  const session = patientCreateFailure(err(401, "AUTHENTICATION_REQUIRED"));
  const forbidden = patientCreateFailure(err(403, "FORBIDDEN"));
  assert.equal(session.lock, false);
  assert.equal(forbidden.lock, false);
  assert.notEqual(session.text, forbidden.text);
  assert.match(session.text, /accedi di nuovo/i);
  assert.match(forbidden.text, /autorizzazione/);
  for (const error of [err(422, "VALIDATION_ERROR"), err(429, "RATE_LIMITED")]) {
    const shown = patientCreateFailure(error);
    assert.equal(shown.lock, false, error.code);
    assert.doesNotMatch(shown.text, BLIND, error.code);
  }
});
