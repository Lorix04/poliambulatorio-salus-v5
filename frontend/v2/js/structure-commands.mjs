// C08-E (FE-81, ARC-11): the administrative commands of the Health Manager on existing server contracts (no new grant).
// - Lifecycle: one explicit step at a time (deactivate, reactivate, archive, restore); a restored item comes back INACTIVE
//   and is reactivated separately. Nothing else is changed by a step, and the dialog says so. The deactivation of a
//   professional or of a staff member has its own dialog, with the impact confirmed (practitioner-deactivation.mjs).
// - Creation of locations, rooms and services. A new service is a draft until it is activated.
// The server decides who may do what; the pages only avoid offering what it would refuse.
import { alertBox, h, mountDialog, setBusy, validationSummary } from "./components.mjs";
import { blocksRetry, busyText, commandOutcome, rateLimitedText, sessionText } from "./manager-logic.mjs";

// Closed lists enforced by the server for professionals and staff (C08 Q02).
const PROFESSIONAL_REASONS = {
  activate: [["RETURN_TO_SERVICE", "Rientro in servizio"], ["SUSPENSION_ENDED", "Fine della sospensione"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
  archive: [["LEFT_ORGANIZATION", "Cessazione del rapporto con la struttura"], ["CREATED_IN_ERROR", "Anagrafica registrata per errore"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
  restore: [["ARCHIVED_IN_ERROR", "Archiviazione avvenuta per errore"], ["RETURN_TO_ORGANIZATION", "Rientro nella struttura"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
};
// Administrative codes offered for places and services (the server accepts any code of capital letters, digits and underscores).
const STRUCTURE_REASONS = {
  inactivate: [["TEMPORARY_UNAVAILABILITY", "Indisponibilità temporanea"], ["DISCONTINUED", "Non più utilizzata"], ["CREATED_IN_ERROR", "Registrata per errore"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
  activate: [["BACK_IN_USE", "Di nuovo in uso"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
  archive: [["DISCONTINUED", "Non più utilizzata"], ["CREATED_IN_ERROR", "Registrata per errore"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
  restore: [["ARCHIVED_IN_ERROR", "Archiviazione avvenuta per errore"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"]],
};
const VERBS = { inactivate: ["Disattiva", "Disattivare", "disattivat"], activate: ["Riattiva", "Riattivare", "riattivat"], publish: ["Attiva", "Attivare", "attivat"], archive: ["Archivia", "Archiviare", "archiviat"], restore: ["Ripristina", "Ripristinare", "ripristinat"] };
const KINDS = {
  practitioners: { etag: "practitioner", what: "Professionista", ending: "o", person: true },
  staff: { etag: "staff", what: "Anagrafica del personale", ending: "a", person: true },
  locations: { etag: "location", what: "Sede", ending: "a" },
  rooms: { etag: "room", what: "Stanza", ending: "a" },
  services: { etag: "service", what: "Prestazione", ending: "a" },
};
const STEPS = { DRAFT: ["publish"], ACTIVE: ["inactivate"], INACTIVE: ["activate", "archive"], ARCHIVED: ["restore"] };

/** The steps offered for an item in this state: the explicit path DRAFT -> ACTIVE -> INACTIVE -> ARCHIVED and back. */
export const lifecycleSteps = (status) => (STEPS[status] || []).map((action) => ({ action, label: VERBS[action][0] }));

function effects(resource, action, row) {
  const person = KINDS[resource].person;
  if (action === "activate" && person) return ["Nessuna relazione di cura, assegnazione o prenotazione viene riattivata automaticamente.",
    resource === "practitioners" && row.staff_status && row.staff_status !== "ACTIVE" ? "La sua anagrafica del personale è inattiva: finché non viene riattivata, il professionista non è prenotabile." : null];
  if (action === "activate") return ["Torna utilizzabile per le nuove prenotazioni, se le altre condizioni sono soddisfatte."];
  if (action === "publish") return ["La bozza diventa una prestazione attiva. È prenotabile solo dopo l’abilitazione di un professionista."];
  if (action === "archive") return ["Esce dall’uso corrente. Lo storico resta consultabile e la voce può essere ripristinata in seguito."];
  if (action === "restore") return ["L’elemento torna inattivo. Per renderlo di nuovo utilizzabile serve una riattivazione separata."];
  return [resource === "services" ? "Non sarà più prenotabile. Tariffe e prenotazioni già registrate non cambiano." : "Non sarà più utilizzabile per nuove prenotazioni.",
    "Gli appuntamenti già presenti non vengono annullati né spostati: verificali in agenda."];
}

function failureText(error, unknown) {
  const outcome = commandOutcome(error);
  if (outcome === "busy") return busyText();
  if (outcome === "rate_limited") return rateLimitedText();
  if (outcome === "session") return sessionText();
  if (outcome === "confirmed") return "Richiesta accettata dal server, ma la risposta non è leggibile. Non ripetere l’operazione: chiudi e verifica l’elenco aggiornato.";
  if (outcome === "conflict") return "I dati sono cambiati nel frattempo: nulla è stato modificato. Chiudi e verifica l’elenco aggiornato.";
  if (outcome === "validation") return "Dati non accettati: nulla è stato modificato. Controlla i campi e riprova.";
  if (outcome === "refused") return error.status === 404 ? "Elemento non disponibile: nulla è stato modificato." : "Operazione non autorizzata: nulla è stato modificato.";
  return unknown;
}

/** A command form in a dialog: one request per click, no closing while it runs, no blind repetition. After a failure that
 * forbids a retry the list is read again on close. `submit` returns the text of the outcome. */
function commandDialog({ title, submitLabel, danger = false, opensOnTitle = false, fields, trigger, submit, failure, canRetry, onDone, onStatus }) {
  const feedback = h("div", { className: "gov-inline-feedback" });
  const cancel = h("button", { type: "button", className: "button button--secondary", text: "Indietro" });
  const confirm = h("button", { type: "submit", className: `button${danger ? " button--danger" : ""}`, text: submitLabel });
  const heading = h("h2", { id: "gov-command-title", tabindex: "-1", text: title });
  const form = h("form", { className: "gov-command-form", noValidate: true }, h("div", { className: "dialog__body" }, heading, ...fields, feedback),
    h("div", { className: "dialog__actions" }, cancel, confirm));
  const dialog = h("dialog", { className: `state-dialog gov-command-dialog${danger ? " state-dialog--danger" : ""}`, "aria-labelledby": "gov-command-title" }, form);
  let sending = false, blocked = false;
  const say = (text) => { const alert = alertBox(text, "danger"); alert.tabIndex = -1; feedback.replaceChildren(alert); alert.focus(); };
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { if (blocked) onDone(); }, { once: true });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (sending || blocked) return;
    for (const control of form.elements) if (control.type === "text") control.value = control.value.trim();      // spaces are not a value
    const invalid = validationSummary(form);
    if (invalid) { feedback.replaceChildren(invalid); invalid.focus(); return; }
    sending = true; cancel.disabled = true; setBusy(confirm, true); feedback.replaceChildren();
    try {
      const text = await submit(Object.fromEntries(new FormData(form)));
      const tell = () => { onStatus(text); onDone(); };
      if (dialog.open) { dialog.addEventListener("close", tell, { once: true }); dialog.close(); } else tell();
    } catch (error) {
      blocked = !canRetry(error);
      if (dialog.open) say(failure(error)); else { onStatus(failure(error)); onDone(); }
    } finally {
      sending = false; cancel.disabled = false; setBusy(confirm, false); confirm.disabled = blocked;
      if (blocked) cancel.textContent = "Chiudi";
    }
  });
  mountDialog(dialog, trigger);
  // RV6-2: a step with consequences is read from its title; a new item starts from its first field.
  (opensOnTitle ? heading : form.querySelector("input,select") || cancel).focus();
  return dialog;
}

const control = (id, label, input) => { input.id = id; return h("div", { className: "gov-field" }, h("label", { for: id, text: input.required ? `${label} *` : label }), input); };
const mayRepeat = (error) => !blocksRetry(commandOutcome(error)) && commandOutcome(error) !== "refused";

/** Open the dialog of one lifecycle step. Professionals and staff: the current version comes from the server preview. */
export async function changeLifecycleStep({ api, resource, row, name, action, trigger, onDone, onStatus }) {
  const kind = KINDS[resource], [label, verb, done] = VERBS[action];
  let etag = `"${kind.etag}:${row.public_id}:${row.version}"`;
  if (kind.person) {
    setBusy(trigger, true);
    try { etag = (await api.lifecycleImpact(resource, row.public_id)).headers?.get("ETag"); } catch { etag = null; } finally { if (trigger.isConnected) setBusy(trigger, false); }
    if (!etag) { onStatus("Impossibile leggere lo stato attuale: nulla è stato inviato. Riprova."); return; }
  }
  const reasons = action === "publish" ? null : (kind.person ? PROFESSIONAL_REASONS : STRUCTURE_REASONS)[action];
  const reason = reasons && h("select", { name: "reason_code", required: true }, h("option", { value: "", text: "Seleziona un motivo" }), ...reasons.map(([value, text]) => h("option", { value, text })));
  commandDialog({ title: `${verb} ${name}?`, submitLabel: label, danger: action === "inactivate" || action === "archive", opensOnTitle: true, trigger, onDone, onStatus, canRetry: mayRepeat,
    fields: [...effects(resource, action, row).filter(Boolean).map((text) => h("p", { text })), ...(reason ? [control("gov-command-reason", "Motivo", reason)] : [])],
    failure: (error) => failureText(error, `Esito non confermato: ${name} potrebbe essere già stat${kind.ending} ${done}${kind.ending}. Chiudi e verifica l’elenco aggiornato prima di riprovare.`),
    submit: async (values) => {
      if (action === "publish") await api.changeServiceStatus(row.public_id, etag, "ACTIVE");
      else await api.changeLifecycle(resource, row.public_id, action, etag, { reason_code: values.reason_code });
      return `${kind.what} ${done}${kind.ending}: ${name}.`;
    } });
}

const text = (name, maxlength, required = true) => h("input", { name, type: "text", required, maxlength: String(maxlength), autocomplete: "off" });
const number = (name, value, min, max, step = "1", required = true) => h("input", { name, type: "number", value, min: String(min), max: String(max), step, required });
const options = (name, rows, first, required = true) => h("select", { name, required }, h("option", { value: "", text: first }), ...rows.map(([value, label]) => h("option", { value, text: label })));

/** A duplicated code is refused before anything is written, so the form may be corrected; a lost answer may not. */
const createFailure = (article) => (error) => {
  if (commandOutcome(error) === "conflict") return "Codice già in uso: nulla è stato creato. Scegli un altro codice.";
  if (error?.status === 404) return article.missing;
  return failureText(error, `Esito non confermato: ${article.it} potrebbe essere stata creata. Chiudi e verifica l’elenco aggiornato prima di riprovare.`);
};
const createRetry = (error) => commandOutcome(error) === "conflict" || mayRepeat(error);

export function createLocation({ api, organization, trigger, onDone, onStatus }) {
  return commandDialog({ title: "Nuova sede", submitLabel: "Crea sede", trigger, onDone, onStatus, canRetry: createRetry, failure: createFailure({ it: "la sede", missing: "Organizzazione non disponibile: nulla è stato creato." }),
    fields: [control("gov-new-code", "Codice", text("code", 64)), control("gov-new-name", "Nome", text("name", 160)), control("gov-new-address", "Indirizzo", text("address", 320, false))],
    submit: async (v) => { await api.createLocation({ organization_public_id: organization, code: v.code.trim(), name: v.name.trim(), address: v.address.trim() || null }); return `Sede creata: ${v.name.trim()}. Aggiungi le stanze per renderla prenotabile.`; } });
}

export function createRoom({ api, locations, roomTypes, trigger, onDone, onStatus }) {
  return commandDialog({ title: "Nuova stanza", submitLabel: "Crea stanza", trigger, onDone, onStatus, canRetry: createRetry, failure: createFailure({ it: "la stanza", missing: "Sede non disponibile: nulla è stato creato." }),
    fields: [control("gov-new-location", "Sede", options("location", locations.map((row) => [row.public_id, row.name]), "Seleziona una sede")), control("gov-new-code", "Codice", text("code", 64)), control("gov-new-name", "Nome", text("name", 160)),
      control("gov-new-type", "Tipo", options("room_type", roomTypes, "Seleziona un tipo")), control("gov-new-capacity", "Capienza", number("capacity", "1", 1, 1000))],
    submit: async (v) => { await api.createRoom({ location_public_id: v.location, code: v.code.trim(), name: v.name.trim(), room_type: v.room_type, capacity: Number(v.capacity) }); return `Stanza creata: ${v.name.trim()}.`; } });
}

export function createService({ api, organization, specialties, roomTypes, trigger, onDone, onStatus }) {
  return commandDialog({ title: "Nuova prestazione", submitLabel: "Crea prestazione", trigger, onDone, onStatus, canRetry: createRetry, failure: createFailure({ it: "la prestazione", missing: "Specialità non disponibile: nulla è stato creato." }),
    fields: [control("gov-new-specialty", "Specialità", options("specialty", specialties.map((row) => [row.public_id, row.name]), "Seleziona una specialità")), control("gov-new-code", "Codice", text("code", 64)), control("gov-new-name", "Nome", text("name", 160)),
      control("gov-new-duration", "Durata (minuti)", number("duration", "30", 1, 1440)), control("gov-new-before", "Margine prima (minuti)", number("before", "0", 0, 1440)), control("gov-new-after", "Margine dopo (minuti)", number("after", "0", 0, 1440)),
      control("gov-new-type", "Tipo di stanza richiesto", options("room_type", roomTypes, "Nessuno", false)), control("gov-new-price", "Tariffa (EUR)", number("price", "", 0, 99999999.99, "0.01", false))],
    submit: async (v) => {
      await api.createService({ organization_public_id: organization, specialty_public_id: v.specialty, code: v.code.trim(), name: v.name.trim(), duration_minutes: Number(v.duration), buffer_before_minutes: Number(v.before), buffer_after_minutes: Number(v.after),
        required_room_type: v.room_type || null, price_amount: v.price === "" ? null : v.price });
      return `Prestazione creata in bozza: ${v.name.trim()}. Non è prenotabile finché non la attivi.`;
    } });
}
