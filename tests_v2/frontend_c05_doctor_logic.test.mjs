// C05 Doctor — pure decision logic of the Doctor pages (no DOM). Each test names the finding it pins.
import test from "node:test";
import assert from "node:assert/strict";
import {
  ENCOUNTER_INVALIDATION_REASONS, OBSERVATION_CORRECTION_REASONS, REPORT_AMENDMENT_REASONS, allergyCodeRequired,
  assertionFailure, doctorNextAccess, recordMutationFailure, reportBodySections, reportMutationFailure, reportStatusLabel, worklistWhen,
} from "../frontend/v2/js/doctor-logic.mjs";

const rome = (iso) => new Date(iso);
const row = (id, startsAt, status = "PLANNED") => ({ public_id: id, status, appointment: { starts_at: startsAt } });

test("D-05 / FE-44: report body keeps every typed line instead of flattening it into one paragraph", () => {
  const sections = reportBodySections("Anamnesi\nRiga uno\nRiga due\n\nConclusioni\nTerapia:\n- farmaco A\n- farmaco B");
  assert.deepEqual(sections.map((s) => s.title), ["Anamnesi", "Conclusioni"]);
  assert.deepEqual(sections[0].paragraphs, ["Riga uno", "Riga due"]);
  assert.deepEqual(sections[1].paragraphs, ["Terapia:", "- farmaco A", "- farmaco B"]);
  assert.deepEqual(reportBodySections("").map((s) => s.paragraphs), [[]]);
  assert.deepEqual(reportBodySections("Solo testo").map((s) => [s.title, s.paragraphs]), [["Referto", ["Solo testo"]]]);
});

test("D-06 / CS-04 / FE-49: report editor failures are explained by status, never with a generic guess", () => {
  const stale = reportMutationFailure({ status: 412 }, "draft");
  assert.equal(stale.kind, "stale");
  assert.match(stale.message, /modificato in un’altra sessione/);
  // TA-02 (RV-FE F3): the reload replaces the editor text, so the copy must say so before the user reloads.
  assert.match(stale.detail, /prima di ricaricare/); assert.match(stale.detail, /sostituisce/);
  assert.equal(reportMutationFailure({ status: 409 }, "finalize").kind, "conflict");
  assert.match(reportMutationFailure({ status: 409 }, "amendments").message, /versione corrente è cambiata|non consente/);
  assert.equal(reportMutationFailure({ status: 404 }, "draft").kind, "gone");
  assert.equal(reportMutationFailure({ status: 403 }, "draft").kind, "forbidden");
  assert.equal(reportMutationFailure({ status: 422 }, "amendments").kind, "invalid");
});

test("CS-03: a lost response (timeout or network) is an uncertain outcome, not a failure", () => {
  for (const error of [new DOMException("timed out", "TimeoutError"), new TypeError("Failed to fetch"), { status: 0 }, {}]) {
    const outcome = reportMutationFailure(error, "finalize");
    assert.equal(outcome.kind, "uncertain", String(error?.name));
    assert.match(outcome.message, /Esito non confermato/);
    assert.match(outcome.detail, /Ricarica/);
    assert.doesNotMatch(outcome.message, /non completat/);
  }
  // TA-C051-01 (EXT-C05-01, contract change): a 500 can follow the commit, so even an If-Match update is uncertain
  // (verify by reloading); only a refusal (4xx) is "failed".
  assert.equal(reportMutationFailure({ status: 500 }, "draft").kind, "uncertain");
  assert.equal(reportMutationFailure({ status: 429 }, "draft").kind, "failed");
});

test("MB-02: a duplicate active allergen is explained, the other assertion failures keep their own message", () => {
  // TA-03 (RV-CS CS-C05-01): the real duplicate is 409 RESOURCE_CONFLICT (app/v2/main.py integrity handler); a bare 409 was ambiguous.
  assert.match(assertionFailure({ status: 409, code: "RESOURCE_CONFLICT" }, "allergies").message, /già registrat[ao].*attiv/);
  assert.equal(assertionFailure({ status: 409, code: "RESOURCE_CONFLICT" }, "allergies").kind, "duplicate");
  assert.equal(assertionFailure({ status: 404 }, "allergies").kind, "gone");
  assert.equal(assertionFailure(new TypeError("Failed to fetch"), "problems").kind, "uncertain");
  // TA-03 (RV-CS CS-C05-02): a 500 after a creation without idempotency key may have committed the row: uncertain, not failed.
  assert.equal(assertionFailure({ status: 500 }, "medications").kind, "uncertain");
});

test("D-01 / FE-45: only a PRESENT allergy needs an allergen; known absence and unknown do not", () => {
  assert.equal(allergyCodeRequired("PRESENT"), true);
  assert.equal(allergyCodeRequired("KNOWN_ABSENT"), false);
  assert.equal(allergyCodeRequired("UNKNOWN"), false);
});

test("D-04: the next access includes a checked-in patient whose time has already passed (late first)", () => {
  const now = rome("2026-12-10T10:30:00+01:00");
  const rows = [row("late", "2026-12-10T09:00:00+01:00"), row("soon", "2026-12-10T11:00:00+01:00"), row("busy", "2026-12-10T08:00:00+01:00", "IN_PROGRESS")];
  const next = doctorNextAccess(rows, now);
  assert.equal(next.row.public_id, "late");
  assert.equal(next.late, true);
  assert.deepEqual(doctorNextAccess([row("soon", "2026-12-10T11:00:00+01:00")], now), { row: rows[1], late: false });
  assert.equal(doctorNextAccess([row("busy", "2026-12-10T08:00:00+01:00", "IN_PROGRESS")], now), null);
});

test("D-03: the accesses list shows the date with the time; today's worklist shows the time only (Europe/Rome)", () => {
  const value = "2026-03-29T08:30:00Z"; // DST change day: 10:30 in Rome
  assert.equal(worklistWhen(value, { withDate: false }), "10:30");
  assert.match(worklistWhen(value, { withDate: true }), /29\/03\/2026.*10:30|29 mar 2026.*10:30/);
});

test("D-17: an amended report is labelled as corrected, a final one as finalized", () => {
  assert.equal(reportStatusLabel("FINAL"), "Finalizzato");
  assert.equal(reportStatusLabel("AMENDED"), "Corretto");
});

test("D-C05-01: the closed reason lists are exactly the approved ones", () => {
  assert.deepEqual(ENCOUNTER_INVALIDATION_REASONS.map((r) => r.code), ["WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD"]);
  assert.deepEqual(OBSERVATION_CORRECTION_REASONS.map((r) => r.code), ["TRANSCRIPTION_ERROR", "MEASUREMENT_ERROR", "UNIT_ERROR"]);
  assert.deepEqual(REPORT_AMENDMENT_REASONS.map((r) => r.code), ["CLINICAL_CORRECTION", "ADDENDUM", "TRANSCRIPTION_ERROR"]);
  for (const list of [ENCOUNTER_INVALIDATION_REASONS, OBSERVATION_CORRECTION_REASONS, REPORT_AMENDMENT_REASONS]) {
    assert.ok(Object.isFrozen(list));
    for (const reason of list) assert.ok(reason.label && !/_/.test(reason.label), reason.code);
  }
});

test("CS-08: the mobile placement modifier never hides the confirmed allergy banner by default", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
  // A rule outside any media query whose selector list contains .doctor-mobile-allergy and sets display:none.
  const topLevel = css.replace(/@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, "");
  for (const rule of topLevel.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (/\.doctor-mobile-allergy\b/.test(rule[1])) assert.doesNotMatch(rule[2], /display\s*:\s*none/, rule[0]);
  }
});

test("RV-FE F4: observation and encounter failures are worded for what the doctor was changing, never as a report", () => {
  for (const status of [412, 409, 404, 403, 422, 500]) {
    const outcome = recordMutationFailure({ status }, "observation");
    assert.doesNotMatch(`${outcome.message} ${outcome.detail || ""}`, /referto/i, String(status));
  }
  assert.equal(recordMutationFailure({ status: 412 }, "observation").kind, "stale");
  assert.match(recordMutationFailure({ status: 412 }, "observation").message, /valore/);
  assert.match(recordMutationFailure({ status: 412 }, "encounter").message, /accesso/);
  assert.equal(recordMutationFailure({ status: 404 }, "observation").kind, "gone");
  assert.equal(recordMutationFailure({ status: 422 }, "encounter").kind, "invalid");
  assert.equal(recordMutationFailure({ name: "TypeError" }, "observation").kind, "uncertain");
});

test("RV-CS CS-C05-01: only a real duplicate (RESOURCE_CONFLICT) is reported as an allergy already recorded", () => {
  assert.equal(assertionFailure({ status: 409, code: "RESOURCE_CONFLICT" }, "allergies").kind, "duplicate");
  const state = assertionFailure({ status: 409, code: "INVALID_STATE_TRANSITION" }, "allergies");
  assert.equal(state.kind, "conflict");
  assert.doesNotMatch(state.message, /già registrata/);
  assert.match(state.message, /non è stat[ao] registrat[ao]/);
});

test("RV-CS CS-C05-02 / RV-SEC C05-S6: a response that may follow a committed write is an uncertain outcome", () => {
  for (const status of [502, 503, 504]) {
    assert.equal(reportMutationFailure({ status }, "draft").kind, "uncertain", String(status));
    assert.equal(recordMutationFailure({ status }, "observation").kind, "uncertain", String(status));
  }
  for (const action of ["create", "upload"]) assert.equal(reportMutationFailure({ status: 500 }, action).kind, "uncertain", action);
  assert.equal(assertionFailure({ status: 500 }, "allergies").kind, "uncertain");
  // TA-C051-02 (EXT-C05-01, contract change): a 2xx with an unreadable body is a confirmed write, not an uncertain one,
  // and a 500 on an If-Match update is uncertain (reload to verify; a repeat cannot duplicate, it would get 412).
  assert.equal(reportMutationFailure({ status: 200 }, "upload").kind, "confirmed");  // 2xx with an unreadable body
  assert.equal(reportMutationFailure({ status: 500 }, "draft").kind, "uncertain");
  assert.equal(reportMutationFailure({ status: 500 }, "draft").retrySafe, false);
});
