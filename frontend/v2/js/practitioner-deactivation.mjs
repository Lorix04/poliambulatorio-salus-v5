// C07 DEC-C07-06 (FE-81): deactivation of a practitioner by an organization-wide Health Manager, after a counts-only
// impact preview. Nothing else changes: appointments, encounters, care relationships and Nurse assignments stay as they
// are and must be handled through their own workflows (no automatic cancellation, reassignment or revocation).
import { alertBox, h, mountDialog, setBusy } from "./components.mjs";
import { blocksRetry, commandOutcome, confirmedText, rateLimitedText, sessionText } from "./manager-logic.mjs";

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

/** EXT-C07-04: every count must be a non-negative integer; otherwise the impact is unknown (never shown as 0). */
export function impactCounts(data) {
  const counts = data?.counts;
  if (!counts || typeof counts !== "object") return null;
  const valid = COUNT_LABELS.every(([key]) => Number.isInteger(counts[key]) && counts[key] >= 0);
  return valid ? counts : null;
}

export function lifecycleError(error) {
  // C07 final N5: 401 and 429 are refused before any change, so they are never reported as an uncertain outcome.
  if (commandOutcome(error) === "session") return sessionText();
  if (commandOutcome(error) === "rate_limited") return rateLimitedText();
  if (commandOutcome(error) === "confirmed") return confirmedText("la disattivazione del professionista risulta inviata");
  if (error?.status === 412) return "Il professionista è stato modificato nel frattempo: nulla è stato modificato. Chiudi e riapri l’anteprima.";
  if (error?.status === 409) return "Il professionista non è più attivo: nulla è stato modificato.";
  if (error?.status === 403) return "Operazione non autorizzata.";
  if (error?.status === 404) return "Professionista non disponibile: nulla è stato modificato.";
  if (error?.status === 422) return "Motivo non valido: scegli una voce dell’elenco.";
  return "Esito non confermato: il professionista potrebbe essere stato disattivato. Chiudi e verifica l’elenco aggiornato prima di riprovare.";
}

export async function deactivatePractitioner({ api, row, trigger, onDone, onStatus }) {
  setBusy(trigger, true);
  let impact;
  try { impact = await api.lifecycleImpact("practitioners", row.public_id); }
  catch { onStatus("Impossibile calcolare l’impatto: nulla è stato inviato. Riprova."); return; }
  finally { if (trigger.isConnected) setBusy(trigger, false); }
  const counts = impactCounts(impact?.payload?.data);
  const etag = impact?.headers?.get("ETag");
  if (!counts || !etag) { onStatus("Impatto non disponibile: nulla è stato inviato. Riprova."); return; }
  const reason = h("select", { name: "reason_code", id: "practitioner-deactivate-reason", required: true },
    h("option", { value: "", text: "Seleziona un motivo" }),
    ...PRACTITIONER_DEACTIVATION_REASONS.map(([value, text]) => h("option", { value, text })));
  const feedback = h("div");
  const cancel = h("button", { type: "button", className: "button button--secondary", text: "Indietro" });
  const confirm = h("button", { type: "button", className: "button button--danger", text: "Disattiva professionista" });
  const dialog = h("dialog", { className: "state-dialog state-dialog--danger gov-practitioner-deactivate", "aria-labelledby": "practitioner-deactivate-title" },
    h("div", { className: "dialog__body" },
      h("h2", { id: "practitioner-deactivate-title", text: `Disattivare ${row.display_name}?` }),
      h("p", { text: "Il professionista non sarà più prenotabile. Situazione attuale:" }),
      h("ul", { className: "gov-practitioner-impact" }, ...COUNT_LABELS.map(([key, label]) => h("li", { text: `${label}: ${counts[key]}` }))),
      h("p", { className: "gov-availability-impact", text: "Nessun appuntamento, visita, relazione o assegnazione viene annullato, spostato o riassegnato: vanno gestiti con le rispettive funzioni." }),
      h("div", { className: "gov-field" }, h("label", { for: reason.id, text: "Motivo" }), reason), feedback),
    h("div", { className: "dialog__actions" }, cancel, confirm));
  cancel.addEventListener("click", () => dialog.close());
  let blocked = false;
  confirm.addEventListener("click", async () => {
    if (blocked || confirm.disabled) return;
    if (!reason.value) { feedback.replaceChildren(alertBox("Seleziona un motivo dell’elenco.", "danger")); reason.focus(); return; }
    setBusy(confirm, true, "Disattivazione…");
    cancel.disabled = true;
    feedback.replaceChildren();
    try {
      const result = await api.changeLifecycle("practitioners", row.public_id, "inactivate", etag, { reason_code: reason.value });
      const done = result?.payload?.data;
      dialog.close();
      onStatus(done?.status === "INACTIVE" ? "Professionista disattivato." : "Richiesta completata: verifica lo stato nell’elenco aggiornato.");
      onDone();
    } catch (error) {
      const alert = alertBox(lifecycleError(error), "danger");
      alert.tabIndex = -1;
      feedback.replaceChildren(alert);
      blocked = blocksRetry(commandOutcome(error)) || error?.status === 404;   // stale, conflict, uncertain, session or gone: re-preview, never retry blindly (N5)
      alert.focus();
    } finally {
      setBusy(confirm, false);
      confirm.disabled = blocked;
      cancel.disabled = false;
    }
  });
  dialog.addEventListener("close", () => { if (blocked) onDone(); }, { once: true });
  mountDialog(dialog, trigger);
  cancel.focus();
}
