import { icon } from "./icons.mjs";
const STATUS = Object.freeze({
  BOOKED: ["Prenotata", "info"], CHECKED_IN: ["Check-in registrato", "success"], CANCELLED: ["Annullata", "danger"],
  NO_SHOW: ["Assente", "danger"], FULFILLED: ["Completata", "success"], DRAFT: ["Bozza", "warning"],
  FINAL: ["Disponibile", "success"], AMENDED: ["Corretto", "info"], ENTERED_IN_ERROR: ["Invalidato", "danger"],
  PRELIMINARY: ["Preliminare", "warning"], CORRECTED: ["Valore corretto", "info"], SUPERSEDED: ["Sostituito", ""],
  ENCOUNTER_INVALIDATED: ["Da accesso invalidato", ""], VERIFICATION_REQUIRED: ["Da verificare", "warning"],
  ASSESSMENT_ENCOUNTER_INVALIDATED: ["Valutata in un accesso poi invalidato", "warning"],
  // C05.2 ADR-048 §4: verification states of allergies/problems/medications (wording pending validation, matrix M6-M8).
  CONFIRMED: ["Verificato", "info"], REFUTED: ["Escluso dopo verifica", ""], RESOLVED: ["Risolto", ""],
  CLINICAL_ACCESS_INVALIDATED: ["Accesso clinico invalidato", "warning"], ADMINISTRATIVELY_CLOSED: ["Chiusa amministrativamente", ""], VISIT_RECORD_INVALIDATED: ["Registrazione della visita invalidata", "warning"],
  PLANNED: ["Pianificato", "info"], IN_PROGRESS: ["In corso", "warning"], COMPLETED: ["Completato", "success"],
  ACTIVE: ["Attivo", "success"], INACTIVE: ["Inattivo", "warning"], ARCHIVED: ["Archiviato", ""],
  INVITED: ["Invitato", "info"], LOCKED: ["Bloccato", "danger"], SUSPENDED: ["Sospeso", "warning"], DISABLED: ["Disabilitato", "danger"],
  PUBLISHED: ["Pubblicata", "success"], RETIRED: ["Superata", ""], REVOKED: ["Revocata", "danger"], EXPIRED: ["Scaduta", "danger"], VALID: ["Valida", "success"], PENDING: ["In verifica", "warning"],
  SUCCESS: ["Riuscito", "success"], FAILURE: ["Fallito", "danger"], DENIED: ["Negato", "danger"],
  UNREAD: ["Da leggere", "info"], READ: ["Letta", "success"],
});
export const h = (tag, attributes = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "className") node.className = value;
    else if (name.startsWith("on") && typeof value === "function") node.addEventListener(name.slice(2).toLowerCase(), value);
    else if (name === "text") node.textContent = value;
    else if (name === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const child of children.flat()) if (child !== undefined && child !== null) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  return node;
};
export const brand = () => h("a", { className: "brand", href: "/", "data-route": true, "aria-label": "Salus" }, h("img", { className: "brand__mark", src: "/assets/brand/salus-mark.svg", alt: "", width: "38", height: "38" }), h("span", { className: "brand__word", text: "Salus" }));
export function initials(value = "") { return value.split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase()).join("") || "S"; }
export function displayName(session) { return session?.patient?.display_name || session?.principal?.display_name || session?.principal?.name || session?.principal?.email || "Account Salus"; }
export function formatDate(value, options = { dateStyle: "medium" }) { if (!value) return "Non disponibile"; const date = new Date(value); return Number.isNaN(date.valueOf()) ? String(value) : new Intl.DateTimeFormat("it-IT", options).format(date); }
export function statusBadge(code) { const [label, tone] = STATUS[code] || [String(code || "Non disponibile").replaceAll("_", " "), ""]; return h("span", { className: `badge${tone ? ` badge--${tone}` : ""}`, dataset: { status: code || "" }, text: label }); }
export function loadingState(label = "Caricamento…") { return h("div", { role: "status", "aria-busy": "true" }, h("p", { text: label }), h("div", { className: "skeleton skeleton--row", "aria-hidden": "true" }), h("div", { className: "skeleton skeleton--row", "aria-hidden": "true" })); }
// C11-QA (REGOLE §3/§4.12): an icon of meaning, never the empty circle; callers pass the specific one.
export function emptyState(title, message, action, iconName = "info") { const body = h("div", { className: "empty-state" }, h("span", { className: "empty-state__icon", "aria-hidden": "true" }, icon(iconName)), h("h2", { text: title }), h("p", { className: "muted", text: message })); if (action) body.append(action); return body; }
export function serviceError(error, retry, { title: retryableTitle, message: retryableMessage, icon: retryableIcon = "settings", className = "", headingLevel = 2 } = {}) {
  const status = Number(error?.status);
  const unauthenticated = status === 401;
  const denied = status === 403;
  const missing = status === 404;
  const retryable = !unauthenticated && !denied && !missing;
  const title = unauthenticated ? "Sessione non valida" : denied ? "Non hai l’autorizzazione per visualizzare questa risorsa." : missing ? "Contenuto non trovato" : (retryableTitle || "Il servizio è temporaneamente non disponibile.");
  const message = unauthenticated ? "Accedi nuovamente per continuare." : denied ? "Torna all’area precedente oppure contatta un amministratore se ritieni di dover avere accesso a questa risorsa." : missing ? "La risorsa richiesta non è disponibile." : (retryableMessage || "Riprova tra qualche minuto. Se il problema persiste, contatta il supporto.");
  const action = retryable && retry ? h("button", { className: "button", type: "button", onClick: async (event) => {
    const button = event.currentTarget; if (button.disabled) return;
    setBusy(button, true, "Caricamento…");
    try { await retry(); } finally { if (button.isConnected) setBusy(button, false); }
  } }, icon("rotate-ccw"), h("span", { text: "Riprova" })) : denied ? h("button", { className: "button button--secondary", type: "button", onClick: () => { if (history.length > 1) history.back(); else location.assign("/"); } }, h("span", { text: "Torna indietro" })) : null;
  return h("section", { className: `service-error service-error--${unauthenticated ? "unauthenticated" : denied ? "denied" : missing ? "missing" : "unavailable"}${retryable && className ? ` ${className}` : ""}`, role: "alert" },
    h("span", { className: "service-error__icon", "aria-hidden": "true" }, icon(denied ? "lock" : unauthenticated ? "shield" : missing ? "file-text" : retryableIcon)),
    h(`h${headingLevel}`, { text: title }), h("p", { text: message }), action);
}
/** R01-BL-26 (focusin, app.mjs): a message taller than the window that takes the focus is shown from its beginning; the browser
 * centres it, which hides the first lines at 400%. */
export function revealMessage({ target }) {
  if (target.matches?.('[tabindex="-1"]:is(.alert, [role="alert"], [role="status"])') && target.getBoundingClientRect().height > innerHeight / 2) target.scrollIntoView({ block: "start" });
}
export function pageHeader(title, intro, actions = []) { return h("header", { className: "page-header" }, h("div", {}, h("h1", { text: title }), intro ? h("p", { className: "page-intro", text: intro }) : null), h("div", { className: "cluster" }, actions)); }
export function backLink(href, label = "Indietro") { return h("a", { className: "button button--quiet", href, "data-route": true }, icon("arrow-left"), h("span", { text: label })); }
export function checkboxField({ id, name, label, checked = false }) { return h("label", { className: "checkbox", for: id }, h("input", { id, name, type: "checkbox", checked: checked || undefined }), h("span", { text: label })); }
export function pagination({ page, hasNext, onPrevious, onNext }) { return h("nav", { className: "pagination", "aria-label": "Paginazione" }, h("button", { className: "button button--secondary", type: "button", disabled: page <= 1, onClick: onPrevious, text: "Precedenti" }), h("span", { text: `Pagina ${page}` }), h("button", { className: "button button--secondary", type: "button", disabled: !hasNext, onClick: onNext, text: "Successivi" })); }
export function summaryList(rows) { const dl = h("dl", { className: "summary-list" }); for (const [term, value] of rows) dl.append(h("dt", { text: term }), value instanceof Node ? h("dd", {}, value) : h("dd", { text: value ?? "Non disponibile" })); return dl; }
export function dataTable(columns, rows) { const table = h("table", { className: "data-table data-table--responsive" }, h("thead", {}, h("tr", {}, ...columns.map((column) => h("th", { scope: "col", text: column.label })) )), h("tbody")); for (const row of rows) table.tBodies[0].append(h("tr", {}, ...columns.map((column) => { const value = column.render ? column.render(row) : row[column.key]; return h("td", { dataset: { label: column.label } }, value instanceof Node ? value : String(value ?? "Non disponibile")); }))); return h("div", { className: "table-wrap", tabindex: "0", role: "region", "aria-label": `Tabella: ${columns.map(column => column.label).join(", ")}` }, table); }
export function patientSafetyBanner(encounter) { return h("section", { className: "patient-safety-banner", "aria-label": "Contesto clinico del paziente" }, h("div", {}, h("span", { className: "eyebrow", text: "Paziente in cura" }), h("strong", { text: encounter.patient.display_name }), h("span", { text: `Data di nascita: ${formatDate(encounter.patient.date_of_birth)}` })), h("div", {}, h("span", { text: encounter.appointment.service_name }), h("span", { text: formatDate(encounter.appointment.starts_at, { dateStyle: "medium", timeStyle: "short" }) }), statusBadge(encounter.status)), encounter.task_scope ? h("div", {}, h("strong", { text: "Attività assegnata" }), h("span", { text: encounter.task_scope.replaceAll("_", " ") })) : null); }
export function labelWithCode(name, code) {
  return name && code ? `${name} · ${code}` : name;
}

export function alertBox(message, tone = "info") { const iconName = tone === "success" ? "circle-check-big" : tone === "danger" || tone === "warning" ? "triangle-alert" : "info"; return h("div", { className: `alert${tone !== "info" ? ` alert--${tone}` : ""}`, role: tone === "danger" ? "alert" : "status" }, icon(iconName), h("div", {}, h("p", { text: message }))); }
// Preserve the original child nodes (including SVG and event listeners) and the
// pre-existing disabled/ARIA state across asynchronous requests.
const busyButtonState = new WeakMap();
export function setBusy(button, busy, label = "Operazione in corso…") {
  if (!button) return;
  if (busy) {
    if (busyButtonState.has(button)) return;
    const originalNodes = document.createDocumentFragment();
    while (button.firstChild) originalNodes.append(button.firstChild);
    busyButtonState.set(button, {
      originalNodes,
      disabled: button.disabled,
      ariaBusy: button.getAttribute("aria-busy"),
    });
    button.append(h("span", { className: "button__busy-label", text: label }));
    button.setAttribute("aria-busy", "true");
    button.disabled = true;
    return;
  }
  const previous = busyButtonState.get(button);
  if (!previous) return;
  button.replaceChildren(previous.originalNodes);
  if (previous.ariaBusy === null) button.removeAttribute("aria-busy");
  else button.setAttribute("aria-busy", previous.ariaBusy);
  button.disabled = previous.disabled;
  busyButtonState.delete(button);
}
function localizedValidationMessage(field) {
  const validity = field.validity;
  if (validity.valueMissing) return "Questo campo è obbligatorio.";
  if (validity.typeMismatch && field.type === "email") return "Inserisci un indirizzo e-mail valido.";
  if (validity.tooShort) return `Inserisci almeno ${field.minLength} caratteri.`;
  if (validity.tooLong) return `Inserisci al massimo ${field.maxLength} caratteri.`;
  if (validity.patternMismatch) return "Il formato inserito non è valido.";
  if (validity.badInput) return "Controlla il valore inserito.";
  if (validity.rangeOverflow) return field.dataset.rangeMessage || "Il valore supera il massimo consentito.";
  return field.validationMessage || "Campo non valido.";
}

export function validationSummary(form) {
  form.querySelector(".error-summary")?.remove();
  form.querySelectorAll(".field__error").forEach((node) => node.remove());
  for (const field of form.elements) {
    field.removeAttribute("aria-invalid");
    const described = (field.getAttribute("aria-describedby") || "").split(" ").filter((id) => id && id !== `${field.id}-error`);
    if (described.length) field.setAttribute("aria-describedby", described.join(" "));
    else field.removeAttribute("aria-describedby");
  }
  const invalid = [...form.elements].filter((field) => field.willValidate && !field.checkValidity());
  if (!invalid.length) return null;
  const box = h("div", { className: "error-summary", role: "alert", tabindex: "-1" }, h("h2", { text: "Controlla i dati inseriti" }));
  const list = h("ul");
  for (const field of invalid) {
    const label = field.labels?.[0]?.childNodes[0]?.textContent?.trim() || field.name;
    const message = localizedValidationMessage(field);
    const errorId = `${field.id}-error`;
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", `${field.getAttribute("aria-describedby") || ""} ${errorId}`.trim());
    const error = h("span", { id: errorId, className: "field__error", text: message });
    const anchor = field.parentElement?.classList.contains("auth-control") ? field.parentElement : field;
    anchor.after(error);
    list.append(h("li", {}, h("a", { href: `#${field.id}`, text: `${label}: ${message}`, onClick: (event) => { event.preventDefault(); field.focus(); } })));
  }
  box.append(list); form.prepend(box); box.focus(); return box;
}
export function closeOverlays() {
  const root = document.querySelector("#overlay-root");
  root?.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
  root?.replaceChildren();
}
export function mountDialog(dialog, trigger = document.activeElement) {
  // RV5-3: while a command of the dialog is running Escape does not close it, or its outcome would be shown to nobody.
  // The caller disables its own «Indietro» for the same time.
  const running = () => Boolean(dialog.querySelector(':is(.dialog__actions, [data-command-actions]) button[aria-busy="true"]'));
  dialog.addEventListener("cancel", (event) => { if (running()) event.preventDefault(); });
  // On the document: the disabled «Conferma» has lost the focus, and a second Escape closes a dialog without asking.
  const holdEscape = (event) => { if (event.key === "Escape" && running()) event.preventDefault(); };
  document.addEventListener("keydown", holdEscape, true);
  dialog.addEventListener("close", () => document.removeEventListener("keydown", holdEscape, true), { once: true });
  dialog.addEventListener("keydown", (event) => {
    if (event.key !== "Tab") return;
    const controls = [...dialog.querySelectorAll('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]')].filter((node) => node.getClientRects().length);
    const first = controls[0], last = controls.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  });
  // C10.1 C10-Z04: 'close' runs in a later task; if the user already chose another control in the meantime (Tab, click,
  // a second dialog), that choice wins. Focus returns to the trigger only when it is still in the dialog or nowhere.
  dialog.addEventListener("close", () => {
    const current = document.activeElement;
    const unchosen = !current || current === document.body || dialog.contains(current);
    dialog.remove();
    if (unchosen && trigger?.isConnected) trigger.focus();
  }, { once: true });
  document.querySelector("#overlay-root").append(dialog);
  dialog.showModal();
  return dialog;
}
export function confirmationDialog({ title, message, confirmLabel = "Conferma", danger = false, contextRows = [], reasonLabel = "", acknowledgeLabel = "", onConfirm, errorMessage, retryAfter = () => true }) {
  const body = h("div", { className: "dialog__body" }, h("span", { className: `state-dialog__icon${danger ? " state-dialog__icon--danger" : ""}`, "aria-hidden": "true" }, icon(danger ? "trash" : "triangle-alert")), h("h2", { text: title }), h("p", { text: message }));
  if (contextRows.length) body.append(h("dl", { className: "state-dialog__summary" }, ...contextRows.flatMap(([label, value]) => [h("dt", { text: label }), h("dd", { text: value })])));
  if (reasonLabel) body.append(h("div", { className: "state-dialog__reason" }, h("strong", { text: "Motivo" }), h("p", { text: reasonLabel })));
  // Optional explicit acknowledgement (e.g. identity checked at the desk): confirm stays disabled until it is ticked.
  const acknowledge = acknowledgeLabel ? h("input", { type: "checkbox", id: "state-confirm-acknowledge" }) : null;
  if (acknowledge) body.append(h("label", { className: "state-dialog__acknowledge", for: acknowledge.id }, acknowledge, h("span", { text: acknowledgeLabel })));
  const dialog = h("dialog", { className: `state-dialog${danger ? " state-dialog--danger" : ""}`, "aria-labelledby": "state-confirm-title" }, body, h("div", { className: "dialog__actions" }));
  body.querySelector("h2").id = "state-confirm-title";
  const cancel = h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() });
  // C07 RV-C07-07 F3 / RV-C07-08 N3: once a caller forbids the retry, no later tick of the acknowledgement re-enables it.
  let blocked = false;
  const confirm = h("button", { className: `button${danger ? " button--danger" : ""}`, type: "button", text: confirmLabel, onClick: async () => {
    setBusy(confirm, true); cancel.disabled = true;
    if (acknowledge) acknowledge.disabled = true;
    try { await onConfirm(); if (dialog.open) dialog.close(); }
    catch (error) {
      // C07 RV-C07-07 F3: a caller may forbid a blind retry after a conflict or an uncertain outcome (default: allowed).
      blocked = blocked || !retryAfter(error);
      if (dialog.isConnected) {
        const fallback = error.status === 412 ? "I dati sono cambiati. Chiudi e ricarica la pagina." : "Operazione non completata. Verifica lo stato aggiornato prima di riprovare.";
        dialog.querySelector(".alert")?.remove();
        // C10.2.1: a caller may return { text, tone } (a write that may be applied is a warning, not an error).
        const shown = errorMessage?.(error) ?? fallback;
        const { text, tone = "danger" } = shown && typeof shown === "object" ? shown : { text: shown };
        const failure = alertBox(text, tone); failure.tabIndex = -1;
        dialog.firstChild.append(failure);
      }
    }
    finally {
      setBusy(confirm, false); cancel.disabled = false;
      if (acknowledge) { acknowledge.disabled = false; confirm.disabled = !acknowledge.checked; }
      if (blocked) confirm.disabled = true;
      // C03 a11y A1: disabling the focused confirm moved focus to <body>; after a failure the error takes it (no-op otherwise).
      // RV-C07-08: a confirm disabled just now may still be document.activeElement, so a blocked confirm hands focus over.
      if (dialog.open && (blocked || !dialog.contains(document.activeElement))) dialog.querySelector(".alert")?.focus();
    }
  } });
  if (acknowledge) {
    confirm.disabled = !acknowledge.checked;
    // A busy confirm stays disabled whatever happens to the tick (no second POST during the request).
    acknowledge.addEventListener("change", () => { if (confirm.getAttribute("aria-busy") === "true") return; confirm.disabled = blocked || !acknowledge.checked; });
  }
  dialog.lastChild.append(cancel, confirm); mountDialog(dialog); cancel.focus(); return dialog;
}

export function staleDataAlert(onReview, title = "Questa scheda è stata modificata da un altro utente.") {
  return h("div", { className: "stale-data-alert", role: "alert" },
    h("span", { className: "stale-data-alert__icon", "aria-hidden": "true" }, icon("file-text")),
    h("strong", { text: title }),
    h("p", { text: "I dati visualizzati potrebbero non essere aggiornati. Rivedi le informazioni prima di salvare nuovamente." }),
    h("button", { type: "button", className: "button button--secondary", text: "Rivedi dati", onClick: onReview }));
}
export function sessionExpiringDialog({ api, store, onLogout, trigger = document.activeElement }) {
  const dialog = h("dialog", { className: "state-dialog state-dialog--session", "aria-labelledby": "session-expiring-title" },
    h("div", { className: "dialog__body" },
      h("span", { className: "state-dialog__icon state-dialog__icon--warning", "aria-hidden": "true" }, icon("clock")),
      h("h2", { id: "session-expiring-title", text: "La sessione sta per scadere" }),
      h("p", { text: "Per motivi di sicurezza la sessione terminerà tra meno di 2 minuti." })),
    h("div", { className: "dialog__actions" }));
  const continueButton = h("button", { className: "button", type: "button", text: "Continua sessione", onClick: async () => {
    if (continueButton.disabled) return;
    setBusy(continueButton, true);
    try {
      const next = await api.restore(); // Authenticated GET touches the server-side idle expiry.
      if (!next || new Date(next.idle_expires_at).getTime() <= Date.now()) throw new Error("Session expired");
      store.setSession(next); dialog.close();
    } catch { dialog.querySelector(".alert")?.remove(); dialog.querySelector(".dialog__body").append(alertBox("Non è stato possibile confermare la sessione sul server. Esci e accedi di nuovo.", "danger")); }
    finally { if (continueButton.isConnected) setBusy(continueButton, false); }
  } });
  const exitButton = h("button", { className: "button button--secondary", type: "button", text: "Esci", onClick: () => { dialog.close(); onLogout(); } });
  dialog.querySelector(".dialog__actions").append(continueButton, exitButton);
  mountDialog(dialog, trigger); continueButton.focus(); return dialog;
}
