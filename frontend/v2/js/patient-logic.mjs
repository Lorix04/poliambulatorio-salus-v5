// C04: pure rules of the Patient portal pages (no DOM), covered by tests_v2/frontend_c04_patient_*.test.mjs.

import { busyText, commandOutcome } from "./manager-logic.mjs";

const ROME_TZ = "Europe/Rome";
const hourPart = new Intl.DateTimeFormat("en-GB", { timeZone: ROME_TZ, hour: "2-digit", hourCycle: "h23" });

/** C04 D1 (C031-BL-P1): time-of-day greeting in Rome time. Night hours (before 05:00) keep «Buonasera». */
export function patientGreeting(now = Date.now(), firstName = null) {
  const hour = Number(hourPart.format(new Date(now)));
  const salutation = hour >= 5 && hour < 13 ? "Buongiorno" : hour >= 13 && hour < 18 ? "Buon pomeriggio" : "Buonasera";
  const first = String(firstName || "").trim().split(/\s+/)[0];
  return first ? `${salutation}, ${first}` : salutation;
}

// C10.2 A (D-C101-01 B): the server clock decides the 24-hour window; these only bound the automatic re-reads.
export const PATIENT_WINDOW_LIMITS = Object.freeze({
  afterThresholdMs: 1000,      // the window is still open AT closes_at (>= 24 h): re-read one second after it
  maxAutomaticReads: 3,        // timer re-reads per page load; a return to the tab or «Aggiorna» are separate
  returnThrottleMs: 15000,     // at most one re-read per 15 s when the tab becomes visible again
  maxTimerMs: 2147483647,      // setTimeout limit: a farther threshold gets no timer (the tab return still re-reads)
});
const WINDOW_CLOSED_TEXT = "Mancano meno di 24 ore alla visita: per spostarla o annullarla contatta la segreteria del centro.";
/** C10.2.1 Q-C102-03 A: BOOKED and the server instant has reached the start. No no-show is inferred, the status is the server's. */
export const PATIENT_STARTED_TEXT = "L’orario previsto per la visita è stato raggiunto. Contatta la segreteria del centro.";
/** C10.2.1 Q-C102-01 B: neutral wording, the Patient DTO does not say who changed the visit (DECISIONS_C10_2_1 D-C1021-04). */
export const PATIENT_STALE_TEXT = "L’appuntamento è stato aggiornato. Ricarica i dettagli prima di continuare.";
const WINDOW_UNKNOWN_TEXT = "Non è stato possibile verificare se la visita si può ancora spostare o annullare online. Premi «Aggiorna» per ricontrollare; se il problema continua, contatta la segreteria del centro.";
// api-client aborts a request on navigation (AbortError) or after 15 s (AbortSignal.timeout -> TimeoutError).
const TRANSPORT_ABORTS = new Set(["AbortError", "TimeoutError"]);

/** C04 D4 (C04-F19): one row per bookable time. Slots that differ only by room are the same choice for a patient:
 * the server assigns the first free compatible room at commit (AppointmentService._candidate with slot_id=None). */
export function uniquePatientSlots(slots) {
  const seen = new Set();
  return slots.filter((slot) => {
    const key = JSON.stringify([slot.starts_at, slot.ends_at, slot.practitioner_public_id, slot.location_public_id, slot.healthcare_service_public_id]);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** C04 D4 (C04-F18): what a failed booking means for the patient. The Idempotency-Key is kept until success, so an
 * unknown outcome (timeout, lost connection, 5xx) is retried safely: the server replays a booking already made. */
export function patientBookingOutcome(error) {
  if (error?.code === "SLOT_ALREADY_BOOKED") return { kind: "slot-taken", text: "Questo orario non è più disponibile: ti mostriamo le disponibilità aggiornate." };
  if (error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return { kind: "in-progress", text: "La prenotazione è ancora in elaborazione. Attendi qualche secondo e premi di nuovo «Conferma prenotazione»: non verrà duplicata." };
  if (commandOutcome(error) === "busy") return { kind: "in-progress", text: busyText("la prenotazione non è stata registrata") };
  if (TRANSPORT_ABORTS.has(error?.name) || error instanceof TypeError || Number(error?.status) >= 500) {
    return { kind: "unknown", text: "Non abbiamo ricevuto la conferma. Premi di nuovo «Conferma prenotazione»: la prenotazione non verrà duplicata." };
  }
  return { kind: "failed", text: "Prenotazione non riuscita. Riprova o contatta la segreteria del centro." };
}

/** C04 D5 (C04-F20) and C10.2 A (D-C101-01 B): what the Patient detail offers for a visit, from the server's answer only.
 * `row.patient_change_window` ({open, closes_at, evaluated_at}) is evaluated on the server clock with the same predicate as
 * the commands (appointments/service.py patient_change_open). The browser clock is never read: `refreshInMs` is the
 * remaining time as a difference of two server instants, plus one second, for a single re-read after the threshold.
 * Missing or malformed data is «unknown»: nothing is offered and the text asks to refresh, without claiming a closure. */
export function patientChangeWindow(row) {
  if (row?.status !== "BOOKED") return { allowed: false, reason: null, unknown: false, refreshInMs: null };
  const window = row.patient_change_window;
  const closes = Date.parse(window?.closes_at ?? "");
  const evaluated = Date.parse(window?.evaluated_at ?? "");
  const starts = Date.parse(row.starts_at ?? "");
  if (typeof window?.open !== "boolean" || !Number.isFinite(closes) || !Number.isFinite(evaluated) || !Number.isFinite(starts)) {
    return { allowed: false, reason: WINDOW_UNKNOWN_TEXT, unknown: true, refreshInMs: null };
  }
  // C10.2.1 Q-C102-03 A: two server instants decide it (inclusive: at the start the time «has been reached").
  if (evaluated >= starts) return { allowed: false, reason: PATIENT_STARTED_TEXT, unknown: false, refreshInMs: null };
  if (!window.open) return { allowed: false, reason: WINDOW_CLOSED_TEXT, unknown: false, refreshInMs: null };
  const delay = closes - evaluated + PATIENT_WINDOW_LIMITS.afterThresholdMs;
  return { allowed: true, reason: null, unknown: false, refreshInMs: delay >= 0 && delay <= PATIENT_WINDOW_LIMITS.maxTimerMs ? delay : null };
}

/** C10.2.1 Q-C102-01 B: whether a re-read of the visit differs from the reading the page was built on (version, ETag, start
 * instant, status). The page then suspends its commands until «Ricarica i dettagli» (no If-Match from an old reading). A failed
 * re-read is not a change (it is «unknown»). */
export function changedSince(loaded, fresh, freshEtag) {
  if (!loaded || !fresh) return false;
  if (fresh.version !== undefined && fresh.version !== loaded.version) return true;
  if (freshEtag && loaded.etag && freshEtag !== loaded.etag) return true;
  if (fresh.status !== undefined && fresh.status !== loaded.status) return true;
  return fresh.starts_at !== undefined && Date.parse(fresh.starts_at) !== Date.parse(loaded.starts_at);
}

/** C04 D5 (C04-F15): upcoming = BOOKED visits not yet started (soonest first); past = every other visit, newest first. */
export function appointmentTabs(rows, now = Date.now()) {
  const instant = new Date(now).valueOf();
  const time = (row) => new Date(row.starts_at).valueOf();
  const upcoming = rows.filter((row) => row.status === "BOOKED" && time(row) >= instant).sort((a, b) => time(a) - time(b));
  const past = rows.filter((row) => !upcoming.includes(row)).sort((a, b) => time(b) - time(a));
  const UPCOMING = ["Prossimi appuntamenti", upcoming];
  const PAST = ["Visite passate e annullate", past];
  return {
    upcoming,
    past,
    groups: (filter) => (filter === "past" ? [PAST] : filter === "all" ? [UPCOMING, PAST] : [UPCOMING]),
  };
}

// C04 D8 (C04-F36): same rules as PATCH /patients/me (app/v2/patients/api.py OwnProfileUpdate).
const PROFILE_EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const PROFILE_PHONE = /^\+?[0-9 ()./-]+$/;
const profileValue = (value) => String(value ?? "").trim() || null;

/** Field messages for the Patient contacts form ({} when valid). */
export function profileFieldErrors(values) {
  const errors = {};
  const email = profileValue(values?.email);
  if (!email) errors.email = "Inserisci l’e-mail: serve per l’accesso al portale.";
  else if (!PROFILE_EMAIL.test(email)) errors.email = "L’e-mail non è valida: usa il formato nome@dominio.it.";
  const phone = profileValue(values?.phone);
  if (phone && (!PROFILE_PHONE.test(phone) || !/[0-9]/.test(phone))) errors.phone = "Il telefono può contenere solo cifre, spazi e i simboli + ( ) - . /";
  return errors;
}

/** Names of the contact fields that really change, with the server normalization (trim, blank = not provided). */
export function profileChanges(row, values) {
  return ["email", "phone", "address"].filter((name) => profileValue(values?.[name]) !== profileValue(row?.[name]));
}

/** Text for a failed contacts save (412/409 are handled as stale data by the page). */
export function profileSaveFailure(error) {
  if (TRANSPORT_ABORTS.has(error?.name) || error instanceof TypeError) return "Salvataggio non riuscito. Verifica la connessione e riprova.";
  if (commandOutcome(error) === "busy") return busyText("i recapiti non sono stati salvati");
  if (Number(error?.status) === 422) return "Salvataggio non riuscito. Controlla i dati inseriti e riprova.";
  if ([403, 404].includes(Number(error?.status))) return "Il profilo non è modificabile dal portale. Contatta la segreteria del centro.";
  return "Salvataggio non riuscito. Riprova tra qualche istante.";
}

/** C04-F41: attachment size for the Patient (a small file reads 1 KB, never 0 KB). */
export function formatFileSize(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return null;
  const kilobytes = Math.max(1, Math.round(bytes / 1024));
  // review R10: from 1024 rounded KB on, the size is given in MB (never «1024 KB»)
  if (kilobytes >= 1024) return `${new Intl.NumberFormat("it-IT", { maximumFractionDigits: 1 }).format(bytes / 1_048_576)} MB`;
  return `${kilobytes} KB`;
}

const DOCUMENT_TYPES = new Map([["application/pdf", "Documento PDF"], ["image/jpeg", "Immagine JPEG"], ["image/png", "Immagine PNG"]]);
const GENERIC_STORED_NAME = /^document\.[a-z0-9]+$/i;
const uploadedDay = new Intl.DateTimeFormat("it-IT", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: ROME_TZ });
const uploadedTime = new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: ROME_TZ });

/** C11 D-FIG-54: title and facts of an attached document from the server summary (file_name, mime_type, size_bytes,
 * created_at). The server stores every file as the generic «document.<ext>» (C04 D6), so the type, size and upload time
 * are what tell two attachments apart; a real display name, when present, is kept as the title. */
export function documentFacts(document, { reportVersion = null } = {}) {
  const name = String(document?.file_name || "").trim();
  const title = name && !GENERIC_STORED_NAME.test(name) ? name : (DOCUMENT_TYPES.get(document?.mime_type) || "Documento clinico");
  const created = document?.created_at ? new Date(document.created_at) : null;
  const uploaded = created && !Number.isNaN(created.getTime()) ? `Caricato il ${uploadedDay.format(created)} alle ${uploadedTime.format(created)}` : null;
  const version = reportVersion ? `Versione ${reportVersion} del referto` : null;
  return { title, details: [formatFileSize(document?.size_bytes), uploaded, version].filter(Boolean) };
}

/** C04 D6 (C04-F14): text for a failed document open/download (GET /documents/{id}/content). */
export function documentErrorText(error) {
  if (TRANSPORT_ABORTS.has(error?.name)) return "Il documento non è stato scaricato in tempo. Controlla la connessione e riprova.";
  if (error?.code === "DOCUMENT_SOURCE_INVALIDATED" || Number(error?.status) === 409) return "Il documento non è più consultabile perché il referto è stato invalidato.";
  if (Number(error?.status) === 404) return "Il documento non è più disponibile.";
  if (Number(error?.status) === 403) return "Il documento non è consultabile con il tuo profilo.";
  return "Non è stato possibile aprire il documento. Riprova tra qualche istante.";
}

/** C04.1 F61: the first-availability search range, `days` calendar days from `today` (ISO, Rome) inclusive. */
export function firstSearchRange(today, days) {
  const end = new Date(`${today}T12:00:00Z`);
  end.setUTCDate(end.getUTCDate() + days - 1);
  return { date_from: today, date_to: end.toISOString().slice(0, 10) };
}

const whenFormat = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ });
const amountFormat = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** C04.1 F61: the summary of a proposed first slot (site, practitioner, time, tariff) from the catalogue the page
 * already loaded. A proposal only: the time is confirmed by the normal booking. */
export function firstAvailabilityView(slot, catalog) {
  const service = catalog?.serviceById?.get(slot.healthcare_service_public_id);
  const location = catalog?.locationById?.get(slot.location_public_id);
  const practitioner = catalog?.practitionerById?.get(slot.practitioner_public_id);
  const amount = service?.price_amount;
  const tariff = amount === null || amount === undefined ? "Non indicata"
    : service.price_currency && service.price_currency !== "EUR" ? `${amountFormat.format(Number(amount))} ${service.price_currency}` : `€ ${amountFormat.format(Number(amount))}`;
  const when = whenFormat.format(new Date(slot.starts_at));
  return {
    service: service?.name || "Prestazione selezionata",
    site: location?.name || "Sede non indicata",
    practitioner: practitioner ? `Dr. ${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile",
    when: when.charAt(0).toLocaleUpperCase("it-IT") + when.slice(1),
    tariff,
  };
}
