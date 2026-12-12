// C05.2 EXT-C051-02 — a confirmed write is never reported as uncertain or failed because the follow-up refresh failed;
// C05.2 §9 — a replay of a create whose record was later invalidated says so (original outcome vs current state).
import test from "node:test";
import assert from "node:assert/strict";
import { assertionFailure, createOperationKey, performWrite, replayNotice, outcomeText } from "../frontend/v2/js/doctor-logic.mjs";

const keyFactory = () => { let n = 0; return createOperationKey(() => `key-${String(++n).padStart(20, "0")}`); };
const result = (status, replayed = false) => ({ payload: { data: { public_id: "o1", status } }, headers: new Headers(replayed ? { "Idempotency-Replayed": "true" } : {}) });

test("EXT-C051-02: mutation refused → not written, key settled by the outcome", async () => {
  const keys = keyFactory(); const first = keys.for({ v: 1 });
  const out = await performWrite({ mutate: async () => { throw { status: 422 }; }, keys,
    classify: (e) => assertionFailure(e, "observations"), written: "Parametro registrato." });
  assert.equal(out.written, false); assert.equal(out.outcome.kind, "invalid");
  assert.notEqual(keys.for({ v: 1 }), first);
});

test("EXT-C051-02: mutation uncertain (5xx / lost response) → not known written, key kept for a safe retry", async () => {
  const keys = keyFactory(); const first = keys.for({ v: 1 });
  for (const error of [{ status: 502 }, new TypeError("Failed to fetch")]) {
    const out = await performWrite({ mutate: async () => { throw error; }, keys, classify: (e) => assertionFailure(e, "observations"), written: "x" });
    assert.equal(out.outcome.kind, "uncertain"); assert.equal(out.written, false);
    assert.equal(keys.for({ v: 1 }), first);
  }
});

test("EXT-C051-02: mutation confirmed with unreadable body → written, key kept (a repeat replays)", async () => {
  const keys = keyFactory(); const first = keys.for({ v: 1 });
  const out = await performWrite({ mutate: async () => { throw { status: 201, bodyUnreadable: true }; }, keys,
    classify: (e) => assertionFailure(e, "observations"), written: "x" });
  assert.equal(out.outcome.kind, "confirmed"); assert.equal(out.written, true);
  assert.equal(keys.for({ v: 1 }), first);
});

for (const [label, refresh] of [["throws", async () => { throw { status: 502 }; }], ["reports false (page rendered an error)", async () => false]]) {
  test(`EXT-C051-02: mutation confirmed, refresh ${label} → written, «refresh-failed», never uncertain/failed, no repeat`, async () => {
    const keys = keyFactory(); keys.for({ v: 1 });
    let classified = 0;
    const out = await performWrite({ mutate: async () => result("FINAL"), refresh, keys,
      classify: () => { classified += 1; return { kind: "uncertain" }; }, written: "Parametro registrato." });
    assert.equal(classified, 0, "the refresh error is never classified as a write outcome");
    assert.equal(out.written, true); assert.equal(out.outcome.kind, "refresh-failed");
    assert.match(outcomeText(out.outcome), /Parametro registrato\./);
    assert.match(outcomeText(out.outcome), /Non ripetere/);
  });
}

test("EXT-C051-02: mutation and refresh succeed → written, no outcome alert", async () => {
  const out = await performWrite({ mutate: async () => result("FINAL"), refresh: async () => true, classify: assertionFailure, written: "x" });
  assert.deepEqual([out.written, out.outcome], [true, null]);
});

test("§9: replayNotice distinguishes the original outcome from the current state of the record", () => {
  assert.equal(replayNotice(result("FINAL"), "Parametro registrato."), "Parametro registrato.");
  assert.equal(replayNotice(result("FINAL", true), "Parametro registrato."),
    "Questa richiesta era già stata registrata: nessun nuovo valore è stato creato.");
  const invalidated = replayNotice(result("ENTERED_IN_ERROR", true), "Parametro registrato.");
  assert.match(invalidated, /già stata registrata/); assert.match(invalidated, /invalidat/);
  assert.doesNotMatch(invalidated, /^Parametro registrato\.$/);
  const unknown = replayNotice({ payload: {}, headers: new Headers({ "Idempotency-Replayed": "true" }) }, "Voce registrata.");
  assert.match(unknown, /non è stato possibile verificare lo stato attuale/i);
});

// C05.2 EXT-C051-03: the upload key fingerprint includes the bytes, like the server (two files with identical metadata
// but different content are two operations; the same bytes give the same fingerprint).
test("C05.2 fileFingerprint hashes the file content", async () => {
  const { fileFingerprint } = await import("../frontend/v2/js/doctor-logic.mjs");
  const meta = { name: "esito.pdf", type: "application/pdf", lastModified: 1 };
  const a = new File(["contenuto A"], meta.name, meta), b = new File(["contenuto B"], meta.name, meta), a2 = new File(["contenuto A"], meta.name, meta);
  assert.equal(a.size, b.size);
  const [fa, fb, fa2] = await Promise.all([fileFingerprint(a), fileFingerprint(b), fileFingerprint(a2)]);
  assert.match(fa, /^[0-9a-f]{64}$/);
  assert.notEqual(fa, fb);
  assert.equal(fa, fa2);
  assert.equal(await fileFingerprint(null), null);
});

// C05.2 §9: a refused amendment states the verified current state of the report (re-read after the refusal),
// and claims nothing when that state could not be read (no disclosure, no guess).
test("C05.2 amendmentOutcome reports the verified state after a refused amendment", async () => {
  const { amendmentOutcome, reportMutationFailure } = await import("../frontend/v2/js/doctor-logic.mjs");
  const refused = reportMutationFailure({ status: 409, code: "STATE_CONFLICT" }, "amendments");
  const invalidated = amendmentOutcome(refused, { status: "ENTERED_IN_ERROR", versions: [{ version_no: 1 }] }, 1);
  assert.match(invalidated.message, /invalidato/);
  assert.match(invalidated.message, /non è stata creata/);
  const newer = amendmentOutcome(refused, { status: "AMENDED", versions: [{ version_no: 1 }, { version_no: 2 }] }, 1);
  assert.match(newer.message, /nuova versione/);
  assert.equal(amendmentOutcome(refused, null, 1), refused);
  const uncertain = reportMutationFailure(new TypeError("Failed to fetch"), "amendments");
  assert.equal(amendmentOutcome(uncertain, { status: "ENTERED_IN_ERROR", versions: [] }, 1), uncertain);
});

// C05.2 §9 (advisor gap): a replayed record that is no longer current for another reason than its own status (encounter
// invalidated, superseded by a correction) is not reported as a plain «già registrata».
test("C05.2 replayNotice reports every non-current state of the replayed record", () => {
  const replay = (data) => ({ headers: new Headers({ "Idempotency-Replayed": "true" }), payload: { data } });
  const enc = replayNotice(replay({ status: "FINAL", is_current: false, encounter_invalidated: true }), "Parametro registrato.");
  assert.match(enc, /già stata registrata/); assert.match(enc, /accesso.*invalidato/i);
  const sup = replayNotice(replay({ status: "FINAL", is_current: false, superseded_by_public_id: "x" }), "Parametro registrato.");
  assert.match(sup, /corrett/i);
  const other = replayNotice(replay({ status: "FINAL", is_current: false }), "Parametro registrato.");
  assert.match(other, /non è un valore corrente/);
  const current = replayNotice(replay({ status: "FINAL", is_current: true }), "Parametro registrato.");
  assert.doesNotMatch(current, /invalidat|corrett|non è un valore corrente/i);
});
