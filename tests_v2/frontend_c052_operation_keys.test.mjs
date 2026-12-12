// C05.2 EXT-C051-01 — the identity of an uncertain Doctor write survives a 401, a form rebuild and a re-sign-in of the same
// account (in memory only), is never reused by another account, and is not reused after a client age limit below the
// server TTL (a purged server record must not turn an old retry into a silent new write).
import test from "node:test";
import assert from "node:assert/strict";
import { assertionFailure, createOperationKey, operationKeyNotice, outcomeText } from "../frontend/v2/js/doctor-logic.mjs";

const counter = () => { let n = 0; return () => `key-${String(++n).padStart(20, "0")}`; };

test("EXT-C051-01: uncertain → 401 (session) → same payload keeps the first key", () => {
  const keys = createOperationKey(counter());
  const first = keys.for({ value: 120 });
  keys.settle("uncertain");
  assert.equal(keys.for({ value: 120 }), first);
  keys.settle(assertionFailure({ status: 401 }, "observations").kind);
  assert.equal(keys.for({ value: 120 }), first, "a 401 refused only this attempt: the earlier one may be committed");
});

test("EXT-C051-01: a rebuilt form with the same scope reuses the pending key (in memory, same principal)", () => {
  const generate = counter(); const principal = () => "user-a";
  const scope = `observation:enc-1:${Math.random()}`;
  const before = createOperationKey(generate, { scope, principal });
  const first = before.for({ value: 120 }); before.settle("uncertain");
  const rebuilt = createOperationKey(generate, { scope, principal });
  assert.equal(rebuilt.for({ value: 120 }), first);
  rebuilt.settle("done");
  assert.notEqual(createOperationKey(generate, { scope, principal }).for({ value: 120 }), first, "a read success ends the operation");
});

test("EXT-C051-01: another account never reuses the key", () => {
  let who = "user-a"; const keys = createOperationKey(counter(), { principal: () => who });
  const first = keys.for({ value: 120 }); keys.settle("session");
  who = "user-b";
  assert.notEqual(keys.for({ value: 120 }), first);
});

test("EXT-C051-01: after the client age limit the key is replaced and the page is told to check the history first", () => {
  let now = 0; const keys = createOperationKey(counter(), { now: () => now, maxAgeMs: 1000 });
  const first = keys.for({ value: 120 }); keys.settle("uncertain");
  now = 999; assert.equal(keys.for({ value: 120 }), first);
  assert.equal(keys.expired(), false);
  now = 1001; const next = keys.for({ value: 120 });
  assert.notEqual(next, first);
  assert.equal(keys.expired(), true, "the page must warn: a repeat may duplicate the first write");
  assert.match(operationKeyNotice(), /storico/);
});

test("EXT-C051-01: the default age limit is below the 24 h server retention", () => {
  let now = 0; const keys = createOperationKey(counter(), { now: () => now });
  const first = keys.for({ a: 1 }); keys.settle("uncertain");
  now = 23 * 3600 * 1000; assert.notEqual(keys.for({ a: 1 }), first);
});

test("EXT-C051-01: the session message no longer promises that nothing was recorded when a retry is pending", () => {
  const text = outcomeText(assertionFailure({ status: 401 }, "observations"));
  assert.match(text, /questo tentativo/i);
  // C05.2-final ADR-049 (documented adaptation): «stessi dati» was required by the in-memory key fingerprint; the server now
  // reconciles the earlier attempt of the same account whatever the new data, so the pin moves to that guarantee.
  assert.match(text, /stesso account/); assert.match(text, /server/);
  assert.doesNotMatch(text, /l’operazione non è stata registrata/);
});

test("EXT-C051-01: nothing is persisted (no localStorage/sessionStorage in the key code)", async () => {
  const { readFile } = await import("node:fs/promises");
  const source = await readFile(new URL("../frontend/v2/js/doctor-logic.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB/);
});

// C05.2 EXT-C051-01 (user precision 2026-12-12): the in-memory key protects a retry only while the same page stays open
// with the same account and within 12 h. The uncertain message never presents a retry as unconditionally protected and
// says what to do when the key may be lost (reload, tab closed, browser restart, other account): check the history first.
import { assertionFailure as uncertainClassifier } from "../frontend/v2/js/doctor-logic.mjs";
test("C05.2 EXT-C051-01: the uncertain retry wording is conditional on the key still being held", () => {
  const outcome = uncertainClassifier({ status: 503 }, "observations");
  assert.equal(outcome.kind, "uncertain");
  assert.equal(outcome.retrySafe, true);
  // C05.2-final ADR-049 (documented adaptation): the conditions «senza ricaricare» / «12 ore» described the in-memory key. With
  // server tokens a retry stays recognised after reload, tab close, browser restart and a new sign-in with the same account,
  // so the wording now states those cases and the history check, never an unconditional promise for another account.
  assert.match(outcome.detail, /stesso account/);
  assert.match(outcome.detail, /ricaricato.*(chiuso|scheda).*(riavviato|browser)/s);
  assert.match(outcome.detail, /storico/);
  assert.doesNotMatch(outcome.detail, /^Riprova con gli stessi dati: la stessa operazione non verrà registrata due volte\./);
});
