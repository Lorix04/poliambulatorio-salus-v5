// C07 final closure EXT-C07-05: the JS credential summary and the server aggregate read ONE case table
// (tests_v2/c07f_credential_cases.json, also read by tests_v2/test_c07f_governance_kpis.py), so the two cannot diverge.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { credentialSummary } from "../frontend/v2/js/manager-logic.mjs";

const table = JSON.parse(readFileSync(new URL("./c07f_credential_cases.json", import.meta.url), "utf8"));
const category = (s) => (s.expired ? "expired" : s.notInForce ? "not_in_force" : s.expiring ? "expiring"
  : s.unverified ? "unverified" : s.without ? "without" : "in_force");

test("EXT-C07-05 shared case table: the JS summary gives the expected category for every case", () => {
  assert.ok(table.cases.length >= 20);
  for (const item of table.cases) {
    assert.equal(category(credentialSummary([{ credentials: item.credentials }], table.today, table.horizon_days)), item.expected, item.name);
  }
});
