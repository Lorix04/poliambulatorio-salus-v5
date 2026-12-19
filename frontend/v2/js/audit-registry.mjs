/** C09: the words and the local checks of the Auditor register (pure, no DOM). The codes are those the server writes
 * (app/v2/identity/audit.py); what each reader may see is decided by the server (app/v2/audit/scope.py, projection.py). */

// The events a scoped Auditor can actually receive, by the resource that proves their perimeter. Identity events, the
// consultations of the register and the resources without a provable perimeter are not offered: such a filter is always empty.
const SITE_EVENTS = [
  ["Accessi negati", ["ACCESS_DENIED"]],
  ["Appuntamenti", ["APPOINTMENT_CREATED", "APPOINTMENT_RESCHEDULED", "APPOINTMENT_CANCELLED", "PATIENT_CHECKED_IN", "APPOINTMENT_CHECK_IN_RECTIFIED", "NO_SHOW_MARKED", "APPOINTMENT_ADMINISTRATIVELY_CLOSED"]],
  ["Accessi clinici", ["ENCOUNTER_CREATED", "ENCOUNTER_STARTED", "ENCOUNTER_COMPLETED", "ENCOUNTER_CANCELLED", "ENCOUNTER_ENTERED_IN_ERROR", "DOSSIER_READ", "ENCOUNTER_PARTICIPANT_ASSIGNED", "ENCOUNTER_PARTICIPANT_ENDED"]],
  ["Dati clinici", ["OBSERVATION_CREATED", "OBSERVATION_CORRECTED", "OBSERVATION_ENTERED_IN_ERROR", "CLINICAL_ASSERTION_CREATED", "ASSERTION_VERIFIED", "ASSERTION_REFUTED", "ASSERTION_CORRECTED", "ASSERTION_RESOLVED", "ASSERTION_ENTERED_IN_ERROR"]],
  ["Referti", ["REPORT_DRAFT_CREATED", "REPORT_DRAFT_UPDATED", "REPORT_FINALIZED", "REPORT_AMENDED", "REPORT_ENTERED_IN_ERROR", "REPORT_READ"]],
  ["Relazioni di cura", ["CARE_RELATIONSHIP_CREATED", "CARE_RELATIONSHIP_REVOKED"]],
  ["Sedi e stanze", ["LOCATION_CREATED", "ROOM_CREATED", "RESOURCE_LIFECYCLE_CHANGED"]],
  // C09.1 Q01-B: the resources that record the site on the row.
  ["Professionisti della sede", ["PRACTITIONER_ROLE_CREATED", "PRACTITIONER_SERVICE_CREATED"]],
  ["Agende e disponibilità", ["AVAILABILITY_TEMPLATE_CREATED", "AVAILABILITY_TEMPLATE_DEACTIVATED", "AVAILABILITY_EXCEPTION_CREATED", "AVAILABILITY_EXCEPTION_DEACTIVATED", "CLOSURE_DAY_CREATED", "CLOSURE_DAY_REVOKED", "SCHEDULE_BLOCK_CREATED", "SCHEDULE_BLOCK_CANCELLED"]],
];
const ORGANIZATION_EVENTS = [
  ["Pazienti e privacy", ["PATIENT_CREATED", "PATIENT_UPDATED", "PATIENT_RECORD_READ", "CONSENT_RECORDED", "CONSENT_HISTORY_READ", "PRIVACY_ACCESS_LOG_READ", "PRIVACY_NOTICE_CREATED", "PRIVACY_NOTICE_PUBLISHED"]],
  ["Documenti", ["DOCUMENT_UPLOADED", "DOCUMENT_DOWNLOAD", "DOCUMENT_INTEGRITY_FAILED", "DOCUMENT_ARCHIVED", "DOCUMENT_RESTORED"]],
  ["Organizzazione", ["ORGANIZATION_CREATED", "STAFF_MEMBER_CREATED", "HEALTHCARE_SERVICE_CREATED", "HEALTHCARE_SERVICE_UPDATED"]],
  // C09.1 Q01-B: provable organization, no site on the row.
  ["Professionisti e codici", ["PRACTITIONER_CREATED", "PROFESSIONAL_CREDENTIAL_CREATED", "CLINICAL_CODE_CREATED"]],
  ["Collegamenti account paziente", ["PATIENT_ACCOUNT_LINK_CREATED", "PATIENT_ACCOUNT_LINK_ACTIVATED", "PATIENT_ACCOUNT_LINK_REVOKED", "PATIENT_ACCOUNT_LINK_RELINK_ISSUED", "PATIENT_ACCOUNT_LINK_RELINKED", "INVITATION_CREATED"]],
];
const SITE_TARGETS = ["Appointment", "Encounter", "Observation", "Allergy", "Problem", "MedicationStatement", "Report", "CareRelationship", "Location", "Room",
  "ReportVersion", "EncounterParticipant", "PractitionerRole", "PractitionerService", "AvailabilityTemplate", "AvailabilityException", "ClosureDay", "ScheduleBlock"];
const ORGANIZATION_TARGETS = ["Patient", "Document", "StaffMember", "HealthcareService", "PrivacyNoticeVersion", "Organization",
  "Practitioner", "ProfessionalCredential", "PatientAccountLink", "ClinicalCode"];

export const reachableEvents = (orgWide) => (orgWide ? [...SITE_EVENTS, ...ORGANIZATION_EVENTS] : SITE_EVENTS);
export const reachableTargets = (orgWide) => (orgWide ? [...SITE_TARGETS, ...ORGANIZATION_TARGETS] : SITE_TARGETS);

const REASONS = Object.freeze({
  OUT_OF_SCOPE: "Risorsa fuori dal perimetro autorizzato", VERIFICA_ACCESSI: "Verifica degli accessi", UNCODED_REASON: "Motivo scritto a mano o non riconosciuto: non mostrato", UNRECOGNIZED_VALUE: "Valore non riconosciuto, non mostrato",
  PATIENT_REQUEST: "Richiesta del paziente", PATIENT_REQUEST_AFTER_START: "Richiesta del paziente dopo l’inizio", LATE_ARRIVAL: "Arrivo in ritardo", ORGANIZATIONAL_DELAY: "Ritardo organizzativo",
  NO_SHOW: "Paziente assente", CHECKED_IN: "Arrivo registrato", RESCHEDULED: "Appuntamento spostato", APPOINTMENT_CANCELLED: "Appuntamento annullato", CHECK_IN_RECTIFIED: "Arrivo rettificato",
  WRONG_APPOINTMENT_SELECTED: "Selezionato l’appuntamento sbagliato", WRONG_PATIENT_IDENTIFIED: "Paziente identificato in modo errato", PATIENT_NOT_PRESENT: "Paziente non presente", DUPLICATE_ARRIVAL_REGISTRATION: "Arrivo registrato due volte",
  ENCOUNTER_COMPLETED: "Accesso clinico completato", ENCOUNTER_ENTERED_IN_ERROR: "Accesso clinico invalidato", SOURCE_INVALIDATED: "Accesso di origine invalidato",
  TRANSCRIPTION_ERROR: "Errore di trascrizione", DATA_ENTRY_ERROR: "Errore di inserimento", WRONG_PATIENT: "Paziente sbagliato", WRONG_ENCOUNTER: "Accesso clinico sbagliato", DUPLICATE_RECORD: "Registrazione duplicata",
  CONTINUITY_OF_CARE: "Continuità di cura", REFERRAL: "Invio da altro professionista", COVERAGE: "Sostituzione", END_OF_CARE: "Fine del percorso di cura", PRACTITIONER_UNAVAILABLE: "Professionista non disponibile", DUPLICATE_RELATIONSHIP: "Relazione duplicata",
  CREATED_IN_ERROR: "Registrazione creata per errore", ADMINISTRATIVE_CORRECTION: "Correzione amministrativa", LEFT_ORGANIZATION: "Cessazione del rapporto con la struttura", TEMPORARY_SUSPENSION: "Sospensione temporanea",
  SUSPENSION_ENDED: "Fine della sospensione", RETURN_TO_SERVICE: "Rientro in servizio", RETURN_TO_ORGANIZATION: "Rientro nella struttura", ARCHIVED_IN_ERROR: "Archiviazione avvenuta per errore",
  TEMPORARY_UNAVAILABILITY: "Indisponibilità temporanea", DISCONTINUED: "Non più in uso", BACK_IN_USE: "Di nuovo in uso", SCHEDULE_CHANGED: "Orario cambiato", RESOURCE_UNAVAILABLE: "Risorsa non disponibile",
});
/** The words of a recorded reason; a code without words is named in the technical data only. */
export const reasonWords = (code) => REASONS[code] || "Codice senza descrizione: vedi i dati tecnici";

export const METADATA_LABELS = Object.freeze({
  reason_code: "Codice motivo", permission_code: "Autorizzazione richiesta", role_code: "Ruolo interessato", session_count: "Sessioni revocate", delivery_channel_kind: "Canale di recapito", failure_category: "Categoria di errore",
  blocking_layer: "Livello del blocco", bucket_ref: "Riferimento del blocco", blocked_count: "Tentativi bloccati", first_blocked_at: "Primo blocco", last_blocked_at: "Ultimo blocco", window_started_at: "Inizio intervallo", window_end: "Fine intervallo",
});
export const metadataValue = (value) => (value === "UNRECOGNIZED_VALUE" ? "Valore non riconosciuto, non mostrato" : String(value));

export const UUID_PATTERN = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** The text the server hashes: json.dumps(items, sort_keys=True, separators=(",", ":")), with every non-ASCII unit escaped. */
export function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") return `{${Object.keys(value).sort().map((key) => `${canonicalJson(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  return JSON.stringify(value).replace(/[\u007f-￿]/g, (unit) => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

/** Whether the events received are those of their own manifest: true, false, or null when this browser cannot compute it.
 * It finds a damaged or altered list; it says nothing about who produced the file. Computed here: nothing is sent. */
export async function manifestMatches({ items, manifest }) {
  if (manifest.row_count !== items.length) return false;
  if (!globalThis.crypto?.subtle) return null;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonicalJson(items)));
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("") === manifest.sha256;
}
