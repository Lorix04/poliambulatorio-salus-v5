// C08-C: the two read-only views of the System Administrator built on existing server contracts.
// - Overview: how many accounts there are for each state and role, i.e. the totals of GET /admin/users. Nothing else: no
//   invented indicator, and a figure that cannot be read is "Non disponibile", never 0.
// - Security events: GET /audit-events with audit.read.security (a closed set of account and access events). The server
//   records every consultation, so a query is sent only when the page opens or on an explicit request. No export, and no
//   identifier of a target that is not an account.
import { alertBox, backLink, dataTable, emptyState, formatDate, h, loadingState, pagination, serviceError, setBusy, statusBadge } from "./components.mjs";
import { icon } from "./icons.mjs";
import { auditDayBoundary } from "./manager-logic.mjs";
import { auditEvents, nameOf, roleNames, targetName } from "./governance-pages.mjs";

export const ACCOUNT_STATES = [["ACTIVE", "Attivi"], ["INVITED", "Invitati"], ["LOCKED", "Bloccati"], ["SUSPENDED", "Sospesi"], ["DISABLED", "Disabilitati"]];
export const ACCOUNT_ROLES = [["PATIENT", "Paziente"], ["RECEPTION", "Reception"], ["DOCTOR", "Medico"], ["NURSE", "Infermiere"],
  ["HEALTH_MANAGER", "Direzione sanitaria"], ["AUDITOR", "Auditor"], ["SYSADMIN", "Amministratore"]];

const page = (name) => h("main", { className: `page-main administration-main administration-main--${name}`, id: "main-content", tabindex: "-1" });
const head = (title, intro, action) => h("header", { className: "admin-page-head" }, h("div", {}, h("h1", { text: title }), h("p", { className: "page-intro", text: intro })), action || null);

export function administrationOverview({ api }) {
  const node = page("overview");
  const refresh = h("button", { type: "button", className: "button button--secondary" }, icon("rotate-ccw"), h("span", { text: "Aggiorna" }));
  const readAt = h("p", { className: "admin-figures__read-at", role: "status" });
  const figures = [];
  const group = (id, title, filter, entries) => h("section", { className: "admin-card", "aria-labelledby": id },
    h("h2", { id, text: title }),
    h("ul", { className: "admin-figures" }, ...entries.map(([code, label]) => {
      const value = h("strong", { className: "admin-figure__value", text: "…" });
      figures.push({ query: { [filter]: code }, value });
      return h("li", { className: "admin-figure" },
        h("a", { className: "admin-figure__link", href: `/administration/users?${filter}=${code}`, "data-route": true }, h("span", { className: "admin-figure__label", text: label }), value));
    })));
  node.append(head("Panoramica", "Quanti account ci sono, per stato e per ruolo. Apri una voce per vedere l’elenco.", refresh), readAt,
    group("admin-by-status", "Account per stato", "status", ACCOUNT_STATES),
    group("admin-by-role", "Account per ruolo", "role_code", ACCOUNT_ROLES));
  async function load() {
    setBusy(refresh, true, "Aggiornamento…");
    readAt.textContent = "Lettura dei dati in corso…";
    for (const { value } of figures) value.textContent = "…";
    const read = await Promise.all(figures.map(async ({ query, value }) => {
      let total = null;
      try { total = (await api.listAdminUsers({ ...query, page: 1, page_size: 1 })).payload?.total; } catch { total = null; }
      const known = Number.isInteger(total) && total >= 0;
      value.textContent = known ? String(total) : "Non disponibile";
      return known;
    }));
    setBusy(refresh, false);
    const missing = read.filter((known) => !known).length;
    readAt.textContent = missing ? `Dati incompleti: ${missing} valori non sono stati letti. Usa Aggiorna per riprovare.` : `Dati letti alle ${formatDate(new Date(), { hour: "2-digit", minute: "2-digit" })}.`;
  }
  refresh.addEventListener("click", load);
  load();
  return node;
}

// The events the server returns for audit.read.security (app/v2/audit/service.py SECURITY_EVENT_CODES), in words.
const SECURITY_EVENTS = { ...auditEvents, LOGOUT: "Uscita dal sistema", ROLE_CONTEXT_CHANGED: "Cambio del contesto di ruolo", AUTH_THROTTLE_SUMMARY: "Riepilogo dei tentativi bloccati",
  USER_CREATED: "Account creato", USER_ACTIVATED: "Account attivato", USER_LOCKED: "Account bloccato", USER_UNLOCKED: "Account sbloccato", USER_SUSPENDED: "Account sospeso",
  USER_DISABLED: "Account disabilitato", USER_REENABLED: "Account riattivato", INVITATION_CREATED: "Invito creato", INVITATION_USED: "Invito usato",
  PASSWORD_RESET_REQUESTED: "Recupero password richiesto", PASSWORD_RESET_COMPLETED: "Password reimpostata", PASSWORD_CHANGED: "Password cambiata", PASSWORD_CHANGE_FAILED: "Cambio password non riuscito" };
// C10.1 C10-D1: AUDIT_EXPORT_CREATED is in SECURITY_EVENT_CODES, so it can be filtered here too (label from auditEvents).
export const SECURITY_FILTER_EVENTS = ["LOGIN_SUCCESS", "LOGIN_FAILED", "LOGOUT", "ACCESS_DENIED", "AUTH_THROTTLE_ACTIVATED", "USER_CREATED", "USER_ACTIVATED", "USER_LOCKED", "USER_UNLOCKED", "USER_SUSPENDED", "USER_REENABLED", "USER_DISABLED",
  "USER_ROLE_ASSIGNED", "USER_ROLE_REASSIGNED", "SESSION_REVOKED", "INVITATION_CREATED", "INVITATION_USED", "PASSWORD_CHANGED", "PASSWORD_CHANGE_FAILED", "PASSWORD_RESET_REQUESTED", "PASSWORD_RESET_COMPLETED",
  "MFA_FACTOR_ENROLLED", "MFA_FACTOR_REVOKED", "MFA_FACTORS_RESET", "MFA_CHALLENGE_FAILED", "MFA_RECOVERY_CODE_USED", "AUDIT_QUERY", "AUDIT_EXPORT_CREATED"];
export const securityEventName = (code) => nameOf(SECURITY_EVENTS, code);
const REASONS = { ADMIN_REQUEST: "Richiesta amministrativa", SECURITY_CHECK: "Verifica di sicurezza", LEFT_ORGANIZATION: "Cessazione del rapporto con la struttura", ADMINISTRATIVE_CORRECTION: "Correzione amministrativa",
  STAFF_PROVISIONING: "Creazione account", STATUS_CHANGE: "Cambio di stato", SELF_TARGET: "Operazione sul proprio account", OUT_OF_SCOPE: "Fuori dal perimetro", DEVICE_LOST: "Dispositivo o codici persi", FACTOR_COMPROMISED: "Fattore compromesso",
  // C10.1 C10-D1: the export reason the server shows on AUDIT_EXPORT_CREATED only (app/v2/audit/projection.py EVENT_REASONS).
  VERIFICA_ACCESSI: "Verifica accessi" };
/** The words of a recorded reason code. Any other recorded value is not repeated: older entries may contain free text. */
export const reasonText = (code) => (code ? REASONS[code] || "Altro motivo" : "—");

const PAGE_SIZE = 25;

export function administrationSecurity({ api }) {
  const node = page("security");
  const account = new URLSearchParams(location.search).get("account");
  const field = (label, control) => h("label", { className: "field" }, h("span", { text: label }), control);
  const select = (name, options) => h("select", { name }, ...options.map(([value, text]) => h("option", { value, text })));
  const form = h("form", { className: "admin-filters admin-security-filters", noValidate: true },
    account ? field("Eventi dell’account", select("side", [["target", "Sull’account"], ["actor", "Dall’account"]])) : null,
    field("Evento", select("event_code", [["", "Tutti"], ...SECURITY_FILTER_EVENTS.map((code) => [code, securityEventName(code)])])),
    field("Esito", select("outcome", [["", "Tutti"], ["SUCCESS", "Riuscito"], ["FAILURE", "Fallito"], ["DENIED", "Negato"]])),
    field("Dal", h("input", { type: "date", name: "from" })), field("Al", h("input", { type: "date", name: "to" })),
    h("div", { className: "admin-filter-actions" }, h("button", { type: "submit", className: "button", text: "Cerca" })));
  const feedback = h("div", { className: "admin-security-feedback" });
  const title = h("h2", { id: "admin-security-results", tabindex: "-1", text: "Eventi registrati" });
  const count = h("p", { className: "admin-security-count", role: "status" });
  const body = h("div", { className: "admin-list-content" });
  if (account) node.append(backLink(`/administration/users/${encodeURIComponent(account)}`, "Torna all’account"));
  node.append(head("Sicurezza", account ? "Eventi di accesso e di amministrazione di un solo account." : "Eventi di accesso e di amministrazione degli account."),
    h("section", { className: "admin-info-banner" }, h("span", { className: "admin-symbol", "aria-hidden": "true" }, icon("info")), h("div", {},
      h("p", { text: "Ogni consultazione viene registrata nel registro di audit. Gli eventi possono riguardare anche gli account dei pazienti e i tentativi di accesso negati a schede, accessi clinici, referti o documenti. Mostrano dati tecnici: evento, esito, data, ruolo, motivo e tipo di risorsa. Non mostrano dati sanitari né il contenuto clinico." }),
      account ? h("p", { text: "I cambi di assegnazione sono registrati sull’assegnazione e non sull’account: cercali nell’elenco generale con l’evento Cambio ruolo." }) : null)),
    h("section", { className: "admin-card", "aria-labelledby": title.id }, form, feedback, title, count, body));

  let filters = {}, number = 1, serial = 0;
  function readFilters() {
    const values = Object.fromEntries(new FormData(form));
    const from = auditDayBoundary(values.from), to = auditDayBoundary(values.to, 1);
    if (from && to && from >= to) return null;
    const result = {};
    if (account) result[values.side === "actor" ? "actor_public_id" : "target_public_id"] = account;
    if (values.event_code) result.event_code = values.event_code;
    if (values.outcome) result.outcome = values.outcome;
    if (from) result.occurred_from = from;
    if (to) result.occurred_to = to;
    return result;
  }
  const target = (row) => {
    if (String(row.target_type).toUpperCase() !== "USER" || !row.target_public_id) return row.target_type ? targetName(row.target_type) : "—";
    return h("a", { href: `/administration/users/${encodeURIComponent(row.target_public_id)}`, "data-route": true, text: "Apri account" });
  };
  const columns = [
    { label: "Data e ora", render: (row) => formatDate(row.occurred_at, { dateStyle: "short", timeStyle: "medium" }) },
    { label: "Evento", render: (row) => nameOf(SECURITY_EVENTS, row.event_code) },
    { label: "Esito", render: (row) => statusBadge(row.outcome) },
    { label: "Ruolo di chi ha agito", render: (row) => (row.active_role_code ? nameOf(roleNames, row.active_role_code) : "—") },
    { label: "Motivo", render: (row) => reasonText(row.metadata?.reason_code) },
    { label: "Risorsa", render: target },
  ];
  async function load({ focus = false } = {}) {
    const current = ++serial;
    count.textContent = "";
    body.replaceChildren(loadingState("Caricamento eventi…"));
    if (focus) title.focus();
    try {
      const { payload } = await api.listAuditEvents({ page: number, page_size: PAGE_SIZE, ...filters });
      if (current !== serial) return;
      const items = payload.items || [];
      count.textContent = Number.isInteger(payload.total) ? `${payload.total} ${payload.total === 1 ? "evento trovato" : "eventi trovati"}` : "";
      const table = items.length ? dataTable(columns, items) : emptyState("Nessun evento", "Nessun evento corrisponde ai filtri.");
      if (items.length) { table.classList.add("admin-table-wrap"); table.querySelector("table").classList.add("admin-security-table"); }
      body.replaceChildren(table);
      if (number > 1 || payload.links?.next) body.append(pagination({ page: number, hasNext: Boolean(payload.links?.next), onPrevious: () => { number -= 1; load({ focus: true }); }, onNext: () => { number += 1; load({ focus: true }); } }));
    } catch (error) {
      if (current === serial) body.replaceChildren(serviceError(error, load));
    }
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const next = readFilters();
    for (const name of ["from", "to"]) {                       // RV6-4: the error belongs to both dates
      if (next) { form.elements[name].removeAttribute("aria-invalid"); form.elements[name].removeAttribute("aria-describedby"); }
      else { form.elements[name].setAttribute("aria-invalid", "true"); form.elements[name].setAttribute("aria-describedby", "admin-security-range"); }
    }
    if (!next) { const alert = alertBox("L’intervallo di date non è valido: la data iniziale segue quella finale.", "danger"); alert.id = "admin-security-range"; feedback.replaceChildren(alert); form.elements.from.focus(); return; }
    feedback.replaceChildren();
    filters = next; number = 1; load();
  });
  filters = readFilters();
  load();
  return node;
}
