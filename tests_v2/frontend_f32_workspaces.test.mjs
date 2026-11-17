import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import { createApiClient } from "../frontend/v2/js/api-client.mjs";
import { matchRoute, ROUTES } from "../frontend/v2/js/router.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F32 route catalog isolates role workspaces", () => {
  const expectations = new Map([
    ["/app/doctor/today", "DOCTOR"], ["/app/nurse/today", "NURSE"],
    ["/app/auditor/audit", "AUDITOR"], ["/app/manager/organization", "HEALTH_MANAGER"],
    ["/administration/users", "SYSADMIN"],
  ]);
  for (const [path, role] of expectations) assert.equal(matchRoute(path).role, role);
  assert.equal(matchRoute("/app/doctor/encounters/enc-1/observations").name, "doctor-observations");
  assert.equal(matchRoute("/administration/users/user-1/assignment").name, "administration-user-assignment");
  assert.equal(new Set(ROUTES.map(([path]) => path)).size, ROUTES.length);
});

test("patient safety banner is shared, textual and responsive", async () => {
  const [components, pages, css] = await Promise.all([
    read("../frontend/v2/js/components.mjs"), read("../frontend/v2/js/clinical-pages.mjs"), read("../frontend/v2/styles/pages.css"),
  ]);
  assert.match(components, /patientSafetyBanner/);
  assert.match(components, /Data di nascita/);
  assert.match(components, /Attività assegnata/);
  assert.match(pages, /getEncounter\(id\)[\s\S]*getDossier\(encounter\.patient\.public_id\)/);
  assert.match(css, /patient-safety-banner/);
  assert.match(css, /max-width:47\.99rem/);
});

test("audit UI is paginated metadata, with canonical JSON export", async () => {
  const governance = await read("../frontend/v2/js/governance-pages.mjs");
  assert.match(governance, /page_size: 25/);
  assert.match(governance, /payload\.links\?\.next/);
  assert.match(governance, /application\/json/);
  assert.match(governance, /Esporta JSON/);
  assert.doesNotMatch(governance, /JSON\.stringify\(result\.payload\.items/);
  assert.doesNotMatch(governance, /CSV|text\/csv/);
});

test("administration UI preserves single-role and metadata-only session rules", async () => {
  const [admin, shells] = await Promise.all([
    read("../frontend/v2/js/administration-pages.mjs"), read("../frontend/v2/js/shells.mjs"),
  ]);
  assert.match(admin, /Cambia assegnazione/);
  assert.match(admin, /Revoca tutte le sessioni/);
  assert.match(admin, /listAdminUserSessions/);
  assert.match(admin, /payload\.links\?\.next/);
  assert.match(admin, /non sceglie la password/);
  assert.doesNotMatch(admin + shells, /Aggiungi ruolo|Cambia ruolo|role.switch|eligible.roles/i);
  assert.doesNotMatch(admin, /token_hash|csrf_token|password_hash/);
  const sysadminNav = shells.match(/SYSADMIN: \[\[.*\]\],/)?.[0] || "";
  assert.doesNotMatch(sysadminNav, /patient|appointment|encounter|report/i);
});

test("API client sends patient create without inventing an organization and exposes scoped F32 projections", async () => {
  const calls = [];
  const api = createApiClient({ getCsrfToken: () => "csrf", fetchImpl: async (path, options) => {
    calls.push({ path, options });
    return { ok: true, status: 200, json: async () => ({ data: {} }), headers: new Headers() };
  } });
  await api.createPatient({ first_name: "Ada", last_name: "Rossi", date_of_birth: "1990-01-01" });
  await api.governancePractitioners();
  await api.getProvisioningOptions();
  assert.equal(JSON.parse(calls[0].options.body).organization_public_id, undefined);
  assert.equal(calls[1].path, "/api/v2/governance/practitioners?page=1");
  assert.equal(calls[2].path, "/api/v2/admin/provisioning-options");
});

test("F32 workspaces expose bounded reports, documents and governance actions", async () => {
  const [clinical, governance, client] = await Promise.all([
    read("../frontend/v2/js/clinical-pages.mjs"),
    read("../frontend/v2/js/governance-pages.mjs"),
    read("../frontend/v2/js/api-client.mjs"),
  ]);
  assert.match(clinical, /encounter\.public_id/);
  assert.match(clinical, /uploadDocument/);
  assert.match(clinical, /downloadDocument/);
  assert.match(clinical, /payload\.links\?\.next/);
  assert.match(clinical, /createClinicalAssertion/);
  assert.match(clinical, /startEncounter/);
  assert.match(clinical, /completeEncounter/);
  assert.match(governance, /listSpecialties/);
  assert.match(governance, /listStaff/);
  assert.match(governance, /publishPrivacyNotice/);
  assert.match(client, /encounter_public_id/);
});
