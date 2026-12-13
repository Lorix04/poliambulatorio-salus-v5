// C02: one place that turns identity API error codes (docs/v2/error-catalog.md) into Italian user messages.
// The code decides the message, never the raw server text; unknown failures get an honest generic message.

const NETWORK = "Servizio non raggiungibile. Controlla la connessione e riprova tra poco.";
const SERVER = "Il servizio non è disponibile in questo momento. Riprova tra poco.";

// C04.1 F34: shown only after the server verified the credentials (403 PORTAL_ACCESS_UNAVAILABLE, never for a wrong password).
const PORTAL = "Accesso al portale non disponibile. Il tuo account non è attualmente abilitato al portale paziente. Contatta la struttura per ricevere assistenza.";

const BY_OPERATION = Object.freeze({
  login: {
    PORTAL_ACCESS_UNAVAILABLE: PORTAL,
    UNAUTHENTICATED: "Credenziali non valide o accesso non consentito per questa area.",
    RATE_LIMITED: "Troppi tentativi. Attendi qualche minuto prima di riprovare oppure usa l’accesso con verifica rafforzata.",
  },
  verified: {
    PORTAL_ACCESS_UNAVAILABLE: PORTAL,
    UNAUTHENTICATED: "Verifica non riuscita. Controlla e-mail, password e secondo fattore.",
    RATE_LIMITED: "Troppi tentativi con il codice. Attendi 15 minuti oppure, se ne hai una, usa una passkey.",
    INVALID_OR_EXPIRED_TOKEN: "La richiesta di verifica è scaduta. Riprova con la passkey.",
    INVALID_STATE_TRANSITION: "La verifica con passkey non è disponibile su questo indirizzo.",
  },
  mfa: {
    PORTAL_ACCESS_UNAVAILABLE: PORTAL,
    MFA_CODE_INVALID: "Codice non valido. Controlla il codice e riprova.",
    RATE_LIMITED: "Troppi tentativi con il secondo fattore. Per sicurezza accedi di nuovo tra 15 minuti.",
    INVALID_OR_EXPIRED_TOKEN: "La richiesta è scaduta. Riprova.",
    INVALID_STATE_TRANSITION: "Questa operazione non è disponibile in questo momento. Ricarica la pagina.",
    SESSION_REVOKED: "La sessione è stata chiusa. Accedi di nuovo.",
    SESSION_EXPIRED: "Il tempo per completare la verifica è scaduto. Accedi di nuovo.",
    UNAUTHENTICATED: "La sessione non è più valida. Accedi di nuovo.",
    REAUTHENTICATION_REQUIRED: "Per modificare i fattori di accesso devi aver effettuato l’accesso negli ultimi 10 minuti.",
    MFA_LAST_FACTOR: "Il tuo ruolo richiede almeno un secondo fattore: aggiungine un altro prima di rimuovere questo.",
  },
  adminReset: {
    REAUTHENTICATION_REQUIRED: "Per reimpostare il secondo fattore di un altro account devi aver effettuato l’accesso negli ultimi 10 minuti.",
  },
  activate: {
    INVALID_OR_EXPIRED_TOKEN: "Il codice di attivazione non è valido o è scaduto. Chiedi un nuovo invito al tuo centro Salus.",
    VALIDATION_ERROR: "La password non rispetta i requisiti: usa almeno 15 caratteri.",
    // ADR-046: the same 409 answers a relink redeemed with the previous password and a link no longer relinkable.
    INVALID_STATE_TRANSITION: "Non è stato possibile completare l’attivazione. Se stai ritrovando un account già usato, scegli una password diversa da quella precedente; altrimenti chiedi un nuovo invito al tuo centro Salus.",
  },
  reset: {
    INVALID_OR_EXPIRED_TOKEN: "Il codice non è valido o è scaduto. Richiedi un nuovo recupero password.",
    VALIDATION_ERROR: "La password non rispetta i requisiti: usa almeno 15 caratteri.",
    INVALID_STATE_TRANSITION: "Scegli una password diversa da quella attuale.",
  },
  recover: {
    RATE_LIMITED: "Troppi tentativi. Attendi prima di riprovare.",
  },
});

export function authErrorMessage(error, operation) {
  if (!error || error.name === "AbortError") return NETWORK;
  if (error.status === undefined || error.status === 0 || error instanceof TypeError) return NETWORK;
  const messages = BY_OPERATION[operation] || {};
  const code = error.status === 429 ? "RATE_LIMITED" : error.code;
  if (messages[code]) return messages[code];
  if (error.status >= 500) return SERVER;
  if (operation === "recover") return "Non è stato possibile inviare le istruzioni. Riprova più tardi.";
  if (operation === "login") return messages.UNAUTHENTICATED;
  return "Non è stato possibile completare l’operazione. Riprova.";
}

// WebAuthn ceremonies fail on the device, before any request: say what happened in user terms.
export function passkeyErrorMessage(error) {
  if (error?.name === "NotAllowedError") return "Operazione annullata o tempo scaduto sul dispositivo. Puoi riprovare.";
  if (error?.name === "InvalidStateError") return "Questa passkey è già registrata per il tuo account.";
  if (error?.name === "OperationError") return "Una richiesta di passkey è già in corso: completala o annullala sul dispositivo, poi riprova.";
  if (error?.name === "SecurityError") return "Le passkey richiedono una connessione sicura con il dominio di Salus.";
  if (error?.name === "NotSupportedError") return "Questo dispositivo non supporta le passkey richieste.";
  return null;
}

// One-shot notice carried to the login page (session expired / revoked, sign in again for a factor change).
const NOTICE_KEY = "salus.notice";
const NOTICES = Object.freeze({
  expired: ["La sessione è scaduta o è stata chiusa. Accedi di nuovo per continuare.", "warning"],
  // C06.1 closure (BQ-06): chosen only when a Nurse editor held values not yet recorded; no value is kept anywhere.
  expiredUnsent: ["La sessione è scaduta o è stata chiusa mentre nel modulo dei parametri c’erano valori: alcuni valori potrebbero non essere stati registrati. Per sicurezza i valori non registrati non sono stati conservati: dopo l’accesso apri di nuovo l’attività, controlla le rilevazioni già registrate, poi verificali di nuovo e inseriscili.", "warning"],
  reauth: ["Per modificare i fattori di accesso accedi di nuovo: tornerai alla pagina Sicurezza dell’account.", "info"],
  reauthAdmin: ["Per reimpostare il secondo fattore di un account accedi di nuovo: tornerai alla scheda dell’utente.", "info"],
});
export const sessionNotice = Object.freeze({
  remember(kind) { try { if (NOTICES[kind]) globalThis.sessionStorage?.setItem(NOTICE_KEY, kind); } catch { /* storage unavailable */ } },
  take() {
    try { const kind = globalThis.sessionStorage?.getItem(NOTICE_KEY); globalThis.sessionStorage?.removeItem(NOTICE_KEY); return NOTICES[kind] || null; }
    catch { return null; }
  },
});
