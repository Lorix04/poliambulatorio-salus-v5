/** C05.2 ADR-048 — pure Doctor logic for the assertion lifecycle (A verify, B correct, C invalidate, D resolve).
 * No DOM, no network. The server is the authority: these helpers only mirror its rules to offer the right actions and
 * to word outcomes. Code lists are the closed QA/demo lists of the server (clinical validation pending: M2, M3). */
import { ENCOUNTER_INVALIDATION_REASONS, reasonLabel } from "./doctor-logic.mjs";
import { allergyChainReviewItemText, pendingAllergyItemText } from "./clinical-projections.mjs";

const freeze = (rows) => Object.freeze(rows.map((row) => Object.freeze(row)));

export const ASSERTION_VERIFICATION_METHODS = freeze([
  { code: "CLINICAL_HISTORY_REVIEW", label: "Revisione della storia clinica" },
  { code: "PATIENT_CONFIRMATION", label: "Conferma del paziente" },
  { code: "DOCUMENT_REVIEW", label: "Revisione della documentazione" },
]);
export const ASSERTION_CORRECTION_REASONS = freeze([{ code: "TRANSCRIPTION_ERROR", label: "Errore di trascrizione" }]);
export const ASSERTION_INVALIDATION_REASONS = ENCOUNTER_INVALIDATION_REASONS;

const METHOD_LABELS = new Map(ASSERTION_VERIFICATION_METHODS.map(({ code, label }) => [code, label]));
const TAGS = Object.freeze({ allergies: "allergy", problems: "problem", medications: "medication" });
export const ACTION_PATHS = Object.freeze({ verify: "verification", correct: "correction", invalidate: "entered-in-error", resolve: "resolution" });
export const ACTION_LABELS = Object.freeze({ verify: "Verifica", correct: "Correggi", invalidate: "Annulla per errore", resolve: "Risolvi" });

/** Strong If-Match of the version read: "<allergy|problem|medication>:<public_id>:<version>". */
export const assertionEtag = (kind, row) => `"${TAGS[kind]}:${row.public_id}:${row.version}"`;

/** Actions the server would accept now (ADR-048 §3), in display order. Only from an IN_PROGRESS acting encounter. */
export function assertionActions(kind, row, encounter) {
  if (encounter?.status !== "IN_PROGRESS" || !row) return [];
  const status = row.status, verification = row.verification_status || "UNCONFIRMED";
  if (status === "SUPERSEDED" || status === "ENTERED_IN_ERROR") return [];
  const present = kind !== "allergies" || row.assertion === "PRESENT";
  const active = status === "ACTIVE" && verification !== "REFUTED";
  const actions = [];
  if (status === "ACTIVE" && verification === "UNCONFIRMED" && present) actions.push("verify");
  if (active && !row.verification_required) {
    actions.push("correct");
    if (present) actions.push("resolve");
  }
  actions.push("invalidate");
  return actions;
}

const statusOf = (error) => Number(error?.status ?? 0);

/** Outcome of a failed A-D command. These commands are at most once (If-Match, no Idempotency-Key): after an uncertain
 * outcome the page re-reads the state instead of resending (a resend would get 412 anyway). */
export function assessmentFailure(error) {
  const status = statusOf(error);
  if (status >= 200 && status < 300) return { kind: "confirmed", retrySafe: false, message: "Operazione registrata.",
    detail: "Il server ha confermato l’operazione ma la risposta non è leggibile: rileggo lo stato corrente." };
  if (!status || status >= 500) return { kind: "uncertain", retrySafe: false, message: "Esito non confermato.",
    detail: "L’operazione potrebbe essere stata registrata: rileggo lo stato corrente prima di qualsiasi nuovo tentativo." };
  if (status === 401) return { kind: "session", retrySafe: false, message: "Sessione scaduta.", detail: "Accedi di nuovo: lo stato verrà riletto." };
  if (status === 412) return { kind: "stale", retrySafe: false, message: "La voce risulta modificata dopo l’ultima lettura.",
    detail: "Rileggo lo stato corrente: controlla lo storico della voce prima di procedere." };
  // RV5-9: the request gave up waiting for another one: nothing was changed, and not because of the state of the item.
  if (error?.code === "LOCK_WAIT_TIMEOUT") return { kind: "busy", retrySafe: true, message: "Voce non modificata: un’altra operazione stava usando gli stessi dati.",
    detail: "Attendi qualche secondo e riprova." };
  if (status === 409) return { kind: "conflict", retrySafe: false, message: "Lo stato attuale della voce non consente questa operazione.",
    detail: "Rileggo lo stato corrente." };
  if (status === 404) return { kind: "gone", retrySafe: false, message: "Voce o accesso non più disponibile.", detail: "L’autorizzazione potrebbe essere scaduta o revocata." };
  if (status === 403) return { kind: "forbidden", retrySafe: false, message: "Operazione non consentita al tuo ruolo.", detail: null };
  if (status === 422) return { kind: "invalid", retrySafe: false, message: "Dati non validi: controlla i campi e il motivo.", detail: null };
  return { kind: "failed", retrySafe: false, message: "Operazione non completata.", detail: null };
}

const OPERATION = Object.freeze({ verify: "VERIFY", correct: "CORRECT", invalidate: "ENTER_IN_ERROR", resolve: "RESOLVE" });
const minuteOf = (value) => { const time = Date.parse(value ?? ""); return Number.isNaN(time) ? null : Math.floor(time / 60000); };
const FREE_TEXT = ["note", "dosage_text", "onset_at", "started_at"];
/** Does the history entry carry exactly the data of this request? null = the re-read cannot tell (CORRECT replacement unreadable). */
const sameData = {
  verify: (item, body) => item.method_code === body.method_code && item.to_verification === body.outcome,
  invalidate: (item, body) => item.reason_code === body.reason_code,
  resolve: (item, body) => minuteOf(item.effective_at) !== null && minuteOf(item.effective_at) === minuteOf(body.effective_at),
  correct: (item, body, rows) => {
    const replacement = (rows || []).find((other) => other.public_id === item.replacement_public_id);
    if (!replacement) return null;
    return item.reason_code === body.reason_code && (replacement.clinical_code_public_id ?? null) === (body.clinical_code_public_id ?? null)
      && (body.assertion === undefined || replacement.assertion === body.assertion);
  },
};
const RELOAD = "Usa «Ricarica la versione corrente» e controlla lo storico della voce prima di procedere.";
const UNRECONCILABLE = Object.freeze({ kind: "unreconcilable", message: "Esito non riconciliabile automaticamente.",
  detail: `La rilettura non permette di stabilire se la tua richiesta è stata registrata. ${RELOAD}` });

/** C05.2-final EXT-C052-01: after a 412 / uncertain outcome and a re-read, was THIS request recorded? An A-D command carries
 * If-Match on the version read, so the only entry it can produce is the one with target_version === expectedVersion + 1:
 * its author (actor.is_self) and its data decide. «Not applied» is said only when that entry proves it. */
export function assessmentReconcile(action, body, current, { expectedVersion = null, rows = null } = {}) {
  if (!current) return { kind: "gone", message: "Voce non più disponibile.", detail: "L’autorizzazione potrebbe essere scaduta o revocata: l’esito non è verificabile." };
  const history = current.history;
  if (!Array.isArray(history) || !Number.isInteger(expectedVersion) || !sameData[action]) return UNRECONCILABLE;
  const produced = history.find((item) => item.target_version === expectedVersion + 1);
  if (!produced) {
    if (current.version === expectedVersion) return { kind: "undetermined", message: "Esito non determinabile dalla rilettura.",
      detail: "La voce non risulta ancora modificata, ma la richiesta potrebbe essere ancora in elaborazione. Un nuovo invio con la stessa versione non può essere registrato due volte. " + RELOAD };
    return UNRECONCILABLE;
  }
  const mine = produced.actor?.is_self === true && produced.operation === OPERATION[action];
  if (!mine) return { kind: "other", message: "La voce è stata modificata da un’altra operazione prima della tua: la tua richiesta non è stata applicata.",
    detail: `Lo storico indica chi ha registrato la modifica e quando. ${RELOAD}` };
  const same = sameData[action](produced, body || {}, rows);
  if (same === null) return UNRECONCILABLE;
  if (!same) return { kind: "different", message: "Risulta registrata una tua operazione dello stesso tipo ma con dati diversi: la richiesta appena inviata non è stata applicata.",
    detail: `Può trattarsi di un invio da un’altra scheda o di un tentativo precedente. ${RELOAD}` };
  // C05.2-final clinical review CSF-08: free text sent with a CORRECT is not readable here, so equality cannot be proven.
  if (action === "correct" && FREE_TEXT.some((name) => body?.[name] !== null && body?.[name] !== undefined && body?.[name] !== ""))
    return { kind: "unreconcilable", message: "Esito non riconciliabile automaticamente.",
      detail: `Risulta una tua correzione con lo stesso motivo e lo stesso codice, ma i campi di testo libero non sono rileggibili qui: non è possibile stabilire se coincidono con la richiesta appena inviata. ${RELOAD}` };
  const notes = ["Lo storico della voce riporta la tua operazione con gli stessi dati."];
  if (current.version > expectedVersion + 1) notes.push("Dopo la tua operazione la voce è stata modificata di nuovo: controlla lo storico.");
  return { kind: "already", message: "La tua richiesta risulta già registrata.", detail: notes.join(" ") };
}
/** Outcomes of the reconcile after which the version read is stale or the result unknown: only reload or back. */
export const RECONCILE_RELOAD_KINDS = Object.freeze(["stale", "conflict", "uncertain", "other", "different", "undetermined", "unreconcilable"]);

/** C05.2 §16 a11y review A1: `max` for a resolution date (datetime-local, local time, to the minute): never in the future. */
// §16 clinical-safety review CS52-02: the pending-allergy notice names the real cause of each statement (recorded in an
// invalidated encounter, or last assessed in one), never a single false provenance; both still need authorized review.
// Final clinical review RV11 CSR-02: the server refuses VERIFY on most flagged rows, so the closing sentence asks for an
// authorized clinical assessment and each item states its recorded state (shared pendingAllergyItemText, also Nurse).
export function pendingAllergyNotice(rows) {
  // Final a11y review F4: «;» separates statements, «e» joins the causes of one statement; plural wording for several.
  const items = (rows || []).map(pendingAllergyItemText);
  return items.length > 1
    ? `Dichiarazioni allergiche da verificare: ${items.join("; ")}. Ogni voce richiede valutazione clinica autorizzata.`
    : `Dichiarazione allergica da verificare: ${items.join("; ")}. Richiede valutazione clinica autorizzata.`;
}

/** C05.2-final M3c/M3b: correction chains to re-evaluate (prudential signal, no clinical conclusion, never cleared
 * automatically). Separate from «documented» and «to verify»; the wording is pending clinician validation. */
export function allergyChainReviewNotice(entries) {
  const items = (entries || []).map(allergyChainReviewItemText);
  return `Informazioni sulle allergie da rivalutare: ${items.join("; ")}. La catena delle correzioni non è coerente e non consente `
    + "nessuna conclusione automatica: richiede valutazione clinica autorizzata.";
}

export function resolveDateMax(now = new Date()) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`;
}

/** Provenance labels, separate from the verification badge (RV04 CS-A3, ADR-048 §4). */
export function assertionProvenance(row) {
  const labels = [];
  if (row?.source_encounter_invalidated) labels.push("ENCOUNTER_INVALIDATED");
  if (row?.assessment_encounter_invalidated) labels.push("ASSESSMENT_ENCOUNTER_INVALIDATED");
  return labels;
}

const romeDate = new Intl.DateTimeFormat("it-IT", { timeZone: "Europe/Rome", dateStyle: "medium", timeStyle: "short" });
const when = (value) => { const date = value ? new Date(value) : null; return date && !Number.isNaN(date.valueOf()) ? romeDate.format(date) : "data non disponibile"; };
const OPERATION_TEXT = Object.freeze({ CORRECT: "Corretta", ENTER_IN_ERROR: "Annullata per errore", RESOLVE: "Risolta" });

/** One history line (decisions 4-5): what, how or why, who, when. */
export function historyEntryText(entry) {
  const what = entry.operation === "VERIFY" ? (entry.to_verification === "REFUTED" ? "Esclusa dopo verifica" : "Verificata")
    : OPERATION_TEXT[entry.operation] || String(entry.operation || "").replaceAll("_", " ");
  const how = entry.method_code ? METHOD_LABELS.get(entry.method_code) ?? entry.method_code
    : entry.reason_code ? reasonLabel(entry.reason_code) : null;
  const parts = [what];
  if (how) parts.push(how);
  if (entry.operation === "RESOLVE" && entry.effective_at) parts.push(`dal ${when(entry.effective_at)}`);
  parts.push(entry.actor?.display_name || "operatore non disponibile", `registrata il ${when(entry.recorded_at)}`);
  if (entry.acting_encounter_invalidated) parts.push("da un accesso poi invalidato: da verificare");
  return parts.join(" · ");
}
