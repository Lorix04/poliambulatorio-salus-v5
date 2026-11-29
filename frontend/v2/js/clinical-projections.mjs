// Current clinical projections (ADR-037). Pure functions: no DOM, no storage, testable in node.

// An observation belongs to the current projection unless it was entered in error or superseded by a correction.
export const isCurrentObservation = (row) =>
  Boolean(row) && row.status !== "ENTERED_IN_ERROR" && row.is_current !== false && !row.superseded_by_public_id && !row.encounter_invalidated;

export const currentObservations = (rows, limit = Infinity) => (rows || []).filter(isCurrentObservation).slice(0, limit);

// Status shown in histories: a corrected original is reported as superseded, never as an available value.
export const observationStatusCode = (row) => {
  if (row?.status === "ENTERED_IN_ERROR") return "ENTERED_IN_ERROR";
  if (row?.superseded_by_public_id) return "SUPERSEDED";
  if (row?.encounter_invalidated) return "ENCOUNTER_INVALIDATED";
  return row?.status;
};

// An invalidated correction does not restore the original: when no newer valid value of the same parameter exists,
// the absence of a current value is reported explicitly (ADR-037).
const isValidatedCurrent = (row) => isCurrentObservation(row) && ["FINAL", "CORRECTED"].includes(row.status);

export const missingCurrentValues = (rows) => {
  const all = rows || [];
  const seen = new Set();
  return all.filter((row) => {
    // Q-F05 (user decision): any invalidated value (direct or correction) without a newer definitive value counts.
    // The status before invalidation is not persisted, so an invalidated preliminary is treated the same way (prudent).
    if (row.status !== "ENTERED_IN_ERROR" || seen.has(row.code)) return false;
    const replaced = !all.some((other) => other.code === row.code && isValidatedCurrent(other) && new Date(other.effective_at) >= new Date(row.effective_at));
    if (replaced) seen.add(row.code);
    return replaced;
  });
};

// Pending allergy statements keep their meaning (presence, declared absence, unknown).
export const allergyStatementText = (row) => {
  if (row?.assertion === "KNOWN_ABSENT") return row.display ? `assenza di allergia dichiarata (${row.display})` : "Nessuna allergia nota";
  if (row?.assertion === "UNKNOWN") return "Informazione sulle allergie non disponibile";
  return row?.display || "allergia non specificata";
};

// Problems/medications recorded in an invalidated encounter are shown, marked by their source.
export const assertionStatusCode = (row) => {
  if (row?.verification_required) return "VERIFICATION_REQUIRED";
  if (row?.source_encounter_invalidated && row?.status !== "ENTERED_IN_ERROR") return "ENCOUNTER_INVALIDATED";
  return row?.status;
};

// Allergies: confirmed ones drive the clinical alert; statements known only from an invalidated encounter are shown
// separately as requiring authorized clinical verification (never hidden, never presented as confirmed).
export const allergyAlerts = (rows) => {
  const active = (rows || []).filter((row) => row.status !== "RESOLVED" && row.status !== "ENTERED_IN_ERROR");
  return {
    confirmed: active.filter((row) => !row.verification_required && row.assertion === "PRESENT"),
    verification: active.filter((row) => row.verification_required),
  };
};

// Decision 2 (C01.2 final): four distinct allergy states. KNOWN_ABSENT never becomes "Allergia documentata";
// UNKNOWN or no valid statement means the information is not available.
export const allergyOverview = (rows) => {
  const { confirmed, verification } = allergyAlerts(rows);
  // a coded KNOWN_ABSENT is a specific absence (one substance), not a general "Nessuna allergia nota"
  const noneKnown = (rows || []).filter((row) => row.status === "ACTIVE" && row.assertion === "KNOWN_ABSENT" && !row.code && !row.verification_required);
  const state = confirmed.length ? "CONFIRMED" : verification.length ? "VERIFY" : noneKnown.length ? "NONE_KNOWN" : "UNAVAILABLE";
  return { state, confirmed, verification, noneKnown };
};

// Appointment shown to Reception/Patient: an invalidated clinical access keeps CHECKED_IN (no annulment, slot kept)
// but must not look like an ordinary check-in.
export const appointmentStatusCode = (row, audience = "staff") => {
  if (row?.status !== "CHECKED_IN" || !row?.clinical_access_invalidated) return row?.status;
  return audience === "patient" ? "VISIT_RECORD_INVALIDATED" : "CLINICAL_ACCESS_INVALIDATED";
};

// Patient-facing status text: an invalidated report is never described as final.
export const reportStatusText = (status) => ({ AMENDED: "Aggiornato", ENTERED_IN_ERROR: "Invalidato" })[status] || "Finale";

export const reportViewKind = (report) => {
  if (report?.status === "DRAFT") return "draft";
  if (report?.status === "ENTERED_IN_ERROR") return "invalidated";
  return "final";
};

// Encounter pages show the most recent report that is still clinically valid; an invalidated one only when alone.
export const preferredReport = (items) => (items || []).find((row) => row.status !== "ENTERED_IN_ERROR") || (items || [])[0] || null;

// ADR-037 approved warning for an invalidated report and its historical attachments.
export const INVALIDATED_DOCUMENT_WARNING = "Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche.";

// MB-09: attachments of the non-draft versions of non-draft reports, one group per report. Clinically valid reports
// first; an invalidated report is flagged so its warning is shown before any of its attachments can be opened.
export const reportDocumentGroups = (reports) => (reports || [])
  .filter((report) => report && report.status !== "DRAFT")
  .map((report) => ({
    report,
    invalidated: report.status === "ENTERED_IN_ERROR",
    documents: (report.versions || []).filter((version) => version.status !== "DRAFT")
      .flatMap((version) => (version.documents || []).map((document) => ({ ...document, version_no: version.version_no }))),
  }))
  .filter((group) => group.documents.length)
  .sort((a, b) => Number(a.invalidated) - Number(b.invalidated));

// Lotto 2 / MB-15: the server refuses an ordinary open of an attachment whose report is now ENTERED_IN_ERROR.
export const isSourceInvalidated = (error) => error?.code === "DOCUMENT_SOURCE_INVALIDATED";

// MB-09 view model: every action of an invalidated group is described by its attachment label and by the warning.
export const reportDocumentGroupView = (group, id) => {
  const warningId = group.invalidated ? `${id}-warning` : null;
  return {
    warning: group.invalidated ? INVALIDATED_DOCUMENT_WARNING : null,
    warningId,
    rows: (group.documents || []).map((doc, index) => {
      const labelId = `${id}-doc-${index + 1}`;
      return { doc, labelId, label: `Allegato ${index + 1} · versione ${doc.version_no}`,
        action: group.invalidated ? "Apri documento invalidato" : "Apri",
        describedBy: [labelId, warningId].filter(Boolean).join(" ") };
    }),
  };
};

// MB-09 review F1: a group loaded as valid is opened only if its report is still valid now; otherwise the panel must be
// re-rendered with the warning first. A report no longer visible (undefined) is not opened either.
export const mayOpenWithoutRefresh = (group, latestStatus) =>
  Boolean(group?.invalidated) || (latestStatus !== undefined && latestStatus !== "ENTERED_IN_ERROR");

// No specialty is inferred from the report type (ADR-029): VISIT_REPORT is a neutral visit report.
export const reportLabel = (type) => {
  const label = String(type || "Referto").replaceAll("_", " ");
  return /^VISIT REPORT$/i.test(label) ? "Referto di visita" : label;
};
