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
    // C05.2 CS-C051-11: a value lost because its whole encounter was invalidated counts the same way (not superseded,
    // so a corrected chain is counted once, on its last link).
    const lost = row.status === "ENTERED_IN_ERROR" || (row.encounter_invalidated && !row.superseded_by_public_id);
    if (!lost || seen.has(row.code)) return false;
    const replaced = !all.some((other) => other.code === row.code && isValidatedCurrent(other) && new Date(other.effective_at) >= new Date(row.effective_at));
    if (replaced) seen.add(row.code);
    return replaced;
  });
};

// C05.2 Q-F05 extension (user decision 2026-12-12): why a parameter has no current definitive value. A value invalidated
// directly is the stated cause even when its encounter was invalidated later; otherwise the whole encounter was.
export const missingValueCause = (row) => (row?.status === "ENTERED_IN_ERROR" ? "RECORD" : "ENCOUNTER");

/** Shared Doctor/Nurse notice text. The rows are read only: nothing is modified and no older value becomes current. */
export const missingValueNotice = (row) => {
  const name = row?.display || row?.code || "il parametro";
  const cause = missingValueCause(row) === "RECORD"
    ? "l'ultimo valore definitivo registrato è stato invalidato e un valore preliminare non lo sostituisce."
    : "l'accesso in cui era stato registrato l'ultimo valore definitivo è stato invalidato; il valore non è stato modificato e resta nello storico, ma non è più corrente e un valore preliminare non lo sostituisce.";
  return `Nessun valore definitivo corrente per ${name}: ${cause}`;
};

/** Provenance of a historical value: the author only when the server sent it (full-dossier readers), the origin always. */
export const historicalValueProvenance = (row) => ({
  author: row?.recorder?.display_name || null,
  recordedAt: row?.recorder?.display_name ? row.recorded_at || null : null,
  origin: row?.status === "CORRECTED" || row?.replaces_public_id
    ? "Correzione di un valore precedente, registrata in un accesso valido"
    : "Valore definitivo registrato in un accesso valido",
});

// C05.1 BR-02, option C (user decision): for a parameter listed by missingCurrentValues, the most recent value of the
// same parameter that is still definitive and current (FINAL/CORRECTED, not invalidated, not superseded, not from an
// invalidated encounter), read only from the rows the server returned. It is HISTORY: callers show it apart from the
// current projection and never use it for indicators or calculations. null = no valid predecessor.
export const lastValidHistoricalValue = (rows, missing) => {
  if (!missing) return null;
  const limit = new Date(missing.effective_at);
  const time = (value) => new Date(value).getTime();
  return (rows || [])
    .filter((row) => row.code === missing.code && isValidatedCurrent(row) && new Date(row.effective_at) < limit)
    .reduce((best, row) => (!best || time(row.effective_at) > time(best.effective_at)
      || (time(row.effective_at) === time(best.effective_at) && time(row.recorded_at) > time(best.recorded_at)) ? row : best), null);
};

// C05.1 BR-02 option C: a list presented as «current» never shows, for a parameter without a current definitive value
// (missingCurrentValues), a value older than the invalidated one: that value is history, shown only in the separate block.
// Review CS-C051-01 / ADR-037 §8: a preliminary value NEWER than the invalidated one stays listed (the page marks it).
export const summaryObservations = (rows, limit = Infinity) => {
  const missing = new Map(missingCurrentValues(rows).map((row) => [row.code, new Date(row.effective_at)]));
  return currentObservations(rows).filter((row) => !missing.has(row.code)
    || (row.status === "PRELIMINARY" && new Date(row.effective_at) >= missing.get(row.code))).slice(0, limit);
};

// Pending allergy statements keep their meaning (presence, declared absence, unknown).
export const allergyStatementText = (row) => {
  if (row?.assertion === "KNOWN_ABSENT") return row.display ? `assenza di allergia dichiarata (${row.display})` : "Nessuna allergia nota";
  if (row?.assertion === "UNKNOWN") return "Informazione sulle allergie non disponibile";
  return row?.display || "allergia non specificata";
};

// C05.2 RV11 CSR-01/02: one «to verify» item for Doctor and Nurse: the real recorded state when it is not «active, not yet
// verified» (labels already used by the history) and the true invalidation causes; no single, false provenance.
const PENDING_STATE_TEXT = Object.freeze({ ENTERED_IN_ERROR: "annullata per errore", RESOLVED: "risolta", REFUTED: "esclusa dopo verifica", CONFIRMED: "verificata" });
export const pendingAllergyItemText = (row) => {
  const state = row?.status === "ENTERED_IN_ERROR" || row?.status === "RESOLVED" ? row.status
    : row?.verification_status === "REFUTED" || row?.verification_status === "CONFIRMED" ? row.verification_status : null;
  const causes = [
    row?.source_encounter_invalidated ? "registrata in un accesso clinico invalidato" : null,
    row?.assessment_encounter_invalidated ? "ultima valutazione in un accesso clinico invalidato" : null,
  ].filter(Boolean);
  const head = state ? `${allergyStatementText(row)}, stato registrato: ${PENDING_STATE_TEXT[state]}` : allergyStatementText(row);
  return causes.length ? `${head} (${causes.join(" e ")})` : head;
};

// C05.2 ADR-048 §4: an assertion is current only when ACTIVE, not refuted and not flagged non-current by the server
// (allowlist: any other or unknown state is history). A missing verification_status means UNCONFIRMED (legacy rows).
export const isCurrentAssertion = (row) =>
  Boolean(row) && row.status === "ACTIVE" && row.verification_status !== "REFUTED" && row.is_current !== false;

// Status shown in lists and histories. The invalidated origin stays a provenance label while unverified.
export const assertionStatusCode = (row) => {
  if (row?.status === "SUPERSEDED") return row.status;
  // RV04 CS-A1 / M15: the state set from an encounter later invalidated is kept but needs clinical review.
  if (row?.assessment_encounter_invalidated) return "VERIFICATION_REQUIRED";
  if (row?.status === "ENTERED_IN_ERROR") return row.status;
  if (row?.verification_status === "REFUTED") return "REFUTED";
  if (row?.status !== "ACTIVE") return row?.status;
  if (row?.verification_status === "CONFIRMED") return "CONFIRMED";
  if (row?.verification_required) return "VERIFICATION_REQUIRED";
  if (row?.source_encounter_invalidated) return "ENCOUNTER_INVALIDATED";
  return row?.status;
};

// C05.2 ADR-048 §4 (RV02 F1): three mutually exclusive tiers for a PRESENT current allergy; null = no alert (history).
// A confirmed verification wins over the invalidated origin; otherwise an invalidated origin is «to verify» and is
// never presented as documented (ADR-037 §7).
export const allergyTier = (row) => {
  // RV04 CS-A1 / M15: a PRESENT allergy whose last assessment came from an encounter later invalidated (refuted, resolved,
  // invalidated or confirmed there) is never hidden nor «documentata»: it is to verify. A superseded one is carried by
  // its replacement.
  if (row?.assertion === "PRESENT" && row.assessment_encounter_invalidated && row.status !== "SUPERSEDED") return "TO_VERIFY";
  if (!isCurrentAssertion(row) || row.assertion !== "PRESENT") return null;
  if (row.verification_status === "CONFIRMED") return "DOCUMENTED_VERIFIED";
  if (row.verification_required) return "TO_VERIFY";
  return "DOCUMENTED_UNVERIFIED";
};

// C05.2-final M3c / M3b: correction chains (X -> Y -> ...) whose correction is no longer reliable. A prudential,
// technical signal, NOT a clinical rule: it states that the chain is inconsistent and needs an authorized clinical
// re-evaluation, keeps every member's own text and recorded state, restores nothing as confirmed and never clears
// itself (the clearing rule is an open clinician question). Causes, in order:
// - CORRECTION_IN_INVALIDATED_ENCOUNTER (M3c): a replacement was created by a correction whose acting encounter is now
//   invalidated (the replacement's source encounter, or the superseded member's last assessment, is invalidated);
// - HEAD_ENTERED_IN_ERROR (M3b): the last statement of a chain of two or more was invalidated, so the earlier content
//   is no longer represented by any record.
// Uses only fields every allergy reader receives (Doctor full dossier and Nurse alert-only rows).
export const allergyChainReview = (rows) => {
  const list = (rows || []).filter((row) => row?.public_id);
  const byId = new Map(list.map((row) => [row.public_id, row]));
  const next = (row) => byId.get(row.superseded_by_public_id)
    ?? list.find((other) => other.replaces_public_id === row.public_id && other !== row);
  const roots = list.filter((row) => !row.replaces_public_id || !byId.has(row.replaces_public_id));
  const entries = [];
  for (const root of roots) {
    const members = [root]; const seen = new Set([root.public_id]);
    for (let item = next(root); item && !seen.has(item.public_id); item = next(item)) { members.push(item); seen.add(item.public_id); }
    const head = members.at(-1);
    const partial = Boolean(root.replaces_public_id);  // the origin exists but this reader did not receive it
    if (members.length < 2 && !partial) continue;
    const causes = [];
    if (members.some((item, index) => (index > 0 && item.source_encounter_invalidated)
      || (item.status === "SUPERSEDED" && item.assessment_encounter_invalidated))) causes.push("CORRECTION_IN_INVALIDATED_ENCOUNTER");
    if (head.status === "ENTERED_IN_ERROR") causes.push("HEAD_ENTERED_IN_ERROR");
    if (causes.length) entries.push(Object.freeze({ head, members: Object.freeze(members), causes: Object.freeze(causes) }));
  }
  return entries;
};
const CHAIN_CAUSE_TEXT = Object.freeze({
  CORRECTION_IN_INVALIDATED_ENCOUNTER: "correzione registrata in un accesso clinico invalidato",
  HEAD_ENTERED_IN_ERROR: "ultima voce della catena annullata per errore",
});
// One review item (RV23 CSF-03/04/06): every member's own statement (oldest first) joined by the explicit relation «corretta
// in» (earlier members are superseded by definition), the recorded state of the last statement always stated, the causes.
// A declared absence / unknown is worded as a declaration so it never reads as a bare «Nessuna allergia nota» inside a warning.
const chainMemberText = (row) => (row?.assertion && row.assertion !== "PRESENT" ? `dichiarazione «${allergyStatementText(row)}»` : allergyStatementText(row));
const chainHeadState = (row) => (row.status === "ENTERED_IN_ERROR" || row.status === "RESOLVED" ? PENDING_STATE_TEXT[row.status]
  : row.verification_status === "REFUTED" || row.verification_status === "CONFIRMED" ? PENDING_STATE_TEXT[row.verification_status] : "non verificata");
export const allergyChainReviewItemText = (entry) => {
  const chain = entry.members.map(chainMemberText).join(", corretta in ");
  return `${chain}; stato registrato dell’ultima voce: ${chainHeadState(entry.head)} (${entry.causes.map((cause) => CHAIN_CAUSE_TEXT[cause]).join(" e ")})`;
};

// Allergies: documented ones (verified or not) drive the clinical alert; statements known only from an invalidated
// encounter are shown separately as requiring authorized clinical verification (never hidden, never «documentata»).
// C05.2-final M3c/M3b: inconsistent correction chains are a third, separate list (`review`).
export const allergyAlerts = (rows) => {
  const current = (rows || []).filter(isCurrentAssertion);
  const tiers = (name) => current.filter((row) => allergyTier(row) === name);
  const verified = tiers("DOCUMENTED_VERIFIED"), unverified = tiers("DOCUMENTED_UNVERIFIED");
  return {
    confirmed: [...verified, ...unverified],
    verified, unverified,
    review: allergyChainReview(rows),
    // a non-PRESENT statement from an invalidated encounter (absence, unknown) also needs verification
    verification: [
      ...current.filter((row) => row.verification_required && row.verification_status !== "CONFIRMED" && !row.assessment_encounter_invalidated),
      ...(rows || []).filter((row) => allergyTier(row) === "TO_VERIFY" && row.assessment_encounter_invalidated),
    ],
  };
};

// Decision 2 (C01.2 final): four distinct allergy states. KNOWN_ABSENT never becomes "Allergia documentata";
// UNKNOWN or no valid statement means the information is not available.
export const allergyOverview = (rows) => {
  const { confirmed, verification, review } = allergyAlerts(rows);
  // a coded KNOWN_ABSENT is a specific absence (one substance), not a general "Nessuna allergia nota"
  const noneKnown = (rows || []).filter((row) => isCurrentAssertion(row) && row.assertion === "KNOWN_ABSENT" && !row.code && !row.verification_required);
  // C05.2-final M3c/M3b: a chain to re-evaluate never falls through to «Nessuna allergia nota» / «non disponibile».
  const state = confirmed.length ? "CONFIRMED" : verification.length ? "VERIFY" : review.length ? "REVIEW" : noneKnown.length ? "NONE_KNOWN" : "UNAVAILABLE";
  return { state, confirmed, verification, review, noneKnown };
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
// C10.1 D: the neutral codes in Italian; no specialty is inferred (ADR-029). Any other catalogue code keeps the previous
// rendering (the code, underscores as spaces), so two report types of one encounter stay distinguishable (review F1).
const REPORT_LABELS = { VISIT_REPORT: "Referto di visita", CLINICAL: "Referto clinico", V1_LEGACY: "Referto clinico", REPORT: "Referto" };
export const reportLabel = (type) => REPORT_LABELS[String(type || "").toUpperCase()] || String(type || "Referto").replaceAll("_", " ");
