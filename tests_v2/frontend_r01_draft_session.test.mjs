// R01-A: the pure state of the report draft editor (confirmed content, sent snapshot, version, uncertain outcome, conflict).
import test from "node:test";
import assert from "node:assert/strict";
import { createDraftSession, draftStatusText, reportEditState } from "../frontend/v2/js/report-edit-state.mjs";

const session = () => createDraftSession({ body: "A", version: 2, etag: "e2" });
const server = (version, body = "A", status = "DRAFT") => ({ version, body, status, etag: `e${version}` });

test("the confirmed content is the snapshot that was sent, never the text typed meanwhile", () => {
  const draft = session(); const sent = draft.begin("save", "B");
  assert.deepEqual([sent.snapshot, sent.etag, draft.phase()], ["B", "e2", "saving"]);
  assert.equal(draft.editedSinceSent("B+"), true);
  assert.equal(draft.confirm(sent, { version: 3, etag: "e3" }), true);
  assert.equal(draft.dirty("B+"), true); assert.equal(draft.dirty("B"), false);
  assert.equal(draft.canFinalize("B+"), false); assert.equal(draft.canFinalize("B"), true);
  assert.equal(draft.begin("finalize", "B").etag, "e3");
});

test("one write at a time; a finalization never starts with unsaved text", () => {
  const draft = session();
  assert.equal(draft.begin("finalize", "B"), null);
  const sent = draft.begin("save", "B");
  assert.equal(draft.begin("save", "C"), null); assert.equal(draft.begin("finalize", "A"), null);
  draft.refuse(sent); assert.equal(draft.phase(), "idle"); assert.equal(draft.dirty("B"), true);
  const next = draft.begin("save", "B"); assert.equal(next.etag, "e2");
  assert.equal(draft.confirm(sent, { version: 9, etag: "old" }), false); assert.equal(draft.version(), 2);
});

test("an uncertain save is recognised only as the next version with exactly the text that was sent", () => {
  for (const [read, expected] of [[server(3, "B"), "saved"], [server(2), "unchanged"], [server(3, "X"), "changed"], [server(4, "B"), "changed"],
    [server(1), "stale"], [server(3, "B", "FINAL"), "closed"]]) {
    const draft = session(); const sent = draft.begin("save", "B"); draft.uncertain(sent);
    assert.equal(draft.begin("save", "B"), null, "nothing is sent while the outcome is unknown");
    assert.equal(draft.reconcile(read), expected);
    if (expected === "saved") assert.equal(draft.begin("save", "C").etag, "e3");
    if (["changed", "stale", "closed"].includes(expected)) assert.equal(draft.begin("save", "C"), null);
    if (expected === "unchanged") assert.equal(draft.begin("save", "C").etag, "e2");
  }
});

test("an uncertain finalization is confirmed only by the final version of the same text", () => {
  for (const [read, expected] of [[server(3, "A", "FINAL"), "finalized"], [server(2), "unchanged"], [server(3, "Z", "FINAL"), "closed"], [server(4, "A", "FINAL"), "closed"],
    [server(3, "A", "ENTERED_IN_ERROR"), "closed"], [server(3, "A"), "changed"]]) {
    const draft = session(); draft.uncertain(draft.begin("finalize", "A"));
    assert.equal(draft.reconcile(read), expected);
  }
});

test("a conflict never moves the ETag by itself; only the version shown and accepted does", () => {
  const draft = session(); draft.conflict(draft.begin("save", "B"));
  assert.equal(draft.canSave(), false); assert.equal(draft.reconcile(server(3, "X")), "changed"); assert.equal(draft.version(), 2);
  draft.adopt(server(3, "X")); assert.equal(draft.dirty("B"), true); assert.equal(draft.canFinalize("B"), false);
  assert.equal(draft.begin("save", "B").etag, "e3");
});

test("a background re-read reveals a newer version but never replaces content, version or ETag", () => {
  const draft = session();
  assert.equal(draft.observe(server(1, "old")), "ignored"); assert.equal(draft.observe(server(2)), "current");
  assert.equal(draft.observe(server(3, "X")), "changed"); assert.equal(draft.version(), 2); assert.equal(draft.canSave(), false);
  const busy = session(); busy.begin("save", "B"); assert.equal(busy.observe(server(5, "X")), "ignored"); assert.equal(busy.phase(), "saving");
  const closed = session(); assert.equal(closed.observe(server(3, "A", "FINAL")), "closed"); assert.equal(closed.canSave(), false);
});

test("the status line never says that text typed later is saved", () => {
  const later = draftStatusText({ phase: "idle", dirty: true, saved: true });
  assert.match(later, /Le modifiche successive non sono ancora salvate/);
  assert.match(draftStatusText({ phase: "idle", dirty: true }), /Modifiche non salvate/);
  assert.match(draftStatusText({ phase: "saving", editedSinceSent: true }), /andranno salvate a parte/);
  for (const phase of ["uncertain", "conflict", "saving", "finalizing"]) assert.doesNotMatch(draftStatusText({ phase, dirty: true, saved: true }), /Bozza salvata/);
});

test("the shared editor state confirms the value that was sent", () => {
  let text = "A"; const state = reportEditState(() => text);
  text = "B"; const sent = text; text = "C"; state.saved(sent);
  assert.equal(state.dirty(), true); text = "B"; assert.equal(state.dirty(), false);
});
