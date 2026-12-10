// C04.1 F09: pure logic of the own password change and own sessions (shared «Sicurezza account» page, every role).
import { formatDate } from "./components.mjs";

const WHEN = { dateStyle: "medium", timeStyle: "short" };
const NETWORK = "Servizio non raggiungibile. Controlla la connessione e riprova tra poco.";
const PASSWORD_ERRORS = Object.freeze({
  CURRENT_PASSWORD_INVALID: "La password attuale non è corretta.",
  RATE_LIMITED: "Troppi tentativi con la password attuale errata. Per sicurezza la sessione è stata chiusa: accedi di nuovo tra 15 minuti.",
  VALIDATION_ERROR: "La nuova password non rispetta i requisiti: usa almeno 15 caratteri ed evita le password più comuni.",
  INVALID_STATE_TRANSITION: "Scegli una nuova password diversa da quella attuale.",
  REAUTHENTICATION_REQUIRED: "Per cambiare la password devi aver effettuato l’accesso negli ultimi 10 minuti.",
  INVALID_CSRF: "La pagina non è più aggiornata. Ricaricala e riprova.",
});

/** Cross-field checks the browser cannot express (the length rule is the input's own minlength). */
export function passwordChangeProblem({ current, next, confirm }) {
  if (next !== confirm) return "Le due password nuove non coincidono.";
  if (current && next === current) return "La nuova password deve essere diversa da quella attuale.";
  return null;
}

export function passwordErrorMessage(error) {
  if (!error || error.name === "AbortError" || !error.status) return NETWORK;
  const code = error.status === 429 ? "RATE_LIMITED" : error.code;
  if (PASSWORD_ERRORS[code]) return PASSWORD_ERRORS[code];
  if (error.status >= 500) return "Il servizio non è disponibile in questo momento. Riprova tra poco.";
  return "Non è stato possibile cambiare la password. Riprova.";
}

export function sessionsErrorMessage(error) {
  if (!error || error.name === "AbortError" || !error.status) return NETWORK;
  if (error.code === "RESOURCE_NOT_FOUND") return "La sessione era già stata chiusa. L’elenco è stato aggiornato.";
  if (error.code === "INVALID_CSRF") return PASSWORD_ERRORS.INVALID_CSRF;
  return "Non è stato possibile chiudere la sessione. Riprova.";
}

/** Only what Salus records: start, last activity, pending second factor. No device, browser, place or address. */
export function sessionRowView(item) {
  const lines = [`Avviata il ${formatDate(item.created_at, WHEN)}`, `Ultima attività ${formatDate(item.last_seen_at, WHEN)}`];
  if (item.mfa_pending) lines.push("In attesa del secondo fattore");
  return {
    id: item.public_id,
    title: item.current ? "Sessione corrente" : "Altra sessione",
    lines,
    canRevoke: !item.current,
    revokeLabel: `Chiudi la sessione avviata il ${formatDate(item.created_at, WHEN)}`,
  };
}
