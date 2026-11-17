const SECTIONS = Object.freeze([
  { id: "catalog", capability: "catalog.read" },
  { id: "patients", capability: "patient.read.demographics" },
  { id: "organization-admin", capability: "organization.manage" },
  { id: "staff-admin", capability: "staff.manage" },
]);

/** UX projection only: every API request remains backend-authorized. */
export function availableMasterDataSections(store) {
  return SECTIONS
    .filter(({ capability }) => store.hasCapability(capability))
    .map(({ id }) => id);
}
