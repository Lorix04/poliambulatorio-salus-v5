// C05.2-final EXT-C051-01 / EXT-C052-02: the Doctor creates use server-issued operation tokens (ADR-049). Before every
// write the page asks the SERVER for this user's unsettled operations of the same type on the same target:
// - COMPLETED  -> no write: «a previous submission is recorded»; a new value needs an explicit choice (acknowledge, then new token);
// - IN_PROGRESS -> no write: wait;
// - NOT_RECONCILABLE -> no write: check the history; explicit acknowledgement;
// - NOT_EXECUTED -> cancelled server-side (a late in-flight request can never write), then a new token;
// - EXPIRED / CANCELLED are never listed as blocking (they can never execute).
// Nothing is stored in the browser (memory only, no clinical data, no key after a settled outcome); association is never by
// payload equality; the server binds the token to the account, so another account sees nothing of it.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServerOperation, serverOperationNotice } from "../frontend/v2/js/doctor-logic.mjs";

/** In-memory server: tokens per user, statuses as the real endpoint computes them. */
function fakeServer() {
  let n = 0; const tokens = []; const calls = [];
  const api = (user) => ({
    issueOperation: async (body) => { calls.push(["issue", user, body.operation]); const token = { operation_id: `op-${++n}`, key: `op_key_${n}`, user, ...body, status: "NOT_EXECUTED", created_at: `2026-12-12T10:0${n}:00Z` }; tokens.push(token); return token; },
    pendingOperations: async (target) => { calls.push(["list", user, target]); return tokens.filter((t) => t.user === user && t.target_public_id === target && !["CANCELLED", "EXPIRED"].includes(t.status) && !t.acknowledged); },
    cancelOperation: async (id) => { calls.push(["cancel", user, id]); const t = tokens.find((x) => x.operation_id === id && x.user === user); if (!t) throw Object.assign(new Error("404"), { status: 404 }); if (t.status !== "NOT_EXECUTED") throw Object.assign(new Error("409"), { status: 409 }); t.status = "CANCELLED"; return t; },
    acknowledgeOperation: async (id) => { calls.push(["ack", user, id]); const t = tokens.find((x) => x.operation_id === id && x.user === user); if (t) t.acknowledged = true; return t; },
  });
  const set = (id, status) => { tokens.find((t) => t.operation_id === id).status = status; };
  return { api, tokens, calls, set };
}
const target = { operation: "clinical.observation.create", targetType: "Encounter", targetId: "enc-1" };

test("EXT-C052-02 sequence: several uncertain operations, payload changes, account switch and return", async () => {
  const server = fakeServer();
  const a = createServerOperation({ api: server.api("A"), ...target });
  const first = await a.prepare();                       // key-1, then the response is lost
  assert.equal(first.kind, "ready"); a.settle("uncertain");
  const second = await a.prepare();                      // user edits to 121: key-1 never executed -> cancelled, key-2
  assert.equal(second.kind, "ready"); assert.notEqual(second.key, first.key);
  assert.equal(server.tokens[0].status, "CANCELLED");    // a late copy of key-1 can never write
  server.set(second.operation_id, "COMPLETED"); a.settle("uncertain");   // 121 committed, response lost
  const third = await a.prepare();                       // user edits to 120: blocked, the previous one is recorded
  assert.equal(third.kind, "completed-before"); assert.deepEqual(third.rows.map((r) => r.operation_id), [second.operation_id]);
  const b = createServerOperation({ api: server.api("B"), ...target });
  const other = await b.prepare();                       // account B: sees nothing of A, gets its own token
  assert.equal(other.kind, "ready");
  const back = await createServerOperation({ api: server.api("A"), ...target }).prepare();  // back to A (new page): still blocked
  assert.equal(back.kind, "completed-before");
  const forced = await a.prepare({ newValue: third.rows });  // explicit «register as a new value»
  assert.equal(forced.kind, "ready");
  assert.ok(server.calls.some(([op, user, id]) => op === "ack" && user === "A" && id === second.operation_id));
  assert.equal(server.tokens.filter((t) => t.user === "A").length, 3);
});

test("two tabs: the second tab never duplicates a value the first already recorded", async () => {
  const server = fakeServer();
  const tab1 = createServerOperation({ api: server.api("A"), ...target });
  const tab2 = createServerOperation({ api: server.api("A"), ...target });
  const one = await tab1.prepare(); server.set(one.operation_id, "COMPLETED");  // tab 1 wrote; its ack has not run yet
  assert.equal((await tab2.prepare()).kind, "completed-before");
});

test("a write still in progress blocks a new one; nothing is cancelled or issued", async () => {
  const server = fakeServer();
  const ops = createServerOperation({ api: server.api("A"), ...target });
  // RV21 A1 (documented adaptation): every page path settles an operation before the next submission (performWrite,
  // report catch, nurse panel); the single flight relies on it, so the lost response is settled here as the page does.
  const one = await ops.prepare(); server.set(one.operation_id, "IN_PROGRESS"); ops.settle("uncertain");
  const before = server.calls.length;
  assert.equal((await ops.prepare()).kind, "in-progress");
  assert.deepEqual(server.calls.slice(before).map(([op]) => op), ["list"]);
});

test("an outcome no longer verifiable (authorization changed) needs an explicit acknowledgement", async () => {
  const server = fakeServer();
  const ops = createServerOperation({ api: server.api("A"), ...target });
  // RV21 A1 (documented adaptation): every page path settles an operation before the next submission (performWrite,
  // report catch, nurse panel); the single flight relies on it, so the lost response is settled here as the page does.
  const one = await ops.prepare(); server.set(one.operation_id, "NOT_RECONCILABLE"); ops.settle("uncertain");
  const blocked = await ops.prepare();
  assert.equal(blocked.kind, "not-reconcilable");
  assert.equal((await ops.prepare({ acknowledged: blocked.rows })).kind, "ready");
});

test("a definitive success acknowledges the operation; a refusal leaves it to be cancelled before the next write", async () => {
  const server = fakeServer();
  const ops = createServerOperation({ api: server.api("A"), ...target });
  const one = await ops.prepare(); server.set(one.operation_id, "COMPLETED"); ops.settle("done");
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(server.tokens[0].acknowledged);
  assert.equal((await ops.prepare()).kind, "ready");          // the acknowledged one does not block
  // RV21 A1 (documented adaptation): every page path settles an operation before the next submission (performWrite,
  // report catch, nurse panel); the single flight relies on it, so the lost response is settled here as the page does.
  ops.settle("uncertain");
  const refused = await ops.prepare(); ops.settle("invalid");  // 422: nothing written, the token stays NOT_EXECUTED
  const next = await ops.prepare();
  assert.equal(next.kind, "ready");
  assert.equal(server.tokens.find((t) => t.operation_id === refused.operation_id).status, "CANCELLED");
});

test("server unreachable or session expired: no write, the reason is reported", async () => {
  const api = { pendingOperations: async () => { throw Object.assign(new Error("401"), { status: 401 }); } };
  const ops = createServerOperation({ api, ...target });
  const out = await ops.prepare();
  assert.equal(out.kind, "unavailable"); assert.equal(out.error.status, 401);
});

test("a cancel that loses the race with the in-flight write re-reads and reports the recorded one", async () => {
  const server = fakeServer();
  const api = server.api("A");
  const ops = createServerOperation({ api: { ...api, cancelOperation: async (id) => { server.set(id, "COMPLETED"); return api.cancelOperation(id); } }, ...target });
  await ops.prepare(); ops.settle("uncertain");
  assert.equal((await ops.prepare()).kind, "completed-before");
});

test("notices: what happened, no clinical data, an explicit action for a new value", () => {
  const completed = serverOperationNotice({ kind: "completed-before", rows: [{ created_at: "2026-12-12T09:05:00Z" }] });
  assert.match(completed.message, /già registrato/);
  assert.match(completed.action, /nuovo valore/);
  assert.match(serverOperationNotice({ kind: "in-progress", rows: [{}] }).message, /in elaborazione/);
  assert.match(serverOperationNotice({ kind: "not-reconcilable", rows: [{}] }).detail, /storico/);
  assert.match(serverOperationNotice({ kind: "unavailable", error: { status: 401 } }).message, /Sessione/);
  assert.match(serverOperationNotice({ kind: "unavailable", error: { status: 0 } }).detail, /Nessun dato è stato inviato/);
});

test("the Doctor pages and the nurse assignment use server operations for the seven protected creates; no browser storage", async () => {
  const pages = await readFile(new URL("../frontend/v2/js/doctor-pages.mjs", import.meta.url), "utf8");
  const assign = await readFile(new URL("../frontend/v2/js/doctor-nurse-assignments.mjs", import.meta.url), "utf8");
  const logic = await readFile(new URL("../frontend/v2/js/doctor-logic.mjs", import.meta.url), "utf8");
  for (const operation of ["clinical.observation.create", "clinical.${", "report.create", "document.upload"]) assert.ok(pages.includes(`operation: "${operation}`) || pages.includes(`operation: \`${operation}`), operation);
  assert.match(assign, /operation: "clinical\.participant\.assign"/);
  assert.doesNotMatch(pages + assign, /createOperationKey/);
  for (const source of [pages, assign, logic]) assert.doesNotMatch(source, /localStorage|sessionStorage|indexedDB/);
  const client = await readFile(new URL("../frontend/v2/js/api-client.mjs", import.meta.url), "utf8");
  for (const name of ["issueOperation", "pendingOperations", "cancelOperation", "acknowledgeOperation"]) assert.match(client, new RegExp(`${name}:`));
});

test("RV21 A1: a second submission while one is being prepared or written never issues a second token", async () => {
  const server = fakeServer();
  const ops = createServerOperation({ api: server.api("A"), ...target });
  const [one, two] = await Promise.all([ops.prepare(), ops.prepare()]);   // double click on the action button
  assert.deepEqual([one.kind, two.kind].sort(), ["in-progress", "ready"]);
  assert.equal(server.calls.filter((c) => c[0] === "issue").length, 1);
  const during = await ops.prepare();                    // the write of the first is still running (not settled)
  assert.equal(during.kind, "in-progress");
  assert.equal(server.calls.filter((c) => c[0] === "issue").length, 1);
  assert.equal(server.tokens[0].status, "NOT_EXECUTED"); // the in-flight token is never cancelled by the second click
  ops.settle("done");
  assert.equal((await ops.prepare()).kind, "ready");     // after the outcome the next value can be prepared
});

test("RV21 A1 follow-up: an unexpected error after the key was issued never strands the form; another invocation cannot release it", async () => {
  const server = fakeServer();
  const ops = createServerOperation({ api: server.api("A"), ...target });
  const first = await ops.prepare();
  ops.release("op_key_other");                           // a second invocation that got no key cannot free the first
  assert.equal((await ops.prepare()).kind, "in-progress");
  ops.release(first.key);                                // the owner of the key failed unexpectedly before settling
  const next = await ops.prepare();                      // the server decides: the unused token is cancelled, a new one issued
  assert.equal(next.kind, "ready");
  assert.equal(server.tokens[0].status, "CANCELLED");
});

// RV23 CSF-01: with server tokens the earlier attempt stays recognisable after reload, tab close, browser restart and a new
// sign-in with the same account (ADR-049). The C05.1/C05.2 in-memory wording («senza ricaricare», «non è più riconoscibile»)
// would push the clinician to the history-only path or to a blind repeat; it must not be shown for token-backed creates.
import { assertionFailure as tokenClassifier } from "../frontend/v2/js/doctor-logic.mjs";
test("RV23 CSF-01: uncertain and session wording of token-backed creates matches ADR-049", () => {
  for (const kind of ["observations", "allergies"]) {
    const outcome = tokenClassifier({ status: 503 }, kind);
    assert.equal(outcome.kind, "uncertain");
    assert.match(outcome.detail, /Riprova/);
    assert.match(outcome.detail, /non verrà registrat[ao] due volte/);
    assert.match(outcome.detail, /ricaric/i);
    assert.match(outcome.detail, /stesso account/);
    assert.match(outcome.detail, /server/);
    assert.doesNotMatch(outcome.detail, /senza ricaricare|non è più riconoscibile|12 ore/);
    const session = tokenClassifier({ status: 401 }, kind);
    assert.equal(session.kind, "session");
    assert.doesNotMatch(session.detail, /Se hai ricaricato/);
    assert.match(session.detail, /stesso account/);
  }
});

test("RV23 CSF-01/CSF-02: the completed-before notice says «same type», warns the list may be outdated, and a failed acknowledge is retried", async () => {
  const notice = serverOperationNotice({ kind: "completed-before", rows: [{ created_at: "2026-12-12T09:15:00Z" }] });
  assert.match(notice.message, /stesso tipo/);
  assert.doesNotMatch(notice.message, /di questa operazione/);
  assert.match(notice.detail, /elenco.*(non includerlo|aggiornato)/s);
  assert.match(notice.detail, /[Rr]icarica/);
  assert.equal(notice.action, "Registra come nuovo valore");
  const server = fakeServer(); const api = server.api("A"); let failures = 1;
  const flaky = { ...api, acknowledgeOperation: async (id) => { if (failures-- > 0) throw Object.assign(new Error("503"), { status: 503 }); return api.acknowledgeOperation(id); } };
  const ops = createServerOperation({ api: flaky, ...target });
  const one = await ops.prepare(); server.set(one.operation_id, "COMPLETED"); ops.settle("done");
  for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, 5));
  assert.ok(server.tokens[0].acknowledged, "the acknowledge is retried once after a failure");
});
