// C04.1 F49: the Patient access log keeps the own reads («Tu») and filters them server-side:
// Operatori (default) / Personali / Tutti; a filter change restarts from page 1.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { ACCESS_LOG_FILTERS, accessCountText, accessRowView } from "../frontend/v2/js/patient-privacy-logic.mjs";

const workflow = readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");

test("the API client sends the actor filter and defaults to the operators", async () => {
  const paths = [];
  const api = createApiClient({ getCsrfToken: () => "c", fetchImpl: async (path) => {
    paths.push(path);
    return { ok: true, status: 200, json: async () => ({ items: [], total: 0 }), headers: new Map() };
  } });
  await api.listOwnAccessLog();
  await api.listOwnAccessLog(2, 25, "own");
  assert.equal(paths[0], "/api/v2/patients/me/access-log?page=1&page_size=25&actor=staff");
  assert.equal(paths[1], "/api/v2/patients/me/access-log?page=2&page_size=25&actor=own");
});

test("three filters, operators first; the own reads stay labelled «Tu»", () => {
  assert.deepEqual(ACCESS_LOG_FILTERS.map((f) => [f.value, f.label]), [["staff", "Operatori"], ["own", "Personali"], ["all", "Tutti"]]);
  assert.equal(accessRowView({ actor_role: "PATIENT", event_code: "REPORT_READ", own: true }).subject, "Tu"); // C04.2 F49 adaptation: «Tu» needs the server flag
});

test("the count names what the active filter lists", () => {
  assert.equal(accessCountText(1, "staff"), "1 accesso degli operatori");
  assert.equal(accessCountText(3, "staff"), "3 accessi degli operatori");
  assert.equal(accessCountText(1, "own"), "1 tua consultazione");
  assert.equal(accessCountText(2, "own"), "2 tue consultazioni");
  assert.equal(accessCountText(0, "all"), "0 registrazioni consultabili");
});

test("the page offers the filter as a pressed-state group and reloads from page 1", () => {
  assert.match(workflow, /ACCESS_LOG_FILTERS/);
  assert.match(workflow, /"aria-label": "Filtra accessi"/);
  assert.match(workflow, /api\.listOwnAccessLog\(page, size, actor\)/);
});
