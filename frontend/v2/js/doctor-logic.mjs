/** C05 Doctor — pure decision logic shared by the Doctor pages (no DOM, no network). */

const ROME = "Europe/Rome";
const freeze = (rows) => Object.freeze(rows.map((row) => Object.freeze(row)));

/** D-C05-01 (user decision 2026-12-10): closed reason lists, mirrored by the server (422 for any other code). */
export const ENCOUNTER_INVALIDATION_REASONS = freeze([
  { code: "WRONG_PATIENT", label: "Paziente errato" },
  { code: "WRONG_ENCOUNTER", label: "Accesso errato" },
  { code: "DATA_ENTRY_ERROR", label: "Errore di inserimento" },
  { code: "DUPLICATE_RECORD", label: "Registrazione duplicata" },
]);
export const OBSERVATION_CORRECTION_REASONS = freeze([
  { code: "TRANSCRIPTION_ERROR", label: "Errore di trascrizione" },
  { code: "MEASUREMENT_ERROR", label: "Errore di misurazione" },
  { code: "UNIT_ERROR", label: "Unità di misura errata" },
]);
export const REPORT_AMENDMENT_REASONS = freeze([
  { code: "CLINICAL_CORRECTION", label: "Correzione clinica" },
  { code: "ADDENDUM", label: "Integrazione" },
  { code: "TRANSCRIPTION_ERROR", label: "Errore di trascrizione" },
]);
const LABELS = new Map([...ENCOUNTER_INVALIDATION_REASONS, ...OBSERVATION_CORRECTION_REASONS, ...REPORT_AMENDMENT_REASONS]
  .map(({ code, label }) => [code, label]));
/** Human label of a reason code; codes recorded before the closed lists keep a readable fallback. */
export const reasonLabel = (code) => LABELS.get(code) ?? String(code || "").replaceAll("_", " ");

/** D-05 / FE-44: sections of a report body; every non-empty typed line stays its own paragraph. */
export function reportBodySections(body = "") {
  const sections = []; let current = { title: "Referto", paragraphs: [] };
  const headings = /^(Anamnesi|Esame obiettivo|Conclusioni|Indicazioni)\s*$/i;
  for (const raw of String(body ?? "").split(/\r?\n/)) {
    const line = raw.trim(); const match = line.match(headings);
    if (match) { if (current.paragraphs.length) sections.push(current); current = { title: match[1], paragraphs: [] }; }
    else if (line) current.paragraphs.push(line);
  }
  if (current.paragraphs.length || !sections.length) sections.push(current);
  return sections;
}

/** C05.1 EXT-C05-01 — outcome of a Doctor write, decided by what the server can prove.
 * The API serializes the response AFTER the commit, so any 5xx, a gateway error (502/503/504) or a lost response (no
 * status: timeout, network) may follow a committed write: «uncertain», never «not done». A 2xx whose body could not be
 * read is a confirmed write. Only a refusal (4xx) is certain: nothing was written. An idempotent create (FE-50 key) can be
 * retried safely; an If-Match update is verified by reloading (a repeat would get 412 if the first one was applied). */
const statusOf = (error) => Number(error?.status);
const uncertain = (retrySafe) => Object.freeze({
  kind: "uncertain", retrySafe,
  message: "Esito non confermato: il server non ha dato una risposta definitiva.",
  detail: retrySafe
    ? "Riprova: prima di ogni nuovo invio la pagina chiede al server se il tentativo precedente risulta già registrato, anche se nel frattempo hai ricaricato la pagina, chiuso la scheda, riavviato il browser o effettuato di nuovo l’accesso con lo stesso account. Un tentativo già registrato non verrà registrato due volte e ti viene segnalato prima del nuovo invio, anche se modifichi i dati: in quel caso controlla lo storico prima di procedere."
    : "Ricarica la pagina e verifica lo stato prima di ripetere l’operazione.",
});
// C05.2 EXT-C051-01: a 401 refuses only THIS attempt; an earlier uncertain attempt may be committed. C05.2-final (ADR-049,
// RV23 CSF-01): the server keeps the earlier operation of the same account, so the next submission is reconciled first.
const SESSION = Object.freeze({ kind: "session", retrySafe: false, message: "Sessione scaduta: questo tentativo non è stato registrato.",
  detail: "Accedi di nuovo con lo stesso account e riprova: prima del nuovo invio la pagina chiede al server se un tentativo precedente risulta già registrato. In caso di dubbio controlla lo storico." });
/** Shared first step of every classifier; null when the status is a specific refusal handled by the caller. */
function settledOutcome(error, { retrySafe, confirmed }) {
  const status = statusOf(error);
  if (status >= 200 && status < 300) return { kind: "confirmed", retrySafe: false, message: confirmed,
    detail: "Il server ha confermato l’operazione ma la risposta non è leggibile. Ricarica la pagina per vedere i dati aggiornati." };
  if (!status || status >= 500) return uncertain(retrySafe);
  // CS-C051-05: the first request with this key may still commit; keep the key and treat it as uncertain.
  // C10.2 B (BL-C101-03): a safe retry is claimed only where the command carries a key (was: always, also for keyless ones).
  if (status === 409 && error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return uncertain(retrySafe);
  if (status === 401) return SESSION;
  return null;
}
/** C08 (R01-BL-22): the server gave up waiting for a lock and rolled back, so the refusal is certain and nothing else is wrong.
 * Never sent again by itself. Null for any other error. */
const contended = (error, nothing = "questa richiesta non ha modificato nulla") => (statusOf(error) === 409 && error?.code === "LOCK_WAIT_TIMEOUT"
  ? { kind: "busy", message: `Un’altra operazione stava usando gli stessi dati: ${nothing}.`, detail: "Attendi qualche secondo e riprova." } : null);
/** Text of an outcome for places that show a single string (reason dialogs). */
export const outcomeText = (outcome) => [outcome.message, outcome.detail].filter(Boolean).join(" ");
/** C05.1 review A11Y-C051-02: in a reason dialog a write that may already be applied (confirmed, uncertain) is not an
 * error: warning tone and `settled` (the dialog removes its Confirm button). Every other outcome stays a plain string. */
export const dialogOutcome = (outcome) => (outcome.kind === "confirmed" || outcome.kind === "uncertain"
  ? { text: outcomeText(outcome), tone: "warning", settled: true } : outcomeText(outcome));

/** FE-50: one Idempotency-Key per logical operation. The key is kept while the outcome is uncertain, confirmed without a
 * readable body (CS-C051-02) or refused by an expired session (C05.2 EXT-C051-01): a repeat of the same values reuses
 * it, so the server replays instead of writing twice. It is replaced after a definite outcome (success read, refusal),
 * new values, another signed-in account, or the client age limit.
 * C05.2 EXT-C051-01: memory only (never persisted); with a `scope` the pending key survives a form rebuild in the same
 * page (module-level map); a full page reload loses it, so the page tells the user to check the history first.
 * The age limit (12 h) stays below the 24 h server retention of idempotency records: a key older than that is never
 * replayed against a record that may have been purged, and `expired()` reports it so the page can warn. */
export const OPERATION_KEY_MAX_AGE_MS = 12 * 60 * 60 * 1000;
const KEEP_KEY = new Set(["uncertain", "confirmed", "session"]);
const scopedKeys = new Map();
export const operationKeyNotice = () =>
  "Il tentativo precedente è troppo vecchio per essere riconosciuto: controlla lo storico prima di registrare di nuovo, la voce potrebbe essere già presente.";
export function createOperationKey(generate = () => globalThis.crypto.randomUUID(),
  { scope = null, principal = () => null, now = () => Date.now(), maxAgeMs = OPERATION_KEY_MAX_AGE_MS } = {}) {
  const state = scope ? (scopedKeys.get(scope) ?? scopedKeys.set(scope, {}).get(scope)) : {};
  let expired = false;
  const clear = () => { state.key = null; state.fingerprint = null; state.owner = null; state.createdAt = null; };
  return {
    for(payload) {
      const next = JSON.stringify(payload); const owner = principal() ?? null;
      expired = false;
      if (state.key && (next !== state.fingerprint || owner !== state.owner)) clear();
      if (state.key && now() - state.createdAt > maxAgeMs) { expired = true; clear(); }
      if (!state.key) { state.key = generate(); state.fingerprint = next; state.owner = owner; state.createdAt = now(); }
      return state.key;
    },
    settle(kind) { if (!KEEP_KEY.has(kind)) clear(); },
    expired() { return expired; },
  };
}

/** C05.2-final EXT-C051-01 / EXT-C052-02 (ADR-049): server-issued operation token for ONE logical create. Before every write
 * the server lists this account's unsettled operations of the same type on the same target and decides:
 * COMPLETED -> «completed-before» (no write; a new value needs `prepare({ newValue: rows })`, which acknowledges them);
 * IN_PROGRESS -> «in-progress» (no write); NOT_RECONCILABLE -> «not-reconcilable» (no write; `prepare({ acknowledged })`);
 * NOT_EXECUTED -> cancelled server-side (a late copy can never write), then a new token. Memory only: the key lives
 * until the outcome is settled; nothing is persisted in the browser and nothing is associated by payload. */
const SETTLED_OK = new Set(["done", "confirmed", "refresh-failed"]);
export function createServerOperation({ api, operation, targetType, targetId }) {
  let current = null, preparing = false;
  const fail = (error) => ({ kind: "unavailable", error });
  const blocking = async () => (await api.pendingOperations(targetId)).filter((row) => row.operation === operation);
  async function prepare({ newValue = null, acknowledged = null } = {}) {
    // RV21 A1 single flight: a second submission (double click, Enter) while one is being prepared or while an issued token
    // is not settled yet never issues a second token and never cancels the in-flight one.
    if (preparing || current) return { kind: "in-progress", rows: [] };
    preparing = true;
    try {
      for (const row of [...(newValue || []), ...(acknowledged || [])]) await api.acknowledgeOperation(row.operation_id);
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const rows = await blocking();
        const of = (status) => rows.filter((row) => row.status === status);
        if (of("IN_PROGRESS").length) return { kind: "in-progress", rows: of("IN_PROGRESS") };
        if (of("NOT_RECONCILABLE").length) return { kind: "not-reconcilable", rows: of("NOT_RECONCILABLE") };
        if (of("COMPLETED").length) return { kind: "completed-before", rows: of("COMPLETED") };
        let raced = false;
        for (const row of of("NOT_EXECUTED")) {
          try { await api.cancelOperation(row.operation_id); }
          catch (error) { if (Number(error?.status) === 409) { raced = true; break; } throw error; }  // consumed meanwhile: re-read
        }
        if (raced) continue;
        try { current = await api.issueOperation({ operation, target_type: targetType, target_public_id: targetId }); }
        catch (error) {
          // C06 ADR-049 Rev2: another tab of this account obtained a token after our read. Re-read and report it for
          // reconciliation; never issue another token or cancel anything in reaction to this refusal.
          if (error?.code !== "OPERATION_PENDING") throw error;
          const after = await blocking();
          const seen = (status) => after.filter((row) => row.status === status);
          if (seen("IN_PROGRESS").length) return { kind: "in-progress", rows: seen("IN_PROGRESS") };
          if (seen("NOT_RECONCILABLE").length) return { kind: "not-reconcilable", rows: seen("NOT_RECONCILABLE") };
          if (seen("COMPLETED").length) return { kind: "completed-before", rows: seen("COMPLETED") };
          return { kind: "pending-elsewhere", rows: after };
        }
        return { kind: "ready", key: current.key, operation_id: current.operation_id };
      }
      return { kind: "in-progress", rows: [] };
    } catch (error) { return fail(error); } finally { preparing = false; }
  }
  return {
    prepare,
    /** RV21 A1 follow-up: called in the `finally` of the invocation that obtained `key`. Forgets the token only if it is still
     * that one (an unexpected error before settle() never strands the form; another invocation can never free it). */
    release(key) { if (key && current?.key === key) current = null; },
    /** Definitive success: acknowledged (best effort). Anything else: forgotten here; the next prepare() asks the server.
     * C06 (ADR-049 Rev2): returns a promise that resolves true once acknowledged, false otherwise (never rejects), so a
     * caller writing several values in sequence (Nurse) can wait for it before asking the next token. */
    settle(kind) {
      const token = current; current = null;
      // RV23 CSF-02: one retry of a failed acknowledge (an unacknowledged success would block the next record of the same type).
      const ack = () => api.acknowledgeOperation(token.operation_id);
      if (!token || !SETTLED_OK.has(kind)) return Promise.resolve(false);
      return Promise.resolve().then(ack).catch(() => new Promise((resolve) => setTimeout(resolve, 1)).then(ack)).then(() => true, () => false);
    },
  };
}
const romeTime = new Intl.DateTimeFormat("it-IT", { timeZone: "Europe/Rome", hour: "2-digit", minute: "2-digit" });
/** Words for a prepare() that did not allow a write. No clinical data: time of the earlier submission only. */
export function serverOperationNotice(result) {
  const at = (result.rows || []).map((row) => (row.created_at ? romeTime.format(new Date(row.created_at)) : null)).filter(Boolean);
  const when = at.length ? ` (ore ${at.join(", ")})` : "";
  // RV23 CSF-01/CSF-02: the check is by type and access, not by value, and the list on screen may predate that submission.
  if (result.kind === "completed-before") return { kind: "uncertain", message: `Un invio precedente dello stesso tipo su questo accesso risulta già registrato${when}.`,
    detail: "L’elenco mostrato potrebbe non includerlo: ricarica la pagina e controlla lo storico prima di procedere. Se si tratta davvero di un nuovo valore, usa «Registra come nuovo valore».", action: "Registra come nuovo valore" };
  if (result.kind === "in-progress") return { kind: "uncertain", message: "Un invio precedente è ancora in elaborazione.",
    detail: "Attendi qualche secondo e riprova: nessun nuovo dato è stato inviato." };
  // C06 ADR-049 Rev2: an operation of the same type was started meanwhile (typically in another tab) and is not settled.
  if (result.kind === "pending-elsewhere") return { kind: "uncertain", message: `Un altro invio dello stesso tipo su questo accesso è stato avviato, forse in un’altra scheda${when}.`,
    detail: "Nessun nuovo dato è stato inviato. Ricarica la pagina e controlla lo storico; se il valore non risulta registrato, riprova." };
  if (result.kind === "not-reconcilable") return { kind: "uncertain", message: `L’esito di un invio precedente non è più verificabile con le tue autorizzazioni attuali${when}.`,
    detail: "Controlla lo storico prima di procedere.", action: "Ho controllato lo storico" };
  // C08-D (OT-01): the server limits how many operations an account may open; refused before anything was sent.
  if (Number(result.error?.status) === 429) return { kind: "failed", message: "Troppe registrazioni in poco tempo.", detail: "Nessun dato è stato inviato. Ciò che non è registrato resta nei campi: attendi qualche minuto e riprova." };
  if (Number(result.error?.status) === 401) return { kind: "session", message: "Sessione scaduta.", detail: "Accedi di nuovo: nessun dato è stato inviato." };
  return { kind: "failed", message: "Impossibile verificare gli invii precedenti.", detail: "Nessun dato è stato inviato. Riprova tra poco." };
}

/** C05.2 EXT-C051-02: the write and the follow-up refresh are separate steps. Only an error of the write itself is
 * classified; once the write is confirmed, a failed refresh (thrown, or `false` from a page `load` that rendered its own
 * error) yields «refresh-failed»: the write is registered and must not be repeated. Keys are settled by the write only. */
/** C05.2 EXT-C051-03: SHA-256 (hex) of the file bytes for the upload key fingerprint; computed in memory, never stored. */
export async function fileFingerprint(file) {
  if (!file?.arrayBuffer) return null;
  const digest = await globalThis.crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
export const refreshFailed = (written) => Object.freeze({ kind: "refresh-failed", retrySafe: false, message: written,
  detail: "L’aggiornamento della pagina non è riuscito: ricarica la pagina per vedere i dati aggiornati. Non ripetere l’operazione: è già registrata." });
export async function performWrite({ mutate, refresh = async () => true, keys = null, classify, written }) {
  let result;
  try { result = await mutate(); } catch (error) {
    const outcome = classify(error); keys?.settle(outcome.kind);
    return { written: outcome.kind === "confirmed", outcome, result: null };
  }
  keys?.settle("done");
  let refreshed;
  try { refreshed = (await refresh(result)) !== false; } catch { refreshed = false; }
  return { written: true, result, outcome: refreshed ? null : refreshFailed(written) };
}

/** C05.2 §9: an idempotent replay (header Idempotency-Replayed) returns the CURRENT record. The original request was
 * registered once; the message states that, and the current state when it is no longer valid. Never re-mutates. */
export function replayNotice(result, written) {
  if (result?.headers?.get?.("Idempotency-Replayed") !== "true") return written;
  const status = result?.payload?.data?.status ?? result?.payload?.data?.clinical_status;
  const head = "Questa richiesta era già stata registrata: nessun nuovo valore è stato creato.";
  if (!status) return `${head} Non è stato possibile verificare lo stato attuale: ricarica la pagina.`;
  const data = result.payload.data;
  if (status === "ENTERED_IN_ERROR") return `${head} La registrazione risulta ora invalidata e non è un valore corrente.`;
  // C05.2 §9: not current for another reason (whole access invalidated, corrected later, other): said, never hidden.
  if (data.encounter_invalidated) return `${head} L’accesso in cui era stata registrata è stato invalidato: non è un valore corrente.`;
  if (data.superseded_by_public_id) return `${head} La registrazione è stata poi corretta: non è un valore corrente.`;
  if (data.is_current === false) return `${head} La registrazione non è un valore corrente: verifica lo storico.`;
  return head;
}

/** The server refuses a longer body (reports/api.py). */
export const REPORT_BODY_LIMIT_TEXT = "100.000";
const IDEMPOTENT_REPORT_ACTIONS = new Set(["create", "upload"]);
/** D-06 / CS-04 / FE-49: report create, save, finalize, amendment, invalidation and upload failures by status. */
export function reportMutationFailure(error, action) {
  const settled = settledOutcome(error, { retrySafe: IDEMPOTENT_REPORT_ACTIONS.has(action),
    confirmed: action === "upload" ? "Documento registrato." : action === "create" ? "Bozza registrata." : "Operazione sul referto registrata." });
  // CS-C051-04: an uncertain text save is verified by reloading, which replaces the unsaved text: warn first.
  if (settled?.kind === "uncertain" && (action === "draft" || action === "amendments")) return { ...settled,
    detail: "Copia il testo che hai scritto, poi ricarica la pagina e verifica lo stato prima di ripetere l’operazione." };
  const busy = settled || contended(error);
  if (busy) return busy;
  const status = statusOf(error);
  if (status === 412) return { kind: "stale", message: "Il referto è stato modificato in un’altra sessione.",
    detail: "Copia il testo che hai scritto prima di ricaricare: «Ricarica la versione corrente» lo sostituisce con la versione salvata." };
  if (status === 409) return { kind: "conflict", message: action === "amendments"
    ? "La versione corrente è cambiata o lo stato del referto non consente la correzione."
    : "Lo stato attuale del referto o dell’accesso non consente questa operazione.", detail: "Ricarica per vedere lo stato aggiornato." };
  if (status === 404) return { kind: "gone", message: "Referto o accesso non più disponibile.",
    detail: "L’autorizzazione potrebbe essere scaduta o revocata (fine del periodo di follow-up)." };
  if (status === 403) return { kind: "forbidden", message: "Operazione non consentita al tuo ruolo.", detail: null };
  if (status === 413) return { kind: "invalid", message: "File troppo grande (massimo 10 MB).", detail: null };
  if (status === 415) return { kind: "invalid", message: "Formato del file non accettato: usa PDF, JPEG o PNG.", detail: null };
  if (status === 422) return { kind: "invalid", message: action === "upload" ? "File non accettato: controlla il file selezionato."
    : action === "entered-in-error" ? "Dati non validi: controlla il motivo."
    : `Dati non validi: il testo può avere al massimo ${REPORT_BODY_LIMIT_TEXT} caratteri.${{ amendments: " Controlla anche il motivo.", create: " Controlla anche il tipo." }[action] || ""}`, detail: null };
  // Any other refusal (4xx) is certain: nothing was written.
  const failed = { draft: "Bozza non salvata.", finalize: "Finalizzazione non completata.", amendments: "Correzione non completata.",
    "entered-in-error": "Invalidazione non completata.", create: "Bozza non creata.", upload: "Caricamento non completato." }[action];
  return { kind: "failed", message: failed || "Operazione non completata.", detail: "Il testo resta nell’editor." };
}

/** C05.2 §9: after a refused amendment (409) the report is read again; the message states its verified state. When the
 * state could not be read (`current` null) or the outcome is not a refusal, the outcome is returned unchanged. */
export function amendmentOutcome(outcome, current, baseVersion) {
  if (outcome?.kind !== "conflict" || !current) return outcome;
  if (current.status === "ENTERED_IN_ERROR") return { ...outcome, message: "Il referto risulta invalidato: la correzione non è stata creata.",
    detail: "Un referto invalidato non può essere corretto. Copia il testo che hai scritto se ti serve." };
  const latest = Math.max(0, ...(current.versions || []).map((v) => v.version_no || 0));
  if (latest > baseVersion) return { ...outcome, message: "Nel frattempo è stata registrata una nuova versione del referto: la correzione non è stata creata.",
    detail: "Copia il testo che hai scritto, poi ricarica per partire dalla versione corrente." };
  return outcome;
}

/** RV-FE F4: correction or invalidation of an observation, or invalidation of an encounter, worded for that record. */
export function recordMutationFailure(error, resource) {
  const settled = settledOutcome(error, { retrySafe: false, confirmed: resource === "encounter" ? "Invalidazione registrata." : "Operazione sul valore registrata." });
  const busy = settled || contended(error);
  if (busy) return busy;
  const status = statusOf(error); const what = resource === "encounter" ? "L’accesso" : "Il valore";
  if (status === 412) return { kind: "stale", message: `${what === "Il valore" ? "Il valore è stato modificato" : "L’accesso è stato modificato"} in un’altra sessione.`,
    detail: "Chiudi la finestra e ricarica la pagina per vedere la versione corrente." };
  if (status === 409) return { kind: "conflict", message: "Lo stato attuale dell’accesso non consente questa operazione.", detail: "Ricarica la pagina per vedere lo stato aggiornato." };
  if (status === 404) return { kind: "gone", message: `${resource === "encounter" ? "Accesso" : "Valore o accesso"} non più disponibile.`,
    detail: "L’autorizzazione potrebbe essere scaduta o revocata." };
  if (status === 403) return { kind: "forbidden", message: "Operazione non consentita al tuo ruolo.", detail: null };
  if (status === 422) return { kind: "invalid", message: "Dati non validi: controlla il valore e il motivo.", detail: null };
  return { kind: "failed", message: resource === "encounter" ? "Invalidazione non completata." : "Operazione sul valore non completata.", detail: null };
}

/** MB-02: an allergy, problem, medication or a new observation that could not be recorded (idempotent creates, FE-50). */
export function assertionFailure(error, kind) {
  const settled = settledOutcome(error, { retrySafe: true, confirmed: kind === "observations" ? "Parametro registrato." : "Voce registrata." });
  if (settled) return settled;
  const status = statusOf(error);
  // RV-CS CS-C05-01: only the unique-index conflict (RESOURCE_CONFLICT) is a duplicate; a state conflict records nothing.
  if (status === 409 && kind === "allergies" && error.code === "RESOURCE_CONFLICT") return { kind: "duplicate",
    message: "Questa allergia è già registrata come attiva per il paziente: non può essere registrata una seconda volta.", detail: null };
  // R01 closure Q05: the server gave up waiting for a lock and rolled back; the token is unused, a new attempt is a new operation.
  const busy = contended(error, kind === "participants" ? "questa richiesta non ha assegnato l’attività" : "la voce non è stata registrata");
  if (busy) return busy;
  if (status === 409 && error?.code === "IDEMPOTENCY_CONFLICT") return { kind: "conflict",
    message: "I dati sono cambiati rispetto al tentativo precedente: la voce non è stata registrata.", detail: "Ricarica la pagina e verifica prima di registrare di nuovo." };
  if (status === 409) return { kind: "conflict", message: "La voce non è stata registrata: lo stato dell’accesso non consente la registrazione.", detail: "Ricarica la pagina." };
  if (status === 404) return { kind: "gone", message: "Accesso non più disponibile.", detail: null };
  if (status === 422) return { kind: "invalid", message: "Dati non validi: controlla la voce selezionata.", detail: null };
  return { kind: "failed", message: "Registrazione non completata.", detail: null };
}

/** C03.1 R9 / ADR-044 D5: failure of Start or Complete. A 404 means the access is no longer available to this Doctor
 * (check-in rectified by Reception, relationship revoked): the page drops the patient context ("gone").
 * C05.1 EXT-C05-01: a 5xx or a lost response may follow the committed transition (If-Match: reload to verify). */
export function encounterCommandFailure(error, { completing = false } = {}) {
  const settled = settledOutcome(error, { retrySafe: false, confirmed: completing ? "Completamento dell’accesso registrato." : "Avvio dell’accesso registrato." });
  const busy = settled || contended(error);
  if (busy) return busy;
  const status = statusOf(error);
  if (status === 412) return { kind: "stale", message: "L’accesso è stato aggiornato in un’altra sessione.", detail: "Ricarica la pagina per vedere lo stato corrente." };
  if (status === 404) return { kind: "gone", message: "Questo accesso non è più disponibile.", detail: "Il check-in potrebbe essere stato rettificato dalla segreteria oppure l’autorizzazione è stata revocata. I dati del paziente non sono più mostrati." };
  if (status === 409) return { kind: "conflict", message: "Lo stato attuale dell’accesso non consente questa operazione.", detail: "Ricarica la pagina per vedere lo stato aggiornato." };
  return { kind: "failed", message: completing ? "Completamento non riuscito." : "Avvio non riuscito.", detail: null };
}

/** D-01 / FE-45: the server requires an allergen only when the allergy is declared PRESENT. */
export const allergyCodeRequired = (assertion) => assertion === "PRESENT";

/** C05.1 FE-69: the server returns only today's open accesses (Europe/Rome local day), in start order. */
const romeDay = new Intl.DateTimeFormat("en-CA", { timeZone: ROME, year: "numeric", month: "2-digit", day: "2-digit" });
export const todayWorklistQuery = (now = new Date()) => ({ local_date: romeDay.format(now), status: ["PLANNED", "IN_PROGRESS"], order: "starts_at" });
/** C05.1 FE-69: the accesses list is paginated by the server, most recent first. */
export const accessesQuery = () => ({ order: "-starts_at" });

/** D-04: the next patient to see today: the earliest PLANNED access, late ones included and flagged. */
export function doctorNextAccess(todayRows, now = new Date()) {
  const planned = todayRows.filter((row) => row.status === "PLANNED" && Number.isFinite(Date.parse(row.appointment?.starts_at)))
    .sort((a, b) => Date.parse(a.appointment.starts_at) - Date.parse(b.appointment.starts_at));
  if (!planned.length) return null;
  return { row: planned[0], late: Date.parse(planned[0].appointment.starts_at) < now.getTime() };
}

const timeFormat = new Intl.DateTimeFormat("it-IT", { timeZone: ROME, hour: "2-digit", minute: "2-digit" });
const dateTimeFormat = new Intl.DateTimeFormat("it-IT", { timeZone: ROME, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
/** D-03: «Accessi» lists several days, so each row carries its date; «Oggi» keeps the time only. */
export function worklistWhen(value, { withDate = false } = {}) {
  const date = new Date(value); if (Number.isNaN(date.valueOf())) return "";
  return (withDate ? dateTimeFormat : timeFormat).format(date);
}

/** D-17: a released report shows whether its current version is the first final one or a correction. */
export const reportStatusLabel = (status) => (status === "AMENDED" ? "Corretto" : "Finalizzato");

/** C05.1 CS-10 / L2-BL-01: the identity a report list row shows (server fields only; nothing is guessed). */
export function reportListIdentity(row) {
  const person = row.patient ? `${row.patient.first_name || ""} ${row.patient.last_name || ""}`.trim() : "";
  return {
    patient: person || "Paziente non indicato",
    birthDate: row.patient?.date_of_birth || null,
    author: row.author ? (row.author.is_self ? "Redatto da te" : `Redatto da ${row.author.display_name}`) : null,
    version: Number.isInteger(row.version_no) ? `Versione ${row.version_no}` : null,
  };
}

/** C05.1 RV-5: empty the live region, then write the message in a later task, so an identical repeated message is a
 * real change for screen readers; a newer announcement cancels a pending one (the last message wins). */
const pendingAnnouncements = new WeakMap();
export function announceStatus(region, message, { schedule = setTimeout, cancel = clearTimeout, delay = 100 } = {}) {
  if (!region) return;
  if (pendingAnnouncements.has(region)) cancel(pendingAnnouncements.get(region));
  region.textContent = "";
  pendingAnnouncements.set(region, schedule(() => { pendingAnnouncements.delete(region); region.textContent = message; }, delay));
}
