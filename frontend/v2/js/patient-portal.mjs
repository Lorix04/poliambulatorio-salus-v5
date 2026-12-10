/** Patient portal UI state. Ownership is always derived by the backend. */
export function createPatientPortalController({ api }) {
  let profile = null;
  return {
    profile: () => profile,
    async loadProfile() {
      const result = await api.getOwnPatient();
      profile = { ...result.payload.data, etag: result.headers.get("ETag") };
      return profile;
    },
    async updateProfile(payload) {
      if (!profile?.etag) throw new Error("Carica prima il profilo corrente.");
      const result = await api.updateOwnPatient(payload, profile.etag);
      profile = { ...result.payload.data, etag: result.headers.get("ETag") };
      return profile;
    },
    invite: (patientPublicId, reasonCode) => api.invitePatientPortal(patientPublicId, reasonCode),
    revoke: (patientPublicId, reasonCode) => api.revokePatientPortal(patientPublicId, reasonCode),
    relink: (patientPublicId, reasonCode) => api.relinkPatientPortal(patientPublicId, reasonCode),
  };
}
