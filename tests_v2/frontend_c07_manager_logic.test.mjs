// C07-T8 Health Manager overview: indicator definitions as pure functions (Europe/Rome calendar days, no DOM).
import assert from "node:assert/strict";
import test from "node:test";
import { addDays, credentialSummary, expiringLongitudinal, romeDay } from "../frontend/v2/js/manager-logic.mjs";

test("C07-T8 romeDay is the Europe/Rome calendar day, also around midnight UTC and DST changes", () => {
  assert.equal(romeDay(new Date("2026-12-13T22:59:59Z")), "2026-12-13");   // 23:59:59 in Rome (CET)
  assert.equal(romeDay(new Date("2026-12-13T23:00:00Z")), "2026-12-14");   // midnight in Rome
  assert.equal(romeDay(new Date("2026-07-01T21:59:59Z")), "2026-07-01");   // CEST
  assert.equal(romeDay(new Date("2026-07-01T22:00:00Z")), "2026-07-02");
  assert.equal(romeDay(new Date("2026-03-29T01:30:00Z")), "2026-03-29");   // spring-forward day
  assert.equal(romeDay(new Date("2026-10-25T00:30:00Z")), "2026-10-25");   // fall-back day (02:30 CEST)
});

test("C07-T8 addDays crosses months, years and DST without drifting", () => {
  assert.equal(addDays("2026-12-13", 30), "2027-01-12");
  assert.equal(addDays("2026-03-01", 30), "2026-03-31");
  assert.equal(addDays("2026-03-29", -1), "2026-03-28");
});

const pr = (...credentials) => ({ credentials });
// The server always sends `verified` (governance/api.py credentials payload); these cases are about dates and status.
const c = (valid_until, status = "VALID") => ({ valid_until, status, verified: true });

test("C07-T8 credentials: judged on the current credential (latest end, as the Practitioners list shows); expired = status EXPIRED or ended before today; expiring = ends today..today+30; counted per practitioner", () => {
  const today = "2026-12-13";
  const rows = [
    pr(c("2026-12-12")),                       // ended yesterday → expired
    pr(c("2027-06-01", "EXPIRED")),            // marked expired by the registry → expired
    pr(c("2026-12-13")),                       // ends today → expiring (still valid today)
    pr(c("2027-01-12")),                       // today + 30 → expiring
    pr(c("2027-01-13")),                       // today + 31 → valid
    pr(),                                      // no credential → neither
    pr(c("2026-12-01"), c("2026-12-20")),      // old credential ended, current one ends in 7 days → expiring (RV01-4)
    pr(c("2026-12-20T10:00:00+01:00")),        // datetime value → its Rome day
    pr(c("2026-01-01", "EXPIRED"), c("2028-01-01")),   // renewed: the expired predecessor does not count (RV01-4)
    pr(c("2026-12-12T23:30:00Z")),             // Rome day 2026-12-13 = today → expiring, not expired (RV06-03)
    pr(c("2027-01-12T23:30:00Z")),             // Rome day 2027-01-13 = today + 31 → valid (RV06-03)
  ];
  assert.deepEqual(credentialSummary(rows, today), { expired: 2, expiring: 5, without: 1, notInForce: 0, unverified: 0, total: 11 });
});

// INT-03: a credential is in force on a day when the server would accept it for booking eligibility
// (scheduling/service.py compute_slots loads status VALID with verified_at set, then _eligible checks
// valid_from <= day <= valid_until). RV-C07-07 F5: `verified` IS an eligibility condition, so a VALID but unverified
// credential is not in force and is counted separately ("unverified"), never hidden; a missing status or verification
// flag never counts as in force (missing status -> notInForce, missing flag -> unverified; RV-C07-08 N6). The model has no credential type (issuer and number only).
const v = (valid_from, valid_until, status = "VALID", verified = true) => ({ valid_from, valid_until, status, verified });

test("INT-03 credentials: future, pending, revoked, unverified, renewed in advance or with a gap", () => {
  const today = "2026-12-13";
  const cases = [
    [pr(v("2027-01-01", "2028-01-01")), "notInForce"],                                   // only a future credential
    [pr(v("2026-01-01", "2027-06-01", "PENDING")), "notInForce"],                        // registry status not VALID
    [pr(v("2026-01-01", "2028-01-01", "REVOKED")), "notInForce"],                        // revoked, end in the future
    [pr(v("2026-01-01", "2026-06-01"), v("2027-01-01", "2028-01-01")), "expired"],       // lapsed, renewal starts later
    [pr(v("2026-01-01", "2026-12-20"), v("2026-12-21", "2028-01-01")), "valid"],         // renewed in advance, contiguous
    [pr(v("2026-01-01", "2026-12-20"), v("2026-12-23", "2028-01-01")), "expiring"],      // renewal leaves a gap
    [pr(v("2026-01-01", "2026-12-20"), v("2026-12-21", "2028-01-01", "REVOKED")), "expiring"],   // revoked renewal does not extend
    [pr(v("2026-01-01", "2028-01-01", "REVOKED"), v("2026-01-01", "2026-12-20")), "expiring"],   // in force via the VALID one only
    [pr(v("2026-01-01", "2028-01-01", "VALID", false)), "unverified"],                   // dates in force, not verified: not bookable
    [pr(v("2026-01-01", "2026-12-20"), v("2026-12-21", "2028-01-01", "VALID", false)), "expiring"],   // unverified renewal does not extend
    [pr(v("2026-01-01", "2028-01-01", "VALID", false), v("2026-01-01", "2026-12-20")), "expiring"],   // bookable only via the verified one
    [pr(v("2026-01-01", "2028-01-01", null)), "notInForce"],                             // missing status: unknown, not VALID
    [pr(v("2026-01-01", "2028-01-01", "VALID", null)), "unverified"],                    // missing verification: not verified
    [pr(v("2026-12-13", "2028-01-01")), "valid"],                                        // starts today
    [pr(v("2026-12-14", "2028-01-01")), "notInForce"],                                   // starts tomorrow
  ];
  for (const [row, expected] of cases) {
    const s = credentialSummary([row], today);
    const got = s.expired ? "expired" : s.notInForce ? "notInForce" : s.expiring ? "expiring" : s.unverified ? "unverified" : s.without ? "without" : "valid";
    assert.equal(got, expected, JSON.stringify(row));
  }
});

const rel = (scope, status, valid_until) => ({ scope, status, valid_until });

test("C07-T8 longitudinal relationships ending within 30 days: ACTIVE, LONGITUDINAL, now < valid_until <= now+30d", () => {
  const now = Date.parse("2026-12-13T10:00:00Z");
  const rows = [
    rel("LONGITUDINAL", "ACTIVE", "2026-12-14T10:00:00Z"),   // counted
    rel("LONGITUDINAL", "ACTIVE", "2027-01-12T10:00:00Z"),   // exactly now + 30 days → counted
    rel("LONGITUDINAL", "ACTIVE", "2027-01-12T10:00:01Z"),   // beyond 30 days
    rel("LONGITUDINAL", "ACTIVE", "2026-12-13T09:59:59Z"),   // already ended (status not yet refreshed)
    rel("LONGITUDINAL", "ACTIVE", "2026-12-13T10:00:00Z"),   // ends exactly now → not counted (RV06 M14)
    rel("LONGITUDINAL", "REVOKED", "2026-12-14T10:00:00Z"),
    rel("FOLLOW_UP", "ACTIVE", "2026-12-14T10:00:00Z"),
    rel("LONGITUDINAL", "ACTIVE", null),                     // no end date
  ];
  assert.equal(expiringLongitudinal(rows, now), 2);
});
