// C10.2 C: owner decision D-C101-04 — one label, «Verifica accessi», for the reason VERIFICA_ACCESSI in both registers
// (SysAdmin security register and Auditor register). Only the words shown change: the code, the filters, what each role
// sees and the export content stay as they are.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import { reasonWords } from "../frontend/v2/js/audit-registry.mjs";
import * as security from "../frontend/v2/js/administration-security.mjs";

test("D-C101-04: the same reason has the same words in the Auditor and in the SysAdmin register", () => {
  assert.equal(reasonWords("VERIFICA_ACCESSI"), "Verifica accessi");
  assert.equal(security.reasonText("VERIFICA_ACCESSI"), "Verifica accessi");
  assert.equal(reasonWords("VERIFICA_ACCESSI"), security.reasonText("VERIFICA_ACCESSI"));
});

test("D-C101-04: codes, export reason placeholder and the server's recognised reasons are unchanged", () => {
  const governance = fs.readFileSync(new URL("../frontend/v2/js/governance-pages.mjs", import.meta.url), "utf8");
  assert.match(governance, /name:'reason_code',required:true,pattern:'\[A-Z0-9_\]\{1,64\}'/);
  assert.match(governance, /placeholder:'VERIFICA_ACCES/);
  const projection = fs.readFileSync(new URL("../app/v2/audit/projection.py", import.meta.url), "utf8");
  assert.match(projection, /EVENT_REASONS = \{"AUDIT_EXPORT_CREATED": frozenset\(\{"VERIFICA_ACCESSI"\}\)\}/);
  assert.equal(reasonWords("UNCODED_REASON"), "Motivo scritto a mano o non riconosciuto: non mostrato");
});
