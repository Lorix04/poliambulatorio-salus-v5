/** Reception workflow state; API authorization remains authoritative. */
import { collectAllPages, normalizePage } from "./pagination-state.mjs";
import { closureQueueQuery } from "./reception-logic.mjs";

export function createReceptionController({ api }) {
  let selectedPatient = null;
  let selectedAppointment = null;

  return {
    selectedPatient: () => selectedPatient,
    async searchPatients(query = "") {
      return (await this.patientPage(query, 1)).items;
    },
    async patientPage(query = "", page = 1, pageSize = 25, { status, sort } = {}) {
      const result = await api.listPatients({ q: query || undefined, page, page_size: pageSize, status, sort });
      return normalizePage(result.payload, page);
    },
    async allPatients(query = "") {
      return (await collectAllPages((page, pageSize) => api.listPatients({ q: query || undefined, page, page_size: pageSize }))).items;
    },
    async loadPatient(publicId) {
      const result = await api.getPatient(publicId);
      selectedPatient = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedPatient;
    },
    async createPatient(payload) {
      const result = await api.createPatient(payload);
      selectedPatient = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedPatient;
    },
    async updatePatient(payload) {
      if (!selectedPatient?.etag) throw new Error("Carica prima il paziente corrente.");
      const result = await api.updatePatient(selectedPatient.public_id, payload, selectedPatient.etag);
      selectedPatient = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedPatient;
    },
    async todayAgenda(localDate) {
      return (await collectAllPages((page, pageSize) => api.listReceptionAgenda({ local_date: localDate, page, page_size: pageSize }))).items;
    },
    // C03.1 S6: one page of the server closure queue (scope "today" or "backlog"), with patient name from the projection.
    async closureQueue(scope, today, { page = 1, pageSize = 25, locationPublicId } = {}) {
      const result = await api.listReceptionAgenda({ ...closureQueueQuery(scope, today, locationPublicId), page, page_size: pageSize });
      return normalizePage(result.payload, page);
    },
    async closureCount(today) {
      const result = await api.listReceptionAgenda({ ...closureQueueQuery("all", today), page: 1, page_size: 1 });
      return normalizePage(result.payload, 1).total;
    },
    async todayAppointments(localDate) {
      return (await collectAllPages((page, pageSize) => api.listAppointments({ local_date: localDate, page, page_size: pageSize }))).items;
    },
    async appointmentPage(localDate, page = 1, pageSize = 25) {
      const result = await api.listAppointments({ local_date: localDate, page, page_size: pageSize });
      return normalizePage(result.payload, page);
    },
    async loadAppointment(publicId) {
      const result = await api.getAppointment(publicId);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    async checkInSelected() {
      if (!selectedAppointment?.etag) throw new Error("Seleziona prima una visita.");
      const result = await api.checkInAppointment(selectedAppointment.public_id, selectedAppointment.etag);
      selectedAppointment = null;
      return result.payload.data;
    },
  };
}
