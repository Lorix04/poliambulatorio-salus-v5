// C04 D9: pure view rules of the Patient privacy page. They show only what the API returns:
// `GET /patients/me/consents` (decision, status, purpose_code, notice_version, current, superseded) and
// `GET /patients/me/access-log` (occurred_at, event_code, actor_role). No purpose description is invented: the
// purpose catalogue is an open design item (OPEN-01), so the recorded code is shown as it is.

export const PURPOSE_NOTE = "Le finalità sono indicate con il codice registrato; le descrizioni saranno disponibili con il catalogo delle finalità.";

const ROLE_SUBJECT = Object.freeze({
  PATIENT: { label: "Tu", icon: "user-round" },
  DOCTOR: { label: "Medico", icon: "heart-pulse" },
  NURSE: { label: "Infermiere", icon: "heart-pulse" },
  RECEPTION: { label: "Reception", icon: "building" },
  HEALTH_MANAGER: { label: "Direzione sanitaria", icon: "building" },
  AUDITOR: { label: "Auditor", icon: "shield-check" },
  SYSADMIN: { label: "Amministratore di sistema", icon: "shield-check" },
});

// the four event codes listed by the access log (app/v2/privacy/service.py PATIENT_VISIBLE_ACCESS_EVENTS)
const EVENT_ACTIVITY = Object.freeze({
  PATIENT_RECORD_READ: "Consultazione dei dati anagrafici",
  DOSSIER_READ: "Consultazione della documentazione clinica",
  REPORT_READ: "Consultazione di un referto",
  DOCUMENT_DOWNLOAD: "Download di un documento",
});

export function consentRowView(row) {
  const state = row.current ? "In vigore" : row.superseded ? "Rettificata" : "Sostituita da una decisione successiva";
  return {
    purpose: row.purpose_code,
    notice: `Informativa ${row.notice_version}`,
    decision: row.decision === "GRANTED" ? "Acconsento" : "Non acconsento",
    state,
    tone: row.current ? "current" : "past",
    note: row.status === "CORRECTED" ? "Registrazione di rettifica" : null,
  };
}

// C04.1 F49: server-side filter of the access log (`actor`); the operators' accesses come first.
export const ACCESS_LOG_FILTERS = Object.freeze([
  Object.freeze({ value: "staff", label: "Operatori" }),
  Object.freeze({ value: "own", label: "Personali" }),
  Object.freeze({ value: "all", label: "Tutti" }),
]);

export function accessCountText(total, actor) {
  if (actor === "staff") return total === 1 ? "1 accesso degli operatori" : `${total} accessi degli operatori`;
  if (actor === "own") return total === 1 ? "1 tua consultazione" : `${total} tue consultazioni`;
  return total === 1 ? "1 registrazione consultabile" : `${total} registrazioni consultabili`;
}

export function accessRowView(row) {
  // C04.2 F49 (C041-F2-2): «Tu» only when the server marks the row as the patient's own (decided by identity); a
  // PATIENT-role row without it is shown neutrally (the server does not list such rows).
  const own = row.own === true && row.actor_role === "PATIENT";
  const subject = own ? ROLE_SUBJECT.PATIENT
    : row.actor_role === "PATIENT" ? { label: "Accesso dal portale", icon: "user-round" }
      : ROLE_SUBJECT[row.actor_role] || { label: "Personale autorizzato", icon: "shield-check" };
  return {
    subject: subject.label,
    icon: subject.icon,
    own,
    activity: EVENT_ACTIVITY[row.event_code] || "Accesso ai dati",
  };
}
