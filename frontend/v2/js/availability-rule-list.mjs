import { alertBox, dataTable, emptyState, formatDate, h, labelWithCode, loadingState, mountDialog, pagination, serviceError,
  setBusy, statusBadge } from "./components.mjs";
import { blocksRetry, busyText, commandOutcome, confirmedText, rateLimitedText, sessionText } from "./manager-logic.mjs";

const TYPES = [
  ["template", "Template ricorrenti"], ["exception", "Eccezioni"],
  ["closure", "Chiusure di sede"], ["block", "Blocchi di stanza"],
];
const WEEKDAYS = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"];
const civilDate = (value) => formatDate(`${value}T00:00:00Z`, { dateStyle: "medium", timeZone: "UTC" });
const civilTime = (value) => value.length === 8 && value.endsWith(":00") ? value.slice(0, 5) : value;
const hourRange = (row) => `${civilTime(row.local_start)}–${civilTime(row.local_end)}`;
const zoned = (value, timeZone) => formatDate(value, { year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", timeZoneName: "longOffset", timeZone });

function period(row, timezone) {
  switch (row.kind) {
    case "template":
      return [`${WEEKDAYS[row.weekday]} · ${hourRange(row)}`,
        `Dal ${civilDate(row.valid_from)} al ${civilDate(row.valid_until)}`];
    case "exception": return [civilDate(row.local_date), hourRange(row)];
    case "closure": return [civilDate(row.closed_date)];
    case "block": return [`Da ${zoned(row.starts_at, timezone)}`, `A ${zoned(row.ends_at, timezone)}`];
  }
}

function classification(row) {
  if (row.kind === "exception") return row.effect === "ADD" ? "Aggiunta disponibilità" : "Rimozione disponibilità";
  return { template: "Template ricorrente", closure: "Chiusura di sede", block: "Blocco di stanza" }[row.kind];
}

const option = (value, text) => h("option", { value, text });
function filter(label, input) {
  return h("div", { className: "gov-field" }, h("label", { for: input.id, text: label }), input);
}

// C07 DEC-C07-05: closed administrative reasons for a deactivation (no free text reaches the audit trail).
export const DEACTIVATION_REASONS = [
  ["SCHEDULE_CHANGED", "Cambio di orario"], ["RESOURCE_UNAVAILABLE", "Risorsa non disponibile"],
  ["CREATED_IN_ERROR", "Regola registrata per errore"], ["ADMINISTRATIVE_CORRECTION", "Correzione amministrativa"],
];
const TARGET_STATUS = { template: "disattivata", exception: "disattivata", closure: "revocata", block: "annullata" };

export function deactivationError(error) {
  // C07 final N5: 401 and 429 are refused before any change, so they are never reported as an uncertain outcome.
  if (commandOutcome(error) === "session") return sessionText();
  if (commandOutcome(error) === "rate_limited") return rateLimitedText();
  if (commandOutcome(error) === "busy") return busyText();
  if (commandOutcome(error) === "confirmed") return confirmedText("la disattivazione della regola risulta inviata");
  if (error?.status === 409 && error.code === "AVAILABILITY_RULE_CONFLICTS_CHANGED") return "Gli appuntamenti interessati sono cambiati dopo l’anteprima: nulla è stato modificato. Chiudi e riapri l’anteprima prima di decidere.";
  if (error?.status === 412) return "La regola è stata modificata nel frattempo: nulla è stato modificato. Chiudi e riapri l’anteprima.";
  if (error?.status === 409) return "La regola non è più attiva: nulla è stato modificato.";
  if (error?.status === 403) return "Operazione non consentita nel tuo perimetro.";
  if (error?.status === 404) return "Regola non disponibile.";
  if (error?.status === 422) return "Seleziona un motivo dell’elenco.";
  return "Esito non confermato: la regola potrebbe essere stata disattivata. Chiudi e verifica l’elenco prima di riprovare.";
}

/** Preview first (server count), then an explicit confirmation sent with the previewed count and version. */
async function deactivateRule({ api, row, trigger, onDone, onStatus }) {
  setBusy(trigger, true);
  let impact;
  try { impact = await api.availabilityRuleImpact(row.kind, row.public_id); }
  catch { onStatus("Impossibile calcolare l’impatto: nulla è stato inviato. Riprova."); return; }
  finally { if (trigger.isConnected) setBusy(trigger, false); }
  const data = impact.payload.data;
  const etag = impact.headers.get("ETag");
  const conflicts = Number.isInteger(data?.conflicts) && data.conflicts >= 0 ? data.conflicts : null;
  if (conflicts === null || !etag) { onStatus("Impatto non disponibile: nulla è stato inviato. Riprova."); return; }
  const reason = h("select", { name: "reason_code", id: "availability-deactivate-reason", required: true },
    h("option", { value: "", text: "Seleziona un motivo" }), ...DEACTIVATION_REASONS.map(([value, text]) => h("option", { value, text })));
  const feedback = h("div");
  const cancel = h("button", { type: "button", className: "button button--secondary", text: "Indietro" });
  const confirm = h("button", { type: "button", className: "button button--danger", text: "Disattiva regola" });
  const impactText = conflicts === 0 ? "Nessun appuntamento futuro resterebbe senza una regola che lo copre."
    : `${conflicts === 1 ? "1 appuntamento futuro resterebbe" : `${conflicts} appuntamenti futuri resterebbero`} senza una regola che lo copre. Gli appuntamenti non vengono annullati né spostati: vanno gestiti dall’accettazione.`;
  const dialog = h("dialog", { className: "state-dialog state-dialog--danger gov-availability-deactivate", "aria-labelledby": "availability-deactivate-title" },
    h("div", { className: "dialog__body" },
      h("h2", { id: "availability-deactivate-title", text: `Disattivare: ${classification(row)}?` }),
      h("p", { className: "gov-availability-impact", text: impactText }),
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
      const result = await api.deactivateAvailabilityRule(row.kind, row.public_id, etag, { reason_code: reason.value, expected_conflicts: conflicts });
      const done = result?.payload?.data;
      dialog.close();
      onStatus(done?.status && done.status !== "ACTIVE" ? `Regola ${TARGET_STATUS[row.kind]}.` : "Richiesta completata: verifica lo stato nell’elenco aggiornato.");
      onDone();
    } catch (error) {
      const alert = alertBox(deactivationError(error), "danger");
      alert.tabIndex = -1;
      feedback.replaceChildren(alert);
      blocked = blocksRetry(commandOutcome(error)) || error?.status === 404;   // conflict, stale, uncertain, session or gone: re-preview, never retry blindly (N5)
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

export function createAvailabilityRuleList({ api, signal, canManage = false }) {
  const kind = h("select", { name: "kind", id: "availability-rule-kind" },
    TYPES.map(([value, label]) => option(value, label)));
  const site = h("select", { name: "location_public_id", id: "availability-rule-site" },
    option("", "Tutte le sedi autorizzate"));
  const heading = h("h3", { text: "Risultati", tabindex: "-1", className: "gov-rule-results-heading" });
  const announcement = h("p", { role: "status", "aria-atomic": "true", className: "muted" });
  // DEC-C07-05: the outcome of a deactivation has its own live region, so the list re-read cannot overwrite it.
  const outcome = h("p", { role: "status", "aria-atomic": "true", className: "gov-rule-outcome", tabindex: "-1" });
  const results = h("div");
  const root = h("section", { className: "card gov-card gov-rule-inventory", "aria-labelledby": "availability-rules-heading" },
    h("h2", { id: "availability-rules-heading", tabindex: "-1", text: "Regole configurate" }),
    h("p", { className: "gov-manager-scope", text: "Questi filtri riguardano l’elenco. La sede di salvataggio si sceglie nell’editor." }),
    h("div", { className: "gov-availability-fields" }, filter("Tipologia di regola", kind), filter("Sede delle regole", site)),
    outcome, heading, announcement, results);
  let generation = 0;

  async function load(page = 1, moveFocus = false) {
    const call = ++generation;
    announcement.textContent = "";
    results.setAttribute("aria-busy", "true");
    results.replaceChildren(loadingState("Caricamento delle regole…"));
    try {
      const { payload } = await api.listAvailabilityRules({
        kind: kind.value, location_public_id: site.value || undefined, page,
      });
      if (call !== generation || signal?.aborted) return;
      const table = payload.items.length ? dataTable([
        { label: "Regola", render: (row) => h("span", { dataset: { ruleId: row.public_id }, text: classification(row) }) },
        { label: "Sede", render: (row) => row.location.name },
        { label: "Risorsa", render: (row) => h("div", {},
          h("span", { text: row.practitioner?.name ?? row.room?.name ?? "Intera sede" }),
          row.practitioner ? h("small", { text: row.service_name || "Tutte le prestazioni compatibili", className: "muted" }) : null) },
        { label: "Periodo (fuso operativo)", render: (row) => h("div", {},
          period(row, payload.timezone).map((line) => h("span", { text: line }))) },
        { label: "Stato", render: (row) => statusBadge(row.status) },
        ...(canManage ? [{ label: "Azioni", render: (row) => row.status === "ACTIVE" ? h("button", { type: "button", className: "button button--quiet",
          text: "Disattiva", "aria-label": `Disattiva ${classification(row)}`, onClick: (event) => deactivateRule({ api, row, trigger: event.currentTarget,
            onDone: () => load(page), onStatus: (text) => { outcome.textContent = text; outcome.focus(); } }) }) : "—" }] : []),
      ], payload.items) : emptyState("Nessuna regola configurata", "Le regole salvate per i filtri selezionati compariranno qui.");
      const pager = payload.total > payload.page_size ? pagination({
        page: payload.page, hasNext: Boolean(payload.links.next),
        onPrevious: () => load(payload.page - 1, true), onNext: () => load(payload.page + 1, true),
      }) : null;
      results.replaceChildren(table, ...(pager ? [pager] : []));
      announcement.textContent = payload.total === 1 ? "1 regola" : `${payload.total} regole`;
    } catch (error) {
      if (call !== generation || signal?.aborted) return;
      results.replaceChildren(serviceError(error, () => load(page, true), {
        title: "Impossibile caricare le regole", message: "Riprova a caricare l’elenco delle regole configurate.",
      }));
    } finally {
      if (call === generation && !signal?.aborted) {
        results.setAttribute("aria-busy", "false");
        if (moveFocus) heading.focus();
      }
    }
  }

  kind.addEventListener("change", () => load());
  site.addEventListener("change", () => load());
  queueMicrotask(() => load());
  return {
    root,
    setLocations(locations) {
      const selected = site.value;
      site.replaceChildren(option("", "Tutte le sedi autorizzate"),
        ...locations.map((row) => option(row.public_id, labelWithCode(row.name, row.code))));
      if (locations.some((row) => row.public_id === selected)) site.value = selected;
    },
    showCreated(type, locationId) {
      kind.value = type;
      site.value = [...site.options].some(option => option.value === locationId) ? locationId : "";
      return load();
    },
  };
}
