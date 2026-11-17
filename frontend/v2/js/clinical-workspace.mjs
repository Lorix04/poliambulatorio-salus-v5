export function createClinicalWorkspace({ api }) {
  let selected = null;

  return {
    selected: () => selected,
    async list() {
      const result = await api.listEncounters();
      return result.payload.items;
    },
    async load(publicId) {
      const result = await api.getEncounter(publicId);
      selected = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selected;
    },
    async checkIn(appointment) {
      return api.checkInAppointment(appointment.public_id, appointment.etag);
    },
    async start() {
      if (!selected) throw new Error("Seleziona un accesso clinico.");
      const result = await api.startEncounter(selected.public_id, selected.etag);
      selected = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selected;
    },
    async complete() {
      if (!selected) throw new Error("Seleziona un accesso clinico.");
      const result = await api.completeEncounter(selected.public_id, selected.etag);
      selected = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selected;
    },
    dossier: (patientPublicId) => api.getDossier(patientPublicId),
    async recordObservation(payload) {
      if (!selected || selected.status !== "IN_PROGRESS") throw new Error("L’accesso clinico deve essere in corso.");
      return api.createObservation(selected.public_id, payload);
    },
  };
}
