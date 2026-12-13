/** C06 ADR-049 Rev2 (user decision PD-01): the server refuses a second unsettled token of the same account for the same
 * operation and target with 409 OPERATION_PENDING. The client must guide the user to reconcile the earlier operation and
 * must never issue another token (nor cancel anything) on its own in reaction to that refusal. */
import test from "node:test";
import assert from "node:assert/strict";
import { createServerOperation, serverOperationNotice } from "../frontend/v2/js/doctor-logic.mjs";

const target = { operation: "clinical.observation.create", targetType: "Encounter", targetId: "enc-1" };
const pendingError = (ids) => Object.assign(new Error("409"), { status: 409, code: "OPERATION_PENDING", details: { operation_ids: ids } });

/** One account, two tabs: tab 2's first pending read happened before tab 1 issued (stale empty list). */
function racedApi({ otherStatus = "NOT_EXECUTED", issueError = pendingError(["op-other"]) } = {}) {
  const calls = []; let reads = 0;
  const other = { operation_id: "op-other", operation: target.operation, target_public_id: "enc-1", status: otherStatus, created_at: "2026-12-12T10:01:00Z" };
  const api = {
    pendingOperations: async () => { calls.push("list"); reads += 1; return reads === 1 ? [] : [other]; },
    issueOperation: async () => { calls.push("issue"); throw issueError; },
    cancelOperation: async () => { calls.push("cancel"); return {}; },
    acknowledgeOperation: async () => { calls.push("ack"); return {}; },
  };
  return { api, calls };
}

test("C06 Rev2: OPERATION_PENDING on issue re-reads and asks to reconcile; no second issue, no cancel", async () => {
  const { api, calls } = racedApi();
  const result = await createServerOperation({ api, ...target }).prepare();
  assert.equal(result.kind, "pending-elsewhere");
  assert.deepEqual(result.rows.map((row) => row.operation_id), ["op-other"]);
  assert.deepEqual(calls, ["list", "issue", "list"]);
});

test("C06 Rev2: OPERATION_PENDING whose earlier operation is already recorded reports it as completed-before", async () => {
  const { api, calls } = racedApi({ otherStatus: "COMPLETED" });
  const result = await createServerOperation({ api, ...target }).prepare();
  assert.equal(result.kind, "completed-before");
  assert.deepEqual(calls, ["list", "issue", "list"]);
});

test("C06 Rev2: OPERATION_PENDING with the earlier operation in progress reports in-progress", async () => {
  const { api } = racedApi({ otherStatus: "IN_PROGRESS" });
  assert.equal((await createServerOperation({ api, ...target }).prepare()).kind, "in-progress");
});

test("C06 Rev2: other issue errors stay «unavailable» and the form is not stranded", async () => {
  const { api, calls } = racedApi({ issueError: Object.assign(new Error("503"), { status: 503, code: "SERVICE_UNAVAILABLE" }) });
  const ops = createServerOperation({ api, ...target });
  assert.equal((await ops.prepare()).kind, "unavailable");
  assert.deepEqual(calls, ["list", "issue"]);
  assert.notEqual((await ops.prepare()).kind, "in-progress");  // nothing is held: the next submission asks the server again
});

test("C06 Rev2: the pending-elsewhere notice says nothing was sent, names no clinical data and asks to check first", () => {
  const notice = serverOperationNotice({ kind: "pending-elsewhere", rows: [{ operation_id: "op-other", created_at: "2026-12-12T10:01:00Z" }] });
  assert.equal(notice.kind, "uncertain");
  assert.match(notice.message, /altra scheda|altro invio/i);
  assert.match(notice.detail, /Nessun nuovo dato è stato inviato/);
  assert.match(notice.detail, /storico/);
  assert.doesNotMatch(`${notice.message} ${notice.detail}`, /op-other|\d+\s*(mmHg|bpm|\/min)/);
});

test("C06 review R04-F10: OPERATION_PENDING with an earlier outcome no longer verifiable reports not-reconcilable", async () => {
  const { api, calls } = racedApi({ otherStatus: "NOT_RECONCILABLE" });
  const result = await createServerOperation({ api, ...target }).prepare();
  assert.equal(result.kind, "not-reconcilable");
  assert.deepEqual(result.rows.map((row) => row.operation_id), ["op-other"]);
  assert.deepEqual(calls, ["list", "issue", "list"]);
});

test("C06 review R04-F10: OPERATION_PENDING whose other operation is already settled on re-read is still not auto-issued", async () => {
  const calls = [];
  const api = { pendingOperations: async () => { calls.push("list"); return []; },
    issueOperation: async () => { calls.push("issue"); throw pendingError(["op-gone"]); },
    cancelOperation: async () => { calls.push("cancel"); }, acknowledgeOperation: async () => { calls.push("ack"); } };
  const result = await createServerOperation({ api, ...target }).prepare();
  assert.equal(result.kind, "pending-elsewhere");
  assert.deepEqual(result.rows, []);
  assert.deepEqual(calls, ["list", "issue", "list"]);
});

test("C06 review R04-F10: settle() resolves true once acknowledged, false otherwise, and never rejects", async () => {
  const make = (ack) => createServerOperation({ ...target, api: { pendingOperations: async () => [], acknowledgeOperation: ack,
    issueOperation: async () => ({ operation_id: "op-1", key: "op_k" }), cancelOperation: async () => {} } });
  const ok = make(async () => ({})); await ok.prepare();
  assert.equal(await ok.settle("done"), true);
  let attempts = 0;
  const down = make(async () => { attempts += 1; throw new TypeError("Failed to fetch"); }); await down.prepare();
  assert.equal(await down.settle("done"), false);
  assert.equal(attempts, 2);                                   // one retry, then false
  const refused = make(async () => ({})); await refused.prepare();
  assert.equal(await refused.settle("rejected"), false);       // not a definitive success: no acknowledgement
  assert.equal(await make(async () => ({})).settle("done"), false);  // nothing issued
});
