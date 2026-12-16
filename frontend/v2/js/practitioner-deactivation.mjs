// C07 DEC-C07-06 (FE-81): deactivation of a practitioner by an organization-wide Health Manager, after a counts-only
// impact preview. R01-C: the confirmation carries the five counts of the preview; when the server finds any difference
// (409 LIFECYCLE_IMPACT_CHANGED) nothing was changed, the impact is read again, the differences are shown and a new
// confirmation is required: nothing is ever sent again by itself. Nothing else changes: appointments, encounters, care relationships and Nurse assignments stay as they
// are (no automatic cancellation, reassignment or revocation), and the dialog says what that means for the visits still open:
// only their responsible Doctor can close them, and while the practitioner is inactive nobody can (RV-R01-05 F1).
import { alertBox, h, mountDialog, setBusy } from "./components.mjs";
import { blocksRetry, busyText, commandOutcome, confirmedText, rateLimitedText, sessionText } from "./manager-logic.mjs";

// Closed administrative reasons (no free text reaches the audit trail), enforced server-side (C07 final closure I7, approved 2026-12-14).
export const PRACTITIONER_DEACTIVATION_REASONS = [
  ["LEFT_ORGANIZATION", "Cessazione del rapporto con la struttura"],
  ["TEMPORARY_SUSPENSION", "Sospensione temporanea dell’attività"],
  ["CREATED_IN_ERROR", "Anagrafica registrata per errore"],
  ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"],
];

const COUNT_LABELS = [
  ["future_appointments", "Appuntamenti futuri"],
  ["open_encounters", "Visite aperte di cui è responsabile"],
  ["active_care_relationships", "Relazioni di cura attive"],
  ["nurse_assignments", "Assegnazioni infermieristiche nelle sue visite aperte"],
];

// The five counts the server compares; the last one is not a line of the preview, but a change in it is still shown.
const COMPARED = [...COUNT_LABELS, ["own_participations", "Assegnazioni infermieristiche proprie"]];
const COUNT_KEYS = COMPARED.map(([key]) => key);
const CHANGED_TEXT = "L’impatto è cambiato: il professionista non è stato disattivato.";

/** EXT-C07-04: every count must be a non-negative integer; otherwise the impact is unknown (never shown as 0). */
export function impactCounts(data) {
  const counts = data?.counts;
  if (!counts || typeof counts !== "object") return null;
  const valid = COUNT_KEYS.every((key) => Number.isInteger(counts[key]) && counts[key] >= 0);
  return valid ? Object.fromEntries(COUNT_KEYS.map((key) => [key, counts[key]])) : null;
}

export function lifecycleError(error) {
  // C07 final N5: 401 and 429 are refused before any change, so they are never reported as an uncertain outcome.
  if (commandOutcome(error) === "session") return sessionText();
  if (commandOutcome(error) === "busy") return busyText();
  if (commandOutcome(error) === "rate_limited") return rateLimitedText();
  if (commandOutcome(error) === "confirmed") return confirmedText("la disattivazione del professionista risulta inviata");
  if (error?.status === 412) return "Il professionista è stato modificato nel frattempo: nulla è stato modificato. Chiudi e riapri l’anteprima.";
  if (error?.status === 409) return "Il professionista non è più attivo: nulla è stato modificato.";
  if (error?.status === 403) return "Operazione non autorizzata.";
  if (error?.status === 404) return "Professionista non disponibile: nulla è stato modificato.";
  if (error?.status === 422) return "Motivo non valido o dati dell’impatto non accettati: nulla è stato modificato. Scegli una voce dell’elenco oppure chiudi e riapri l’anteprima.";
  return "Esito non confermato: il professionista potrebbe essere stato disattivato. Chiudi e verifica l’elenco aggiornato prima di riprovare.";
}

export async function deactivatePractitioner({ api, row, trigger, onDone, onStatus }) {
  setBusy(trigger, true);
  let impact;
  try { impact = await api.lifecycleImpact("practitioners", row.public_id); }
  catch { onStatus("Impossibile calcolare l’impatto: nulla è stato inviato. Riprova."); return; }
  finally { if (trigger.isConnected) setBusy(trigger, false); }
  let counts = impactCounts(impact?.payload?.data);
  let etag = impact?.headers?.get("ETag");
  if (!counts || !etag) { onStatus("Impatto non disponibile: nulla è stato inviato. Riprova."); return; }
  const reason = h("select", { name: "reason_code", id: "practitioner-deactivate-reason", required: true },
    h("option", { value: "", text: "Seleziona un motivo" }),
    ...PRACTITIONER_DEACTIVATION_REASONS.map(([value, text]) => h("option", { value, text })));
  const feedback = h("div");
  const impactItems = () => COUNT_LABELS.map(([key, label]) => h("li", { text: `${label}: ${counts[key]}` }));
  const openVisits = h("p", { className: "gov-practitioner-open-visits", text: "Visite aperte: il medico e gli infermieri assegnati perdono subito l’accesso e il testo non ancora salvato va perso. Finché il professionista è inattivo nessun altro può chiudere o riassegnare quelle visite, le attività infermieristiche collegate e le bozze di referto. Se possibile, falle concludere prima." });
  const showOpenVisits = () => { openVisits.hidden = counts.open_encounters === 0; };
  showOpenVisits();
  const impactList = h("ul", { className: "gov-practitioner-impact" }, ...impactItems());
  const cancel = h("button", { type: "button", className: "button button--secondary", text: "Indietro" });
  const confirm = h("button", { type: "button", className: "button button--danger", text: "Disattiva professionista" });
  const dialog = h("dialog", { className: "state-dialog state-dialog--danger gov-practitioner-deactivate", "aria-labelledby": "practitioner-deactivate-title" },
    h("div", { className: "dialog__body" },
      h("h2", { id: "practitioner-deactivate-title", text: `Disattivare ${row.display_name}?` }),
      h("p", { text: "Il professionista non sarà più prenotabile. Situazione attuale:" }),
      impactList,
      h("p", { className: "gov-availability-impact", text: "Nessun appuntamento, visita, relazione o assegnazione viene annullato, spostato o riassegnato." }),
      openVisits,
      h("div", { className: "gov-field" }, h("label", { for: reason.id, text: "Motivo" }), reason), feedback),
    h("div", { className: "dialog__actions" }, cancel, confirm));
  cancel.addEventListener("click", () => dialog.close());
  let blocked = false;
  let sending = false;
  // RV-R01-05 F5: Escape does not close the dialog while the request is in flight; if the browser closes it anyway, the
  // outcome is said on the page and the list is read again.
  dialog.addEventListener("cancel", (event) => { if (sending) event.preventDefault(); });
  // The closing dialog gives the focus back to its trigger, which the new list removes: the outcome takes the focus after that.
  const leave = (text) => {
    const tell = () => { onStatus(text); onDone(); };
    if (!dialog.open) { tell(); return; }
    dialog.addEventListener("close", tell, { once: true });
    dialog.close();
  };
  const showAlert = (...content) => {
    const alert = alertBox("", "danger");
    alert.lastElementChild.replaceChildren(...content);   // the icon of the alert stays
    alert.tabIndex = -1;
    feedback.replaceChildren(alert);
    alert.focus();
  };
  // R01-C: the previous confirmation is void. The old counts can no longer be sent; the new ones need a new click.
  const readImpactAgain = async () => {
    blocked = true;
    confirm.textContent = "Conferma con i nuovi dati";
    if (!dialog.open) { onStatus(CHANGED_TEXT); onDone(); return; }
    showAlert(h("p", { text: `${CHANGED_TEXT} Lettura dei nuovi dati…` }));
    let fresh;
    try { fresh = await api.lifecycleImpact("practitioners", row.public_id); } catch { fresh = null; }
    if (!dialog.open) { onStatus(CHANGED_TEXT); return; }   // closed meanwhile: the list was read again on close
    const status = fresh?.payload?.data?.status;
    const newCounts = impactCounts(fresh?.payload?.data);
    const newEtag = fresh?.headers?.get("ETag");
    if (!newCounts || !newEtag) {
      const again = h("button", { type: "button", className: "button button--secondary", text: "Rileggi l’impatto" });
      again.addEventListener("click", readImpactAgain);
      showAlert(h("p", { text: "L’impatto è cambiato: il professionista non è stato disattivato, ma non è stato possibile leggere i nuovi dati. I dati mostrati non sono più confermabili." }), again);
      return;
    }
    if (status !== "ACTIVE") {
      showAlert(h("p", { text: "Il professionista non è più attivo: questa richiesta non ha modificato nulla. Torna indietro e verifica l’elenco aggiornato." }));
      return;
    }
    const differences = COMPARED.filter(([key]) => counts[key] !== newCounts[key])
      .map(([key, label]) => h("li", { text: `${label}: da ${counts[key]} a ${newCounts[key]}` }));
    [counts, etag] = [newCounts, newEtag];
    impactList.replaceChildren(...impactItems()); showOpenVisits();
    blocked = false;
    confirm.disabled = false;
    showAlert(h("p", { text: "L’impatto è cambiato dopo la tua conferma: il professionista non è stato disattivato." }),
      differences.length ? h("ul", {}, ...differences) : h("p", { text: "I dati aggiornati coincidono con quelli già mostrati." }),
      h("p", { text: "Controlla i dati e conferma di nuovo, se vuoi procedere." }));
  };
  confirm.addEventListener("click", async () => {
    if (blocked || confirm.disabled) return;
    if (!reason.value) { feedback.replaceChildren(alertBox("Seleziona un motivo dell’elenco.", "danger")); reason.focus(); return; }
    setBusy(confirm, true, "Disattivazione…");
    cancel.disabled = true;
    let changed = false;
    sending = true;
    feedback.replaceChildren();
    try {
      const result = await api.changeLifecycle("practitioners", row.public_id, "inactivate", etag, { reason_code: reason.value, expected_counts: counts });
      const done = result?.payload?.data;
      leave(done?.status === "INACTIVE" ? "Professionista disattivato." : "Richiesta completata: verifica lo stato nell’elenco aggiornato.");
    } catch (error) {
      changed = error?.status === 409 && error?.code === "LIFECYCLE_IMPACT_CHANGED";
      if (!changed && dialog.open) showAlert(h("p", { text: lifecycleError(error) }));
      else if (!changed) { onStatus(lifecycleError(error)); onDone(); }
      blocked = changed || blocksRetry(commandOutcome(error)) || error?.status === 404;   // stale, conflict, uncertain, session or gone: re-preview, never retry blindly (N5)
    } finally {
      sending = false;
      setBusy(confirm, false);
      confirm.disabled = blocked;
      cancel.disabled = false;
    }
    if (changed) await readImpactAgain();
  });
  dialog.addEventListener("close", () => { if (blocked) onDone(); }, { once: true });
  mountDialog(dialog, trigger);
  cancel.focus();
}
