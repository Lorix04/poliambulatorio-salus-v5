// C09.1 decision C09-Q01, option B: the filters of the Auditor offer the administrative resources and events the server now
// returns (app/v2/audit/scope.py). The same rule as the server: site types for every Auditor, organization-only types for the
// organization Auditor, never identity targets nor global catalogue rows (a filter on them would always be empty).
import assert from "node:assert/strict";
import test from "node:test";

const SITE_ADMIN = ["PractitionerRole", "PractitionerService", "AvailabilityTemplate", "AvailabilityException", "ClosureDay", "ScheduleBlock", "ReportVersion", "EncounterParticipant"];
const ORG_ADMIN = ["Practitioner", "ProfessionalCredential", "PatientAccountLink", "ClinicalCode"];
const NEVER = ["User", "Session", "UserRole", "Specialty"];

test("C09.1 Q01: the site Auditor is offered the administrative types that record its site, and no organization-only one", async () => {
  const { reachableTargets } = await import("../frontend/v2/js/audit-registry.mjs");
  const site = reachableTargets(false);
  for (const type of SITE_ADMIN) assert.ok(site.includes(type), type);
  for (const type of [...ORG_ADMIN, ...NEVER]) assert.ok(!site.includes(type), type);
});

test("C09.1 Q01: the organization Auditor is offered every provable type, never identity or global catalogue", async () => {
  const { reachableTargets } = await import("../frontend/v2/js/audit-registry.mjs");
  const org = reachableTargets(true);
  for (const type of [...SITE_ADMIN, ...ORG_ADMIN]) assert.ok(org.includes(type), type);
  for (const type of NEVER) assert.ok(!org.includes(type), type);
  assert.equal(new Set(org).size, org.length);
});

test("C09.1 Q01: the events of the new resources are offered with the same split", async () => {
  const { reachableEvents } = await import("../frontend/v2/js/audit-registry.mjs");
  const codes = (orgWide) => reachableEvents(orgWide).flatMap(([, list]) => list);
  const site = codes(false), org = codes(true);
  for (const code of ["PRACTITIONER_ROLE_CREATED", "PRACTITIONER_SERVICE_CREATED", "AVAILABILITY_TEMPLATE_CREATED", "AVAILABILITY_TEMPLATE_DEACTIVATED",
    "AVAILABILITY_EXCEPTION_CREATED", "AVAILABILITY_EXCEPTION_DEACTIVATED", "CLOSURE_DAY_CREATED", "CLOSURE_DAY_REVOKED", "SCHEDULE_BLOCK_CREATED",
    "SCHEDULE_BLOCK_CANCELLED", "ENCOUNTER_PARTICIPANT_ASSIGNED", "ENCOUNTER_PARTICIPANT_ENDED"]) {
    assert.ok(site.includes(code), code); assert.ok(org.includes(code), code);
  }
  for (const code of ["PRACTITIONER_CREATED", "PROFESSIONAL_CREDENTIAL_CREATED", "PATIENT_ACCOUNT_LINK_CREATED", "PATIENT_ACCOUNT_LINK_ACTIVATED",
    "PATIENT_ACCOUNT_LINK_REVOKED", "PATIENT_ACCOUNT_LINK_RELINK_ISSUED", "PATIENT_ACCOUNT_LINK_RELINKED", "CLINICAL_CODE_CREATED"]) {
    assert.ok(!site.includes(code), code); assert.ok(org.includes(code), code);
  }
  for (const code of ["USER_CREATED", "USER_ROLE_ASSIGNED", "SESSION_REVOKED", "SPECIALTY_CREATED", "AUDIT_QUERY", "AUDIT_EXPORT_CREATED"]) assert.ok(!org.includes(code), code);
  assert.equal(new Set(org).size, org.length);
});

test("C09.1 Q01: every newly reachable type has an Italian name", async () => {
  const { targetName } = await import("../frontend/v2/js/governance-pages.mjs");
  for (const type of [...SITE_ADMIN, ...ORG_ADMIN]) assert.notEqual(targetName(type), type, type);
});

test("C09.1 EXT-C09-03: the reason suggested by the export page has its words in the register", async () => {
  const { reasonWords } = await import("../frontend/v2/js/audit-registry.mjs");
  assert.notEqual(reasonWords("VERIFICA_ACCESSI"), reasonWords("NO_SUCH_CODE"));
});

test("C09.1 review F12: the portal invitation, recorded on the patient account link, is offered to the organization Auditor only", async () => {
  // app/v2/patients/service.py writes INVITATION_CREATED with target PatientAccountLink, readable by the organization Auditor.
  const { reachableEvents } = await import("../frontend/v2/js/audit-registry.mjs");
  const group = (orgWide, name) => (reachableEvents(orgWide).find(([label]) => label === name) || [null, []])[1];
  assert.ok(group(true, "Collegamenti account paziente").includes("INVITATION_CREATED"));
  assert.ok(!reachableEvents(false).flatMap(([, list]) => list).includes("INVITATION_CREATED"));
});
