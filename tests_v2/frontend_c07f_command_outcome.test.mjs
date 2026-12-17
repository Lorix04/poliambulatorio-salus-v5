// C07 final closure N5/F57: one classification of a failed Health Manager command, shared by every HM dialog.
// The class decides what the dialog may say and whether Save stays usable; it never resubmits by itself.
import assert from "node:assert/strict";
import test from "node:test";
import { commandOutcome } from "../frontend/v2/js/manager-logic.mjs";

const err = (status, code) => Object.assign(new Error(`HTTP ${status}`), status ? { status, code } : {});

test("N5 a lost answer, a 408 and every 5xx are uncertain (the write may have been committed)", () => {
  assert.equal(commandOutcome(new TypeError("Failed to fetch")), "uncertain");
  assert.equal(commandOutcome(undefined), "uncertain");
  for (const status of [408, 500, 502, 503, 504]) assert.equal(commandOutcome(err(status)), "uncertain", String(status));
});

test("N5 409 and 412 are conflicts (nothing changed, the state moved on)", () => {
  assert.equal(commandOutcome(err(409, "INVALID_STATE_TRANSITION")), "conflict");
  assert.equal(commandOutcome(err(412, "PRECONDITION_FAILED")), "conflict");
});

test("N5 400 and 422 are validation refusals; 403, 404 and other 4xx are certain refusals", () => {
  assert.equal(commandOutcome(err(400, "BAD_REQUEST")), "validation");
  assert.equal(commandOutcome(err(422, "VALIDATION_ERROR")), "validation");
  assert.equal(commandOutcome(err(422, "REASON_NOT_ALLOWED")), "validation");
  for (const status of [403, 404, 405, 410, 413, 415]) assert.equal(commandOutcome(err(status)), "refused", String(status));
});

test("N5 401 is the session state and 429 the rate-limited state (both: nothing changed)", () => {
  assert.equal(commandOutcome(err(401, "AUTHENTICATION_REQUIRED")), "session");
  assert.equal(commandOutcome(err(429, "RATE_LIMITED")), "rate_limited");
});

test("R01 Q05: a lock wait given up by the server is neither a conflict nor uncertain, and allows a deliberate retry", async () => {
  const { blocksRetry } = await import("../frontend/v2/js/manager-logic.mjs");
  assert.equal(commandOutcome(err(409, "LOCK_WAIT_TIMEOUT")), "busy");
  assert.equal(blocksRetry("busy"), false);
  for (const status of [500, 503]) assert.equal(commandOutcome(err(status, "LOCK_WAIT_TIMEOUT")), "uncertain", String(status));   // only the 409 proves the rollback
});

test("N5 conflict, uncertain, session (and confirmed, below) block the confirmation; validation, refusal and 429 allow a deliberate retry", async () => {
  const { blocksRetry } = await import("../frontend/v2/js/manager-logic.mjs");
  assert.deepEqual(["validation", "refused", "conflict", "session", "rate_limited", "uncertain"].map(blocksRetry),
    [false, false, true, true, false, true]);
});

test("N5 a 2xx whose body cannot be read is a confirmed outcome (committed), never a refusal; it blocks a retry", async () => {
  const { blocksRetry } = await import("../frontend/v2/js/manager-logic.mjs");
  for (const status of [200, 201]) {
    assert.equal(commandOutcome(Object.assign(new Error("unreadable"), { status, bodyUnreadable: true })), "confirmed", String(status));
  }
  assert.equal(blocksRetry("confirmed"), true);
});
