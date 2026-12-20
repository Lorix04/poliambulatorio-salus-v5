// C10.1 D (C10-D4): frontend texts aligned only where docs/v2/error-catalog.md is explicit. Refusal, conflict, expired
// session, operation in progress and uncertain outcome stay separate; nothing is ever resent automatically.
import assert from "node:assert/strict";
import test from "node:test";

import { blocksRetry, commandOutcome } from "../frontend/v2/js/manager-logic.mjs";
import { exportFailure } from "../frontend/v2/js/governance-pages.mjs";

const err = (status, code) => Object.assign(new Error(`HTTP ${status}`), { status, code });

test("409 IDEMPOTENCY_REQUEST_IN_PROGRESS (catalog: same command still running) is uncertain, not a data conflict", () => {
  assert.equal(commandOutcome(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS")), "uncertain");
  assert.equal(blocksRetry(commandOutcome(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS"))), true);   // no resend from the dialog
  // the other 409s keep their classes
  assert.equal(commandOutcome(err(409, "INVALID_STATE_TRANSITION")), "conflict");
  assert.equal(commandOutcome(err(409, "LOCK_WAIT_TIMEOUT")), "busy");
});

test("audit export: 403 INVALID_CSRF / INVALID_ORIGIN (catalog: request refused, no automatic retry) is not 'not authorized'", () => {
  for (const code of ["INVALID_CSRF", "INVALID_ORIGIN"]) {
    const text = exportFailure(err(403, code));
    assert.equal(text, "La pagina non è più aggiornata: nessuna esportazione è stata eseguita. Ricaricala e riprova.", code);
    assert.doesNotMatch(text, /non autorizzata/, code);
  }
  assert.equal(exportFailure(err(403, "FORBIDDEN")), "Operazione non autorizzata: nessuna esportazione è stata eseguita.");
  assert.equal(exportFailure(err(403)), "Operazione non autorizzata: nessuna esportazione è stata eseguita.");
});

test("audit export: the other classes keep their texts (session, uncertain, validation, refusal)", () => {
  assert.match(exportFailure(err(401, "AUTHENTICATION_REQUIRED")), /^Sessione scaduta: nessuna esportazione/);
  assert.match(exportFailure(err(503)), /^Esito non confermato/);
  assert.match(exportFailure(err(409, "IDEMPOTENCY_REQUEST_IN_PROGRESS")), /^Esito non confermato/);
  assert.match(exportFailure(err(422, "VALIDATION_ERROR")), /^Motivo o filtri non accettati/);
  assert.equal(exportFailure(err(404, "NOT_FOUND")), "Richiesta rifiutata: nessuna esportazione è stata eseguita.");
});
