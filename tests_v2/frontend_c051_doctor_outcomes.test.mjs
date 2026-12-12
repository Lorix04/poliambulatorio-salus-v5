// C05.1 EXT-C05-01 + FE-50: outcome taxonomy of Doctor writes and one idempotency key per logical operation.
// The server serializes the response AFTER the commit, so a 5xx, a gateway error or a lost response can follow a committed
// write: the UI never says «non completata» unless the server certainly refused (4xx). A 2xx whose body is unreadable is
// a confirmed write. An idempotent create keeps its key while the outcome is uncertain, so «Riprova» cannot duplicate.
import test from "node:test";
import assert from "node:assert/strict";
import {
  assertionFailure, createOperationKey, encounterCommandFailure, recordMutationFailure, reportMutationFailure, outcomeText, dialogOutcome,
} from "../frontend/v2/js/doctor-logic.mjs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";

const UNCERTAIN_ERRORS = [{ status: 500 }, { status: 502 }, { status: 503 }, { status: 504 }, { status: 0 }, {},
  new TypeError("Failed to fetch"), new DOMException("timed out", "TimeoutError")];
const NOT_DONE = /non completat|non riuscit|non registrat|non salvat|non creat/i;
const classifiers = [
  ...["create", "draft", "finalize", "amendments", "entered-in-error", "upload"].map((action) => [`report:${action}`, (e) => reportMutationFailure(e, action)]),
  ["observation-correction", (e) => recordMutationFailure(e, "observation")],
  ["encounter-invalidation", (e) => recordMutationFailure(e, "encounter")],
  ["assertion", (e) => assertionFailure(e, "allergies")],
  ["observation-create", (e) => assertionFailure(e, "observations")],
  ["start", (e) => encounterCommandFailure(e)],
  ["complete", (e) => encounterCommandFailure(e, { completing: true })],
];

test("EXT-C05-01: a server or transport error after the request left is never reported as not done", () => {
  for (const [name, classify] of classifiers) for (const error of UNCERTAIN_ERRORS) {
    const outcome = classify(error);
    assert.equal(outcome.kind, "uncertain", `${name} ${error?.status ?? error?.name}`);
    assert.doesNotMatch(`${outcome.message} ${outcome.detail || ""}`, NOT_DONE, `${name} ${error?.status}`);
    assert.match(outcome.message, /Esito non confermato/);
  }
});

test("EXT-C05-01: a 2xx with an unreadable body is a confirmed write, not an uncertain one", () => {
  for (const [name, classify] of classifiers) for (const status of [200, 201]) {
    const outcome = classify({ status, bodyUnreadable: true });
    assert.equal(outcome.kind, "confirmed", name);
    assert.match(outcome.message, /registrat|salvat|eseguit/i, name);
    assert.match(outcome.detail, /Ricarica/, name);
    assert.doesNotMatch(`${outcome.message} ${outcome.detail}`, /non confermato|non completat/i, name);
  }
});

test("EXT-C05-01: an uncertain idempotent create says a retry is safe; an If-Match update says to verify first", () => {
  for (const outcome of [reportMutationFailure({ status: 500 }, "create"), reportMutationFailure({}, "upload"),
    assertionFailure({ status: 503 }, "problems"), assertionFailure(new TypeError("x"), "observations")]) {
    assert.match(outcome.detail, /Riprova/); assert.match(outcome.detail, /non verrà registrat[ao] due volte/);
    assert.equal(outcome.retrySafe, true);
  }
  for (const outcome of [reportMutationFailure({ status: 500 }, "finalize"), recordMutationFailure({ status: 500 }, "observation"),
    encounterCommandFailure({ status: 500 })]) {
    assert.match(outcome.detail, /Ricarica/); assert.doesNotMatch(outcome.detail, /Riprova/);
    assert.equal(outcome.retrySafe, false);
  }
});

test("EXT-C05-01: a refusal by the server (4xx) is certain and keeps its own message", () => {
  for (const [name, classify] of classifiers) for (const status of [403, 404, 409, 412, 422, 429]) {
    assert.notEqual(classify({ status }).kind, "uncertain", `${name} ${status}`);
    assert.notEqual(classify({ status }).kind, "confirmed", `${name} ${status}`);
  }
  for (const [name, classify] of classifiers) {
    const expired = classify({ status: 401 });
    assert.equal(expired.kind, "session", name);
    assert.match(expired.message, /Sessione scaduta/); assert.match(expired.message, /non è stat[ao] registrat[ao]/);
  }
  assert.equal(encounterCommandFailure({ status: 409 }).kind, "conflict");
  assert.equal(encounterCommandFailure({ status: 412 }).kind, "stale");
  assert.equal(encounterCommandFailure({ status: 404 }).kind, "gone");
});

test("EXT-C05-01: dialogs show the whole outcome (message and detail), not the message alone", () => {
  assert.equal(outcomeText({ message: "A.", detail: "B." }), "A. B.");
  assert.equal(outcomeText({ message: "A.", detail: null }), "A.");
});

test("FE-50: one key per logical operation, kept across retries of an uncertain outcome, new after a definite one", () => {
  let n = 0; const keys = createOperationKey(() => `key-${String(++n).padStart(20, "0")}`);
  const first = keys.for({ a: 1 });
  assert.match(first, /^[A-Za-z0-9_-]{16,128}$/);
  keys.settle("uncertain");
  assert.equal(keys.for({ a: 1 }), first, "retry after an uncertain outcome reuses the key");
  assert.notEqual(keys.for({ a: 2 }), first, "a different payload is a new intentional operation");
  const second = keys.for({ a: 2 });
  // TA-C051-05 (review CS-C051-02): a read success settles as «done»; «confirmed» (unreadable 2xx) keeps the key.
  keys.settle("done");
  assert.notEqual(keys.for({ a: 2 }), second, "after a successful write the same values are a new operation");
  const third = keys.for({ a: 2 }); keys.settle("invalid");
  assert.notEqual(keys.for({ a: 2 }), third, "after a certain refusal a new key is used");
  assert.match(createOperationKey().for({}), /^[A-Za-z0-9_-]{16,128}$/, "default generator matches the server pattern");
});

function recordingClient(response = { ok: true, status: 201, json: async () => ({ data: { public_id: "x" } }) }) {
  const calls = [];
  const fetchImpl = async (path, init) => { calls.push({ path, init }); return { headers: new Headers(), ...response }; };
  return { calls, api: createApiClient({ getCsrfToken: () => "csrf", fetchImpl }) };
}

test("FE-50: the clinical create calls send the Idempotency-Key only when the page provides one", async () => {
  const { calls, api } = recordingClient();
  await api.createObservation("e1", { a: 1 }, "k".repeat(20));
  await api.createClinicalAssertion("e1", "problems", { a: 1 }, "p".repeat(20));
  await api.createReport("e1", { a: 1 }, "r".repeat(20));
  await api.assignNurse("e1", { a: 1 }, "n".repeat(20));
  await api.createObservation("e1", { a: 1 });
  assert.deepEqual(calls.map((c) => c.init.headers["Idempotency-Key"]), ["k".repeat(20), "p".repeat(20), "r".repeat(20), "n".repeat(20), undefined]);
  const upload = recordingClient();
  await upload.api.uploadDocument(new FormData(), "u".repeat(20));
  assert.equal(upload.calls[0].init.headers["Idempotency-Key"], "u".repeat(20));
});

test("EXT-C05-01: a 2xx response whose JSON cannot be read surfaces as a status-bearing error, not a SyntaxError", async () => {
  const { api } = recordingClient({ ok: true, status: 201, json: async () => { throw new SyntaxError("Unexpected end"); } });
  await assert.rejects(api.createObservation("e1", { a: 1 }, "k".repeat(20)), (error) => {
    assert.equal(error.status, 201); assert.equal(error.bodyUnreadable, true);
    assert.equal(assertionFailure(error, "observations").kind, "confirmed");
    return true;
  });
});

test("CS-C051-02: after a confirmed write with an unreadable body the key is kept, so a second click replays", () => {
  let n = 0; const key = createOperationKey(() => `k${++n}`);
  const payload = { value: 120 };
  const first = key.for(payload); key.settle("confirmed");
  assert.equal(key.for(payload), first);
  key.settle("failed"); assert.notEqual(key.for(payload), first);  // a definite refusal still starts a new operation
});

test("CS-C051-05: IDEMPOTENCY_REQUEST_IN_PROGRESS is uncertain and retry-safe, never «not recorded»", () => {
  for (const classify of [(e) => assertionFailure(e, "observations"), (e) => reportMutationFailure(e, "create")]) {
    const outcome = classify({ status: 409, code: "IDEMPOTENCY_REQUEST_IN_PROGRESS" });
    assert.equal(outcome.kind, "uncertain"); assert.equal(outcome.retrySafe, true);
    assert.doesNotMatch(outcomeText(outcome), NOT_DONE);
  }
});

test("CS-C051-03/04: retry text warns about changed data; an uncertain draft or amendment save warns before reload", () => {
  // C05.2-final ADR-049 (documented adaptation): the original pin «Se modifichi i dati, ricarica prima la pagina» belonged to the
  // in-memory key. Server tokens reconcile changed data too (an earlier recorded attempt is reported before any new write), so
  // the same intent — changed data never hides an earlier recorded attempt — is pinned on the new wording.
  assert.match(outcomeText(assertionFailure({ status: 504 }, "observations")), /segnalato prima del nuovo invio, anche se modifichi i dati/);
  for (const action of ["draft", "amendments"]) assert.match(outcomeText(reportMutationFailure({ status: 504 }, action)), /Copia il testo/);
});

test("CS-C051-02: a read success starts a new operation, so a deliberate second identical recording is a new create", async () => {
  let n = 0; const key = createOperationKey(() => `k${++n}`);
  const payload = { value: 120 }; const first = key.for(payload); key.settle("done");
  assert.notEqual(key.for(payload), first);
  const { readFile } = await import("node:fs/promises");
  for (const file of ["doctor-pages.mjs", "doctor-nurse-assignments.mjs"]) {
    const source = await readFile(new URL(`../frontend/v2/js/${file}`, import.meta.url), "utf8");
    assert.doesNotMatch(source, /settle\("confirmed"\)/, file);  // success paths settle as «done»
  }
});

test("A11Y-C051-02: in a reason dialog a write that may already be applied is a settled warning, a refusal stays an error", async () => {
  const { readFile } = await import("node:fs/promises");
  const confirmed = dialogOutcome(recordMutationFailure({ status: 200, bodyUnreadable: true }, "observation"));
  assert.deepEqual({ tone: confirmed.tone, settled: confirmed.settled }, { tone: "warning", settled: true });
  assert.match(confirmed.text, /registrata/);
  const lost = dialogOutcome(reportMutationFailure(new TypeError("Failed to fetch"), "entered-in-error"));
  assert.equal(lost.settled, true); assert.match(lost.text, /Esito non confermato/);
  for (const status of [412, 409, 404, 403, 422, 429]) {
    assert.equal(typeof dialogOutcome(recordMutationFailure({ status }, "encounter")), "string", String(status));
  }
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  assert.equal((pages.match(/errorMessage: \(error\) => [^\n]*dialogOutcome\(/g) || []).length, 3);
  const dialogs = await readFile(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");
  assert.match(dialogs, /if \(settled\) confirm\.remove\(\);/);
});
