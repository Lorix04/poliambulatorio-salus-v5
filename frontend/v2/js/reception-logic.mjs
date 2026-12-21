/** C03 Reception: pure rules behind the Reception pages. The server stays authoritative (ADR-043). */
import { appointmentStatusCode } from "./clinical-projections.mjs";
import { busyText, commandOutcome, inProgressText, isConflict, rateLimitedText } from "./manager-logic.mjs";

export const ROME_TZ = "Europe/Rome";
const dayParts = new Intl.DateTimeFormat("en-GB", { timeZone: ROME_TZ, year: "numeric", month: "2-digit", day: "2-digit" });
const hourPart = new Intl.DateTimeFormat("en-GB", { timeZone: ROME_TZ, hour: "2-digit", hourCycle: "h23" });
const longDay = new Intl.DateTimeFormat("it-IT", { day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ });
const birthDate = new Intl.DateTimeFormat("it-IT", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" });
const instant = (value) => (value instanceof Date ? value.valueOf() : typeof value === "number" ? value : Date.parse(value));

/** Civil day (YYYY-MM-DD) in Europe/Rome of a Date, epoch milliseconds or ISO string. */
export function romeDay(value = Date.now()) {
  const parts = Object.fromEntries(dayParts.formatToParts(new Date(instant(value))).map(({ type, value: part }) => [type, part]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

/** Calendar day (YYYY-MM-DD) shifted by whole days; civil arithmetic, independent of time zones and DST. */
export function addDays(day, count) {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

/** C03.1 S6: agenda-projection queries of the closure queue. "today" = the visit day; "backlog" = the previous 366 days
 * (server bound: at most 366 days); "all" = both, for the counter. A site filter only narrows the server scope. */
export function closureQueueQuery(scope, today, locationPublicId) {
  const ranges = {
    today: { local_date: today },
    backlog: { date_from: addDays(today, -366), date_to: addDays(today, -1) },
    all: { date_from: addDays(today, -366), date_to: today },
  };
  if (!ranges[scope]) throw new Error(`Unknown closure queue scope: ${scope}`);
  return { closure_state: "TO_CLOSE", ...ranges[scope], ...(locationPublicId ? { location_public_id: locationPublicId } : {}) };
}

/** ADR-043 D1: the server accepts a check-in only on the local visit day. */
export const isVisitDay = (startsAt, now = Date.now()) => romeDay(startsAt) === romeDay(now);
export const startedAlready = (row, now = Date.now()) => instant(row.starts_at) <= instant(now);

/** Why check-in is not offered on another day: "future" (come back on the visit day) or "past"; null on the visit day. */
export function visitDayHint(startsAt, now = Date.now()) {
  const visit = romeDay(startsAt); const today = romeDay(now);
  return visit === today ? null : visit > today ? "future" : "past";
}

/** MB-03: "to-close" while a started visit is invalidated and not yet closed; "closed" afterwards. */
export function closureState(row) {
  if (row?.status !== "CHECKED_IN" || !row?.clinical_access_invalidated) return null;
  return row.administratively_closed_at ? "closed" : "to-close";
}

/** Reception-only badge code: the shared projection (Patient, Doctor) is left unchanged. */
export const receptionStatusCode = (row) => (closureState(row) === "closed" ? "ADMINISTRATIVELY_CLOSED" : appointmentStatusCode(row));

/** Whole-day counters, computed on every row of the authorized day (C03-F02). */
export function daySummary(rows, now = Date.now()) {
  const count = (predicate) => rows.filter(predicate).length;
  const booked = (row) => row.status === "BOOKED";
  return {
    total: count((row) => row.status !== "CANCELLED"),
    toWelcome: count(booked),
    overdue: count((row) => booked(row) && startedAlready(row, now)),
    arrived: count((row) => row.status === "FULFILLED" || (row.status === "CHECKED_IN" && !row.clinical_access_invalidated)),
    late: count((row) => row.late === true),
    noShow: count((row) => row.status === "NO_SHOW"),
    cancelled: count((row) => row.status === "CANCELLED"),
    toClose: count((row) => closureState(row) === "to-close"),
    closed: count((row) => closureState(row) === "closed"),
  };
}

/** Detail of the "visite oggi" counter (round-4 review S7): every visit of the total is in one of the three counters, closed
 * visits included (ADR-043 D3: they keep CHECKED_IN and their slot); cancelled visits are outside the total and say so. */
export function dayTotalDetail(summary) {
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  return [
    plural(summary.arrived, "arrivato", "arrivati"),
    summary.toClose ? `${summary.toClose} da chiudere` : null,
    summary.closed ? plural(summary.closed, "chiusa", "chiuse") : null,
    summary.cancelled ? `${summary.cancelled === 1 ? "esclusa" : "escluse"} ${plural(summary.cancelled, "annullata", "annullate")}` : null,
  ].filter(Boolean).join(" · ");
}

/** Visits still to welcome, in time order; those past their start time are flagged (C03-F03). */
export function welcomeQueue(rows, now = Date.now()) {
  return rows.filter((row) => row.status === "BOOKED")
    .sort((a, b) => instant(a.starts_at) - instant(b.starts_at))
    .map((row) => ({ ...row, overdue: startedAlready(row, now) }));
}

export function agendaTitle(day, today = romeDay()) {
  return day === today ? "Agenda di oggi" : `Agenda del ${longDay.format(new Date(`${day}T12:00:00Z`))}`;
}

export function greeting(now = Date.now(), displayName = null) {
  const hour = Number(hourPart.format(new Date(instant(now))));
  // C11-QA Q-26: same rule as patientGreeting (C04 D1): before 05:00 it is still «Buonasera».
  const salutation = hour >= 5 && hour < 13 ? "Buongiorno" : hour >= 13 && hour < 18 ? "Buon pomeriggio" : "Buonasera";
  const first = String(displayName || "").trim().split(/\s+/)[0];
  return first ? `${salutation}, ${first}` : salutation;
}

/** ADR-043 D5: display-only operator context; `location_name = null` means every site of the organization. */
export function workplaceFacts(workplace) {
  if (!workplace) return null;
  return {
    operator: workplace.display_name || null,
    organization: workplace.organization_name || null,
    site: workplace.location_name || "Tutte le sedi dell’organizzazione",
  };
}

/** Reception shell header (C03-F01): operator name and site from the workplace, null when not available. */
export function receptionHeaderContext(session) {
  const place = workplaceFacts(session?.workplace);
  return { name: place?.operator || null, primary: place?.organization || session?.organization?.name || null, secondary: place ? place.site : null };
}

export function maskFiscalCode(code) {
  const value = String(code || "").trim();
  if (!value) return null;
  if (value.length <= 7) return value;
  return `${value.slice(0, 3)}${"•".repeat(value.length - 7)}${value.slice(-4)}`;
}

/** C11 D-FIG-17: birth date and fiscal code as staff screens show them; the code is always masked with maskFiscalCode
 * (the full code appears only in the edit field; the Patient sees their own code in full, owner decision 2026-12-20). */
export function staffPatientIdentity(patient) {
  return [
    patient?.date_of_birth ? birthDate.format(new Date(`${patient.date_of_birth}T00:00:00Z`)) : null,
    maskFiscalCode(patient?.fiscal_code),
  ].filter(Boolean).join(" · ");
}

/** Facts that tell two patients with the same name apart in the booking picker (C03-F17). */
export function patientChoiceFacts(patient) {
  const masked = maskFiscalCode(patient?.fiscal_code);
  return [
    patient?.date_of_birth ? `Nascita ${birthDate.format(new Date(`${patient.date_of_birth}T00:00:00Z`))}` : null,
    masked ? `CF ${masked}` : null,
    patient?.email || patient?.phone || null,
  ].filter(Boolean);
}

const normalizeName = (value) => String(value || "").normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase("it-IT").replace(/\s+/g, " ").trim();

/** Same first and last name (accent and case insensitive), flagging the same birth date (C03-F20). */
/** C11-QA Q-03: public ids of the rows whose patients share first name, last name and date of birth, so that a list
 * carrying only those facts (the agenda projection) can warn before the wrong person is welcomed. */
export function sameIdentityRows(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    const first = normalizeName(row?.patient?.first_name); const last = normalizeName(row?.patient?.last_name);
    if (!first || !last) continue;
    const key = `${first}|${last}|${row.patient.date_of_birth || ""}`;
    groups.set(key, [...(groups.get(key) || []), row.public_id]);
  }
  return new Set([...groups.values()].filter((ids) => ids.length > 1).flat());
}

export function homonymMatches(candidates, draft) {
  const first = normalizeName(draft?.first_name); const last = normalizeName(draft?.last_name);
  if (!first || !last) return [];
  return candidates
    .filter((row) => normalizeName(row.first_name) === first && normalizeName(row.last_name) === last)
    .map((row) => ({ ...row, sameBirthDate: Boolean(draft.date_of_birth) && row.date_of_birth === draft.date_of_birth }));
}

/** R01-BL-22: the two refusals every write can meet, whatever it does; null for any other answer. */
function waitText(error, nothing) {
  const outcome = commandOutcome(error);
  return outcome === "busy" ? busyText(nothing) : outcome === "rate_limited" ? rateLimitedText(nothing) : null;
}

/** Booking failure explanation; `clearSlot` says the chosen slot must be chosen again (C03-F19). */
export function bookingFailure(error) {
  const status = Number(error?.status);
  const code = error?.code;
  const wait = waitText(error, "la prenotazione non è stata registrata");
  if (wait) return { message: wait, clearSlot: false };
  if (code === "SLOT_ALREADY_BOOKED") return { message: "L’orario scelto è stato appena occupato. Scegli un altro orario.", clearSlot: true };
  if (code === "IDEMPOTENCY_CONFLICT") return { message: "Questa prenotazione è già stata inviata con dati diversi. Scegli di nuovo l’orario e conferma.", clearSlot: true };
  if (code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return { message: "La prenotazione è ancora in elaborazione. Attendi qualche secondo e riprova: non verrà creato un duplicato.", clearSlot: false };
  if (code === "INVALID_STATE_TRANSITION") return { message: "La prenotazione non è stata accettata nello stato attuale. Aggiorna la ricerca e riprova.", clearSlot: false };
  if (status === 409) return { message: "L’orario non è più disponibile. Scegli un altro orario.", clearSlot: true };
  // A patient no longer ACTIVE, or a service/site no longer offered, is not found for booking (server 404).
  if (status === 404) return { message: "Il paziente, la prestazione o la sede non sono più prenotabili. Aggiorna la ricerca e riprova.", clearSlot: false };
  // R1021F-11: signing in again fixes the first, only the administrator the second.
  if (status === 401 || code === "INVALID_CSRF") return { message: SESSION_TEXT, clearSlot: false };
  if (status === 403) return { message: "Non hai l’autorizzazione per completare la prenotazione. Se ritieni che sia un errore, contatta l’amministratore.", clearSlot: false };
  if (status === 422) return { message: "Alcuni dati della prenotazione non sono validi. Ricontrolla prestazione, sede e orario.", clearSlot: false };
  return { message: "Prenotazione non confermata dal server. Puoi riprovare senza creare duplicati.", clearSlot: false };
}

/** C10.2.1 EXT-C102-02 (Q-C102-04): the outcome of the write is not known (no answer, 408, 5xx). Never «failed», never «retry». */
export const UNCONFIRMED_TEXT = "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione.";
const VISIT_ACCEPTED_TEXT = "La richiesta è stata accettata dal server, ma non è stato possibile leggere i dettagli della risposta. Verifica l’esito nel dettaglio aggiornato della visita prima di procedere.";
const SESSION_TEXT = "La sessione non è più valida: accedi di nuovo per continuare.";
const FORBIDDEN_TEXT = "Non hai l’autorizzazione per questa operazione. Se ritieni che sia un errore, contatta l’amministratore.";
/** C10.2.1: the two answers after which the same keyless command must not be sent again before a verification. A 2xx whose body
 * could not be read is «accepted» (commandOutcome "confirmed"); an unknown outcome (commandOutcome "uncertain", not the in-progress
 * 409, which keeps its own text) may have been committed. */
const acceptedUnreadable = (error) => Boolean(error?.bodyUnreadable);
// status 0 is the conventional «no HTTP answer» (an opaque or failed transport), not an answered refusal.
const unconfirmed = (error) => Number(error?.status) === 0
  || (commandOutcome(error) === "uncertain" && error?.code !== "IDEMPOTENCY_REQUEST_IN_PROGRESS");

/** Appointment command failure (check-in, cancel, no-show, reschedule, closure): what changed and what to do. */
export function commandFailure(error) {
  const status = Number(error?.status);
  if (acceptedUnreadable(error)) return VISIT_ACCEPTED_TEXT;
  if (unconfirmed(error)) return UNCONFIRMED_TEXT;
  const wait = waitText(error);
  if (wait) return wait;
  // C10.2 B (BL-C101-03): still running, outcome unknown; the dialogs drop or disable Confirm (commandDialogFailure, check-in retryAfter).
  if (error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return inProgressText("ricarica il dettaglio della visita per vederne l’esito");
  if (status === 412) return "I dati della visita sono cambiati nel frattempo. Chiudi e ricarica il dettaglio.";
  if (error?.code === "SLOT_ALREADY_BOOKED") return "L’orario scelto è stato appena occupato. Chiudi e scegli un altro orario tra quelli aggiornati.";
  if (status === 404) return "La visita non è più disponibile o non rientra più nel tuo perimetro. Chiudi e ricarica il dettaglio.";
  if (error?.code === "INVALID_STATE_TRANSITION") return "Lo stato della visita non consente più questa operazione. Chiudi e ricarica il dettaglio.";
  // C10.2.1: 401 is handled centrally (sign in again); 403 is a missing permission. Both are refused before any change.
  if (status === 401) return SESSION_TEXT;
  if (status === 403) return FORBIDDEN_TEXT;
  // C03.1 F15: the start time passed while the dialog was open; a dedicated reason is now required.
  if (error?.code === "RESCHEDULE_REASON_REQUIRED") return "Nel frattempo è passato l’orario di inizio della visita: chiudi e scegli di nuovo l’orario per indicare il motivo dello spostamento dopo l’inizio.";
  if (status === 422) return "Il motivo indicato non è valido: usa da 1 a 64 caratteri.";
  return "Operazione non eseguita: il server l’ha rifiutata. Chiudi e ricarica il dettaglio della visita.";
}

/** C10.2 review B4 / C10.2.1: the reason and check-in dialogs settle when the write may already be applied (in progress, unknown
 * outcome, accepted with an unreadable answer): a warning and no Confirm for a second submission until the detail is re-read.
 * Every refusal answered before any change keeps the shared text and Confirm. */
export const commandSettles = (error) => error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS" || acceptedUnreadable(error) || unconfirmed(error);
export function commandDialogFailure(error) {
  if (commandSettles(error)) return { text: commandFailure(error), tone: "warning", settled: true };
  return commandFailure(error);
}

/** C03.1 F10 / ADR-044 D1: closed list of the check-in rectification reasons (server `RECTIFICATION_REASONS`). */
export const RECTIFICATION_REASONS = Object.freeze([
  { code: "WRONG_APPOINTMENT_SELECTED", label: "Selezionato l’appuntamento sbagliato" },
  { code: "WRONG_PATIENT_IDENTIFIED", label: "Paziente identificato in modo errato" },
  { code: "PATIENT_NOT_PRESENT", label: "Paziente non presente" },
  { code: "DUPLICATE_ARRIVAL_REGISTRATION", label: "Arrivo registrato due volte" },
]);
/** C03.1 F15: closed list of the reasons for moving a visit after its start (server `AFTER_START_RESCHEDULE_REASONS`). */
export const AFTER_START_RESCHEDULE_REASONS = Object.freeze([
  { code: "LATE_ARRIVAL", label: "Arrivo in ritardo" },
  { code: "PATIENT_REQUEST_AFTER_START", label: "Richiesta del paziente dopo l’inizio" },
  { code: "ORGANIZATIONAL_DELAY", label: "Ritardo organizzativo" },
]);
const REASON_LABELS = new Map([...RECTIFICATION_REASONS, ...AFTER_START_RESCHEDULE_REASONS, { code: "PATIENT_REQUEST", label: "Richiesta del paziente" }]
  .map(({ code, label }) => [code, label]));
const reasonText = (code) => REASON_LABELS.get(code) || code;

/** C10.2 B (BL-C101-03): what a failed patient registration means. `duplicate` is the fiscal-code conflict shown on its field;
 * an in-progress request asks to check the list first (the create has no Idempotency-Key, a blind repeat could duplicate). */
/** C10.2.1 EXT-C102-02: `lock` forbids a second creation until the page has verified the list (reception-pages): the create
 * sends no Idempotency-Key, so after an accepted-unreadable, unknown or in-progress answer a repeat could duplicate the patient. */
export function patientCreateFailure(error) {
  const status = Number(error?.status);
  if (acceptedUnreadable(error)) return { duplicate: false, lock: true, text: "La richiesta di registrazione è stata accettata dal server, ma non è stato possibile leggere i dettagli della risposta. Verifica nell’elenco dei pazienti se la scheda risulta creata prima di procedere." };
  if (unconfirmed(error)) return { duplicate: false, text: UNCONFIRMED_TEXT, lock: true };
  if (error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return { duplicate: false, lock: true, text: inProgressText("cerca il paziente nell’elenco dei pazienti per verificare se risulta registrato") };
  if (isConflict(error)) return { duplicate: true, text: null, lock: false };
  const wait = waitText(error, "il paziente non è stato registrato");
  if (wait) return { duplicate: false, text: wait, lock: false };
  if (status === 401) return { duplicate: false, text: SESSION_TEXT, lock: false };
  if (status === 403) return { duplicate: false, text: "Non hai l’autorizzazione per registrare pazienti. Se ritieni che sia un errore, contatta l’amministratore.", lock: false };
  if (status === 400 || status === 422) return { duplicate: false, text: "Alcuni dati non sono stati accettati: il paziente non è stato registrato. Controlla i campi e correggili prima di confermare.", lock: false };
  return { duplicate: false, text: "Il paziente non è stato registrato: il server ha rifiutato la richiesta. Controlla i dati prima di confermare.", lock: false };
}

/** ADR-044 D2: a refused rectification (409) leaves the responsible Doctor's path; other failures use the shared messages. */
export function rectificationFailure(error) {
  // C10.2 B / C10.2.1: outcome unknown or accepted, so the reason dialog shows a warning and drops Confirm (as A11Y-C051-02).
  if (commandSettles(error)) return commandDialogFailure(error);
  if (isConflict(error)) return "La rettifica non è più possibile: la visita risulta avviata o con attività cliniche, oppure il check-in non è più quello mostrato. Ricarica il dettaglio; se serve, contatta il medico responsabile.";
  return commandFailure(error);
}

const timelineInstant = new Intl.DateTimeFormat("it-IT", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ });
const timelineTime = new Intl.DateTimeFormat("it-IT", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ });
const EVENT_TITLES = {
  BOOKED: "Prenotazione registrata", RESCHEDULED: "Appuntamento spostato", CHECKED_IN: "Check-in registrato",
  CHECK_IN_RECTIFIED: "Check-in rettificato", CANCELLED: "Appuntamento annullato", NO_SHOW: "Assenza registrata",
  FULFILLED: "Visita completata", ADMINISTRATIVELY_CLOSED: "Chiusura amministrativa",
};

/** Instant of the latest check-in (ADR-044 D4: a rectified appointment can have several), from the staff history. */
export function lastCheckInAt(row) {
  const events = (row?.administrative_history || []).filter((event) => event.event_code === "CHECKED_IN");
  return events.length ? events[events.length - 1].occurred_at : null;
}

/** C03.1: the staff administrative timeline from `administrative_history` (server order, no actor identity); null when the
 * projection has no history. MB-03: the Doctor's invalidation of a started visit is not an appointment event, so it is
 * shown after the latest check-in. The last item is the current state. */
export function administrativeTimeline(row) {
  if (!Array.isArray(row?.administrative_history)) return null;
  const items = row.administrative_history.map((event) => {
    const parts = [timelineInstant.format(new Date(event.occurred_at))];
    if (event.event_code === "RESCHEDULED" && event.before_starts_at && event.after_starts_at) {
      parts.push(`da ${timelineTime.format(new Date(event.before_starts_at))} a ${timelineTime.format(new Date(event.after_starts_at))}`);
      if (event.after_start) parts.push("dopo l’orario di inizio");
    }
    if (event.reason_code) parts.push(`Motivo: ${reasonText(event.reason_code)}`);
    return { code: event.event_code, title: EVENT_TITLES[event.event_code] || "Evento amministrativo", detail: parts.join(" · "), current: false };
  });
  if (closureState(row)) {
    const lastCheckIn = items.map((item) => item.code).lastIndexOf("CHECKED_IN");
    items.splice(lastCheckIn + 1, 0, { code: "CLINICAL_ACCESS_INVALIDATED", title: "Accesso clinico invalidato", detail: "Invalidato dal medico responsabile · appuntamento non annullato, slot non riassegnato", current: false });
  }
  if (items.length) items[items.length - 1].current = true;
  return items;
}

const CONSENT_CHANNELS = { IN_PERSON: "In presenza", PHONE: "Telefono", PORTAL: "Portale paziente" };
const consentDay = new Intl.DateTimeFormat("it-IT", { day: "numeric", month: "short", year: "numeric", timeZone: ROME_TZ });

/** C03.1 F34: read-only consent card from `GET /patients/{id}/consents` (state per purpose, newest history; no operator).
 * Purposes are shown as recorded: there is no purpose catalogue yet (OPEN-01). */
export function consentView(data) {
  const entry = (record) => ({
    purpose: record.purpose_code,
    decision: record.decision === "GRANTED" ? "Acconsente" : "Non acconsente",
    tone: record.decision === "GRANTED" ? "success" : "warning",
    meta: [CONSENT_CHANNELS[record.collection_channel] || record.collection_channel, `informativa ${record.notice_version}`,
      record.status === "CORRECTED" ? "rettifica" : null, consentDay.format(new Date(record.recorded_at)),
      record.superseded ? "sostituito da una rettifica" : null].filter(Boolean).join(" · "),
  });
  const history = (data?.history || []).map(entry);
  const total = Number(data?.history_total ?? history.length);
  // C04 PD-11: the history is a server page (history_page / history_page_size); the current state covers every record
  const page = Number(data?.history_page ?? 1);
  const size = Number(data?.history_page_size ?? (history.length || 1));
  const first = (page - 1) * size + 1;
  const last = first + history.length - 1;
  const paged = total > history.length || page > 1;
  return {
    current: (data?.current || []).map(entry),
    history,
    total,
    page,
    hasPrevious: page > 1,
    hasNext: last < total,
    // page 1 holds the newest records, so it keeps the C03.1 wording; later pages name their range
    historyNote: !paged || !history.length ? null
      : page === 1 ? `Sono mostrate le ${history.length} registrazioni più recenti di ${total}.`
        : first === last ? `Registrazione ${first} di ${total}` : `Registrazioni ${first}–${last} di ${total}`,
  };
}

/** Portal card from `portal_access` (ADR-043 D4); invite and revoke follow the server rules: the server invites only an
 * ACTIVE patient with an e-mail (404 / 409 otherwise), while revoking does not depend on the patient status. */
export function portalAccessView(portal, patient = null) {
  if (!portal) return null;
  const inviteBlocked = !patient ? null
    : patient.status !== "ACTIVE" ? "Il paziente non è attivo: l’invito al portale non è disponibile."
      : !patient.email ? "Per inviare l’invito serve un indirizzo e-mail: aggiungilo nei contatti del paziente." : null;
  // C04.2 F34 / ADR-046: when the server says the relink applies, it replaces the first-time invitation (which could not
  // activate: the e-mail already belongs to the previous account). The server re-checks every condition.
  const relink = portal.status !== "ACTIVE" && portal.relink_available === true;
  const invitationPending = portal.status === "INVITED" || portal.status === "INVITATION_EXPIRED";
  const pendingRelink = invitationPending && (portal.relink_pending === true || relink);
  // C04.3 R1: a relink is pending but the previous account can no longer be relinked. The server refuses both resends
  // (409), so only the withdrawal is offered; the reason is not named (it may concern the account, not this patient).
  const relinkBlocked = pendingRelink && !relink;
  const view = (label, tone, detail, canAct, revokeLabel) => ({
    label, tone, detail, canInvite: canAct && !pendingRelink && !relink && !inviteBlocked, canRevoke: Boolean(revokeLabel), revokeLabel,
    inviteBlocked: canAct && !relinkBlocked ? inviteBlocked : null, canRelink: canAct && relink && !inviteBlocked,
    relinkLabel: canAct && relink ? (pendingRelink ? "Reinvia ricollegamento" : "Ricollega account precedente") : null,
    ...(relinkBlocked ? { relinkBlocked: true } : {}), // only in the new state: the other card states keep their shape
  });
  if (relinkBlocked) return view("Ricollegamento non più possibile", "warning", RELINK_BLOCKED, true, "Ritira invito");
  switch (portal.status) {
    case "INVITED": return view("Invito inviato", "info", portal.invitation_expires_at ? `Scade il ${longDay.format(new Date(portal.invitation_expires_at))}` : null, true, "Ritira invito");
    case "INVITATION_EXPIRED": return view("Invito scaduto", "warning", pendingRelink ? "Reinvia il ricollegamento per riattivare l’accesso." : "Invia un nuovo invito per attivare l’accesso.", true, "Ritira invito");
    case "ACTIVE": return view("Accesso attivo", "success", null, false, "Revoca accesso");
    case "REVOKED": return view("Accesso revocato", "danger", relink ? "Dopo aver verificato l’identità del paziente puoi ricollegare l’account usato in precedenza." : "Puoi inviare un nuovo invito se il paziente lo richiede.", true, null);
    default: return view("Nessun accesso al portale", "", null, true, null);
  }
}

const RELINK_BLOCKED = "Non è più possibile ricollegare l’account precedente: il link inviato non può essere usato. Ritira l’invito; se il paziente vuole accedere al portale, verifica i suoi dati prima di procedere.";

/** C04.3 R1: message of a 409 on invite / relink, chosen on the state reloaded after the refusal (`view` = portalAccessView
 * of the fresh portal_access): a relink that can no longer be completed is named as such; otherwise the action's message. */
export function portalConflictNotice(action, view) {
  if (view?.relinkBlocked) return `${RELINK_BLOCKED} La scheda è stata aggiornata.`; // the notice title names the action
  return portalFailure({ status: 409 }, action);
}

/** Portal command failure, by action: the invite and revoke endpoints use 404 and 409 for different reasons. */
export function portalFailure(error, action) {
  const status = Number(error?.status);
  const wait = waitText(error);
  if (wait) return wait;
  if (status === 401 || status === 403) return "Non hai l’autorizzazione per questa operazione. Accedi di nuovo o contatta l’amministratore.";
  if (action === "invite" && status === 409) return "Invito non inviato: il paziente ha già un accesso attivo oppure non ha un indirizzo e-mail. La scheda è stata aggiornata.";
  if (action === "invite" && status === 404) return "Invito non inviato: il paziente non è più attivo o non è disponibile. La scheda è stata aggiornata.";
  if (action === "relink" && status === 409) return "Ricollegamento non disponibile: l’account precedente non può più essere ricollegato oppure il collegamento è cambiato. La scheda è stata aggiornata.";
  if (action === "relink" && status === 404) return "Ricollegamento non riuscito: il paziente non è più attivo o non è disponibile. La scheda è stata aggiornata.";
  if (action === "revoke" && status === 404) return "Non c’è più un invito o un accesso da revocare: la scheda è stata aggiornata da un’altra operazione.";
  if (action === "revoke" && status === 409) return "Revoca non eseguita: lo stato dell’accesso è appena cambiato (ad esempio l’invito è stato attivato). La scheda è stata aggiornata: verifica e riprova.";
  return "Operazione non completata. Verifica la connessione e riprova.";
}

/** C03 review R5: contact save outcome (PATCH /patients/{id}); 412 is shown by staleDataAlert. Only an unanswered request suggests the connection (re-review RR2). */
export function contactSaveFailure(error) {
  const status = Number(error?.status);
  if (!Number.isFinite(status) || status <= 0) return "Salvataggio non riuscito. Verifica la connessione e riprova.";
  if (status === 401 || status === 403) return "Salvataggio non riuscito: non hai l’autorizzazione per questa operazione. Accedi di nuovo o contatta l’amministratore.";
  if (status === 404) return "Salvataggio non riuscito: la scheda non è più disponibile o non rientra più nel tuo perimetro. Ricarica la pagina.";
  if (commandOutcome(error) === "busy") return busyText("i contatti non sono stati salvati");
  if (status === 409) return "Salvataggio non riuscito: il paziente non è più attivo, quindi i contatti non possono essere modificati.";
  if (status === 422) return "Salvataggio non riuscito: controlla i dati inseriti (e-mail e indirizzo fino a 320 caratteri, telefono fino a 64 caratteri).";
  if (status === 429 || status >= 500) return "Salvataggio non riuscito: il servizio non è momentaneamente disponibile. Riprova tra qualche istante.";
  return "Salvataggio non riuscito. Ricarica la pagina e riprova.";
}
