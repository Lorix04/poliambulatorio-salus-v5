// C10.1 C10-D1: the SysAdmin security register must name the export reason and let the export event be filtered.
import test from "node:test";
import assert from "node:assert/strict";

const security = await import("../frontend/v2/js/administration-security.mjs");

test("C10-D1 the export reason VERIFICA_ACCESSI is shown in words", () => {
  assert.equal(security.reasonText("VERIFICA_ACCESSI"), "Verifica accessi");
});

test("C10-D1 unknown, server-masked and empty reasons stay cautious (no recorded value repeated)", () => {
  assert.equal(security.reasonText("UNCODED_REASON"), "Altro motivo");
  assert.equal(security.reasonText("QUALCOSA_DI_NUOVO"), "Altro motivo");
  assert.equal(security.reasonText("testo libero storico del 2025"), "Altro motivo");
  assert.equal(security.reasonText(null), "—");
  assert.equal(security.reasonText(""), "—");
});

test("C10-D1 the event filter offers AUDIT_EXPORT_CREATED with an Italian label", () => {
  assert.ok(security.SECURITY_FILTER_EVENTS.includes("AUDIT_EXPORT_CREATED"));
  assert.equal(security.securityEventName("AUDIT_EXPORT_CREATED"), "Esportazione audit");
  // the other events keep their place and words (negative control: no event was dropped or renamed)
  assert.ok(security.SECURITY_FILTER_EVENTS.includes("AUDIT_QUERY"));
  assert.equal(security.securityEventName("AUDIT_QUERY"), "Consultazione registro");
  assert.equal(new Set(security.SECURITY_FILTER_EVENTS).size, security.SECURITY_FILTER_EVENTS.length);
});
