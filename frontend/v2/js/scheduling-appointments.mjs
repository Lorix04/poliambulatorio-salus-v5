const VIEWS = Object.freeze([
  { id: "availability", capability: "appointment.search" },
  { id: "book", capability: "appointment.create" },
  { id: "appointments", capabilities: ["appointment.create", "appointment.manage"] },
]);
import { collectAllPages, normalizePage } from "./pagination-state.mjs";

/** UX projection only; the API remains the authorization boundary. */
export function availableSchedulingViews(store) {
  return VIEWS.filter((view) => (
    view.capability ? store.hasCapability(view.capability) : view.capabilities.some((code) => store.hasCapability(code))
  )).map((view) => view.id);
}

export function patientAppointmentError(error) {
  if (error?.code === "BOOKING_WINDOW_CLOSED") {
    return "Puoi modificare l’appuntamento fino a 24 ore prima della visita. Per assistenza contatta la segreteria.";
  }
  // C04 D4: the panel behind the dialog is refreshed when the chosen time is taken meanwhile.
  if (error?.code === "SLOT_ALREADY_BOOKED") return "Questo orario non è più disponibile: ti mostriamo le disponibilità aggiornate.";
}

export function describeSlotAlternatives(slots) {
  const groups = new Map();
  for (const slot of slots) {
    const key = JSON.stringify([slot.starts_at, slot.ends_at, slot.practitioner_public_id,
      slot.location_public_id, slot.healthcare_service_public_id]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(slot.slot_id);
  }
  const descriptions = new Map();
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    group.forEach((id, index) => descriptions.set(id, `Opzione ${index + 1} di ${group.length} · stesso orario`));
  }
  return descriptions;
}

// C04 D4 (C04-F19): assignRoom omits slot_id, so the server assigns the first free compatible room at commit
// (AppointmentService._candidate with slot_id=None). app.mjs enables it for the PATIENT role only.
export function createSchedulingController({ api, assignRoom = false }) {
  let selectedSlot = null;
  let selectedAppointment = null;
  let bookingKey = null;
  let bookingBody = null;
  let bookingPending = false;
  let searchGeneration = 0;

  return {
    selectedSlot: () => selectedSlot,
    selectedAppointment: () => selectedAppointment,
    async search(filters) {
      const generation = ++searchGeneration;
      const result = await api.searchAvailability(filters);
      if (generation !== searchGeneration) throw new DOMException("Superseded", "AbortError");
      selectedSlot = result.payload.items?.[0] ?? null;
      return result.payload.items ?? [];
    },
    async first(filters) {
      const generation = ++searchGeneration;
      const slot = await api.firstAvailable(filters);
      if (generation !== searchGeneration) throw new DOMException("Superseded", "AbortError");
      selectedSlot = slot;
      return selectedSlot;
    },
    selectSlot(slot) { selectedSlot = slot; },
    invalidateSlot() { ++searchGeneration; selectedSlot = null; },
    async book(patientPublicId) {
      if (bookingPending) throw new Error("Prenotazione già in corso.");
      if (!selectedSlot) throw new Error("Seleziona prima uno slot disponibile.");
      const body = {
        service_public_id: selectedSlot.healthcare_service_public_id,
        location_public_id: selectedSlot.location_public_id,
        practitioner_public_id: selectedSlot.practitioner_public_id,
        starts_at: selectedSlot.starts_at,
      };
      if (!assignRoom) body.slot_id = selectedSlot.slot_id;
      if (patientPublicId) body.patient_public_id = patientPublicId;
      const fingerprint = JSON.stringify(body);
      if (fingerprint !== bookingBody) { bookingKey = null; bookingBody = fingerprint; }
      bookingKey ??= globalThis.crypto.randomUUID();
      bookingPending = true;
      try {
      const result = await api.createAppointment(body, bookingKey);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      bookingKey = null;
      selectedSlot = null;
      return selectedAppointment;
      } finally { bookingPending = false; }
    },
    async list(page = 1, pageSize = 25, filters = {}) {
      const result = await api.listAppointments({ ...filters, page, page_size: pageSize });
      return normalizePage(result.payload, page);
    },
    async listAll(filters = {}) {
      return (await collectAllPages((page, pageSize) => api.listAppointments({ ...filters, page, page_size: pageSize }))).items;
    },
    async load(publicId) {
      const result = await api.getAppointment(publicId);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    async cancel(reasonCode) {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      const result = await api.cancelAppointment(selectedAppointment.public_id, reasonCode, selectedAppointment.etag);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    async noShow(reasonCode) {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      const result = await api.markNoShow(selectedAppointment.public_id, reasonCode, selectedAppointment.etag);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    async closeAdministratively(reasonCode) {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      const result = await api.closeAppointmentAdministratively(selectedAppointment.public_id, reasonCode, selectedAppointment.etag);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    // C03.1 F10 / ADR-044 D1: the If-Match ETag and the bound patient protect against a stale screen or a wrong row.
    async rectifyCheckIn(reasonCode, patientPublicId) {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      const result = await api.rectifyCheckIn(selectedAppointment.public_id, { reason_code: reasonCode, patient_public_id: patientPublicId }, selectedAppointment.etag);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
    async checkIn() {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      const result = await api.checkInAppointment(selectedAppointment.public_id, selectedAppointment.etag);
      selectedAppointment = null;
      return result.payload.data;
    },
    async reschedule(reasonCode) {
      if (!selectedAppointment?.etag) throw new Error("Carica prima la visita corrente.");
      if (!selectedSlot) throw new Error("Seleziona prima il nuovo slot.");
      const body = {
        starts_at: selectedSlot.starts_at,
        practitioner_public_id: selectedSlot.practitioner_public_id,
        reason_code: reasonCode,
      };
      if (!assignRoom) body.slot_id = selectedSlot.slot_id;
      const result = await api.rescheduleAppointment(selectedAppointment.public_id, body, selectedAppointment.etag);
      selectedAppointment = { ...result.payload.data, etag: result.headers.get("ETag") };
      return selectedAppointment;
    },
  };
}
