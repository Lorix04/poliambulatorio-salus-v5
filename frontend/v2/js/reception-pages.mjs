import { icon } from "./icons.mjs";
import {
  alertBox, confirmationDialog, emptyState, formatDate, h, loadingState, pagination,
  pageHeader, serviceError, setBusy, staleDataAlert, statusBadge, validationSummary,
} from "./components.mjs";
import { consentView, closureState, contactSaveFailure, daySummary, dayTotalDetail, greeting, homonymMatches, isVisitDay, sameIdentityRows, maskFiscalCode, patientChoiceFacts, portalAccessView, portalConflictNotice, patientCreateFailure, portalFailure, receptionStatusCode, romeDay, welcomeQueue, workplaceFacts } from "./reception-logic.mjs";
import { commandOutcome } from "./manager-logic.mjs";

const ROME_TZ = "Europe/Rome";
const appointmentTime = (value) => new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(new Date(value));
const appointmentDate = (value) => formatDate(value, { dateStyle: "long", timeZone: ROME_TZ });
const initials = (row) => `${row?.first_name?.[0] || ""}${row?.last_name?.[0] || ""}`.toUpperCase() || "PA";
const fullName = (row) => [row?.first_name, row?.last_name].filter(Boolean).join(" ") || "Paziente";
const age = (dob) => {
  if (!dob) return null;
  const birth = new Date(`${dob}T12:00:00`); const now = new Date();
  let years = now.getFullYear() - birth.getFullYear();
  const beforeBirthday = now.getMonth() < birth.getMonth() || (now.getMonth() === birth.getMonth() && now.getDate() < birth.getDate());
  if (beforeBirthday) years -= 1;
  return years > 0 ? `${years} anni` : null;
};

function main(title, intro, actions = [], className = "") {
  const node = h("main", { className: `page-main reception-page${className ? ` ${className}` : ""}`, id: "main-content", tabindex: "-1" });
  node.append(pageHeader(title, intro, actions)); return node;
}
function routeButton(href, label, secondary = false, iconName = null) {
  const attrs = { className: `button${secondary ? " button--secondary" : ""}`, href, "data-route": true };
  return h("a", attrs, iconName ? icon(iconName) : null, h("span", { text: label }));
}
function sectionTitle(title, action = null) {
  return h("div", { className: "reception-section-title" }, h("h2", { text: title }), action);
}
function personChip(patient, { compact = false } = {}) {
  return h("div", { className: `reception-person${compact ? " reception-person--compact" : ""}` },
    h("span", { className: "reception-avatar", text: initials(patient), "aria-hidden": "true" }),
    h("span", { className: "reception-person__copy" }, h("strong", { text: fullName(patient) }), h("small", { text: [patient?.date_of_birth ? formatDate(patient.date_of_birth) : null, age(patient?.date_of_birth)].filter(Boolean).join(" · ") }))
  );
}
function practitionerName(catalog, id) {
  const row = catalog?.practitioners?.find((item) => item.public_id === id);
  return row ? `${row.first_name} ${row.last_name}` : "Professionista assegnato";
}
async function loadCatalog(api) {
  try {
    const [services, locations, practitioners] = await Promise.all([api.listServices(1, 100), api.listLocations(1, 100), api.listPractitioners(1, 100)]);
    return { services: services.payload.items || [], locations: locations.payload.items || [], practitioners: practitioners.payload.items || [] };
  } catch { return { services: [], locations: [], practitioners: [] }; }
}
function receptionAppointmentTable(rows, catalog, { canCheckIn = false, now = Date.now(), withDate = false } = {}) {
  const wrap = h("div", { className: "reception-table-wrap" });
  // C03.1 U3: --queue gives the overview and closure queue a compact card on the phone.
  const table = h("table", { className: "reception-table reception-table--queue" },
    h("thead", {}, h("tr", {},
      h("th", { scope: "col", text: withDate ? "Data e ora" : "Ora" }),
      h("th", { scope: "col", text: "Paziente" }),
      h("th", { scope: "col", text: "Prestazione" }),
      h("th", { scope: "col", text: "Professionista" }),
      h("th", { scope: "col", text: "Stato" }),
      h("th", { scope: "col", text: "Azioni" })
    )), h("tbody"));
  const lookAlike = sameIdentityRows(rows);   // C11-QA Q-03
  for (const row of rows) {
    // The agenda projection carries name and date of birth only; the appointment detail links to the patient.
    const checkIn = canCheckIn && row.status === "BOOKED" && isVisitDay(row.starts_at, now);
    const label = checkIn ? "Check-in" : "Apri";
    table.tBodies[0].append(h("tr", { className: row.overdue ? "reception-table__late" : "" },
      h("td", { "data-label": withDate ? "Data e ora" : "Ora" }, withDate ? h("span", { className: "reception-cell-stack" }, h("strong", { text: appointmentTime(row.starts_at) }), h("small", { text: appointmentDate(row.starts_at) })) : h("strong", { text: appointmentTime(row.starts_at) })),
      h("td", { "data-label": "Paziente" }, row.patient ? personChip(row.patient, { compact: true }) : h("span", { text: "Paziente" }),
        lookAlike.has(row.public_id) ? h("small", { className: "reception-late reception-homonym", text: "Stessi nome e data di nascita di un’altra visita di oggi: verifica il codice fiscale" }) : null),
      h("td", { "data-label": "Prestazione" }, h("span", { className: "reception-cell-stack" }, h("strong", { text: row.service_name || "Prestazione" }),
        // C11-QA Q-04: the site of the visit, as in the agenda table.
        catalog?.locations?.find((location) => location.public_id === row.location_public_id)?.name ? h("small", { text: catalog.locations.find((location) => location.public_id === row.location_public_id).name }) : null)),
      h("td", { "data-label": "Professionista" }, h("span", { className: "reception-cell-stack" }, h("strong", { text: practitionerName(catalog, row.practitioner_public_id) }))),
      h("td", { "data-label": "Stato" }, statusBadge(receptionStatusCode(row)), row.overdue ? h("small", { className: "reception-late", text: "Oltre l’orario" }) : null),
      h("td", { "data-label": "Azioni" }, h("div", { className: "reception-row-actions" }, h("a", {
        className: `button button--secondary button--compact${checkIn ? " reception-row-checkin" : ""}`,
        href: `/app/reception/appointments/${row.public_id}`, "data-route": true, text: label,
        "aria-label": `${label} · appuntamento di ${fullName(row.patient)} delle ${appointmentTime(row.starts_at)}`,
      })))
    ));
  }
  wrap.append(table); return wrap;
}

export function receptionToday({ reception, api, session, store }) {
  const now = Date.now();
  const place = workplaceFacts(session?.workplace);
  const dateLabel = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ }).format(new Date(now));
  // C03-F01: organization and site come from the session workplace; no fixed placeholder names.
  const titleIntro = [`${dateLabel[0]?.toUpperCase() || ""}${dateLabel.slice(1)}`, place?.organization || session?.organization?.name, place?.site].filter(Boolean).join(" · ");
  const node = main("Agenda di oggi", titleIntro, [routeButton("/app/reception/patients", "Cerca paziente", true, "search"), routeButton("/app/reception/book", "Nuova prenotazione", false, "plus")], "reception-dashboard");
  node.querySelector(".page-header")?.prepend(h("p", { className: "reception-greeting", text: greeting(now, place?.operator) }));
  const body = h("div", { className: "reception-dashboard__body" }, loadingState("Caricamento agenda…")); node.append(body);
  const canCheckIn = store?.hasCapability?.("appointment.check_in") ?? false;
  const load = async () => {
    try {
      // C03-F02/F04: one whole-day, server-scoped projection (all pages), no per-row detail requests.
      // C03.1 S6: the closure counter is the server queue (today and previous days), not only today's rows.
      const [rows, catalog, closureCount] = await Promise.all([reception.todayAgenda(romeDay(now)), loadCatalog(api), reception.closureCount(romeDay(now)).catch(() => null)]);
      const summary = daySummary(rows, now);
      const queue = welcomeQueue(rows, now);
      // Independent review C031-R4: a failed counter is said, not replaced silently by today's rows (that hid the backlog).
      const closureFailed = closureCount === null;
      const toClose = closureFailed ? rows.filter((row) => closureState(row) === "to-close").length : closureCount;
      const metric = (iconName, tone, value, label, detail) => h("article", { className: "reception-metric" }, h("span", { className: `reception-metric__icon reception-metric__icon--${tone}` }, icon(iconName)), h("div", {}, h("strong", { text: String(value) }), h("span", { text: label }), h("small", { text: detail })));
      const metrics = h("section", { className: "reception-metrics", "aria-label": "Riepilogo della giornata" },
        metric("calendar-days", "success", summary.total, summary.total === 1 ? "visita oggi" : "visite oggi", dayTotalDetail(summary)),
        metric("clock", "warning", summary.toWelcome, "da accogliere", summary.overdue ? `${summary.overdue} oltre l’orario` : "Nessuna oltre l’orario"),
        metric("users", "danger", summary.noShow, summary.noShow === 1 ? "assenza" : "assenze", summary.noShow ? "Assenze registrate oggi" : "Nessuna assenza registrata"));
      const agendaLink = h("a", { href: "/app/reception/agenda", "data-route": true }, h("span", { text: "Vedi agenda completa" }), icon("arrow-right"));
      const welcome = h("section", { className: "card reception-dashboard__appointments" }, sectionTitle("Da accogliere", agendaLink),
        queue.length ? receptionAppointmentTable(queue.slice(0, 8), catalog, { canCheckIn, now })
          : emptyState(rows.length ? "Nessun paziente da accogliere" : "Nessuna visita oggi", rows.length ? "Le visite prenotate di oggi sono già state gestite." : "Non risultano appuntamenti per oggi.", routeButton("/app/reception/book", "Nuova prenotazione")),
        queue.length > 8 ? h("p", { className: "muted", text: `Sono mostrate le prime 8 di ${queue.length} visite da accogliere.` }) : null);
      // MB-03 / ADR-043 D3, C03.1 S6/U3: a compact link to the closure queue (today and backlog) instead of a second table.
      const closing = toClose || closureFailed ? h("a", { className: "reception-closure-callout", href: "/app/reception/closures", "data-route": true },
        h("span", { className: "reception-closure-callout__icon", "aria-hidden": "true" }, icon("file-text")),
        h("span", { className: "reception-closure-callout__text" }, h("strong", { text: !toClose ? "Visite da chiudere" : toClose === 1 ? "1 visita da chiudere" : `${toClose} visite da chiudere` }),
          h("small", { text: closureFailed ? "Conteggio completo non disponibile: apri la coda per verificare" : "Accesso clinico invalidato dal medico" })),
        icon("arrow-right")) : null;
      // C03 specialist review U1: organization and site are in the header (>=64rem) and in the subtitle, so no rail card repeats them.
      const quick = h("section", { className: "card reception-rail-card" }, h("h2", { text: "Azioni rapide" }), h("div", { className: "reception-quick-list" },
        h("a", { href: "/app/reception/book", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("plus")), h("span", {}, h("strong", { text: "Nuova prenotazione" }), h("small", { text: "Cerca disponibilità e prenota" }))),
        h("a", { href: "/app/reception/patients/new", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("users")), h("span", {}, h("strong", { text: "Nuovo paziente" }), h("small", { text: "Registra un nuovo paziente" }))),
        h("a", { href: "/app/reception/agenda", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("calendar-days")), h("span", {}, h("strong", { text: "Agenda completa" }), h("small", { text: "Filtri per sede, professionista e stato" })))
      ));
      // U2: patients waiting at the desk come first. ADR-043 D3: a closure changes neither status nor slot, so it follows the
      // queue; its count is in the first counter. (Round-4 review S6: an in-page link to it is in the backlog.)
      body.replaceChildren(metrics, h("div", { className: "reception-dashboard__grid" }, h("div", { className: "reception-dashboard__main" }, welcome, closing), h("aside", { className: "reception-dashboard__rail" }, quick)));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

/** C03.1 S6: the server queue of started visits awaiting administrative closure. "Da chiudere oggi" and "Chiusure
 * arretrate" (previous 366 days) in chronological order, with a site filter that only narrows the server scope.
 * No bulk or automatic closure: each visit is closed from its detail. */
export function receptionClosures({ reception, api }) {
  const today = romeDay();
  const node = main("Visite da chiudere", "Visite già avviate il cui accesso clinico è stato invalidato dal medico: chiudile dal dettaglio, una alla volta.", [], "reception-closures");
  const siteSelect = h("select", { id: "closures-site", name: "site" }, h("option", { value: "", text: "Tutte le sedi del tuo profilo" }));
  const filters = h("form", { className: "reception-closures__filters", role: "search", "aria-label": "Filtra le visite da chiudere" },
    h("label", { className: "field", for: "closures-site" }, "Sede", siteSelect));
  const sections = { today: h("section", { className: "card reception-closures__section", "aria-labelledby": "closures-today" }), backlog: h("section", { className: "card reception-closures__section", "aria-labelledby": "closures-backlog" }) };
  const titles = { today: "Da chiudere oggi", backlog: "Chiusure arretrate" };
  const pages = { today: 1, backlog: 1 };
  node.append(filters, sections.today, sections.backlog);
  let catalog = { locations: [], practitioners: [], services: [] };
  const render = async (scope) => {
    const section = sections[scope];
    section.replaceChildren(h("h2", { id: `closures-${scope}`, text: titles[scope] }), loadingState());
    try {
      const result = await reception.closureQueue(scope, today, { page: pages[scope], locationPublicId: siteSelect.value || undefined });
      const heading = h("h2", { id: `closures-${scope}`, text: result.total ? `${titles[scope]} (${result.total})` : titles[scope] });
      if (!result.items.length) {
        section.replaceChildren(heading, h("p", { className: "muted", text: scope === "today" ? "Nessuna visita di oggi da chiudere." : "Nessuna chiusura arretrata negli ultimi 12 mesi." }));
        return;
      }
      // Real-Chrome QA C03.1: native replaceChildren() stringifies null ("null" on screen); only real nodes are passed.
      section.replaceChildren(...[heading, receptionAppointmentTable(result.items, catalog, { withDate: scope === "backlog" }),
        result.total > result.pageSize ? pagination({ page: result.page, hasNext: result.hasNext,
          onPrevious: () => { pages[scope] -= 1; render(scope); }, onNext: () => { pages[scope] += 1; render(scope); } }) : null].filter(Boolean));
    } catch (error) { section.replaceChildren(h("h2", { id: `closures-${scope}`, text: titles[scope] }), serviceError(error, () => render(scope))); }
  };
  siteSelect.addEventListener("change", () => { pages.today = 1; pages.backlog = 1; render("today"); render("backlog"); });
  (async () => {
    catalog = await loadCatalog(api);
    for (const location of catalog.locations) siteSelect.append(h("option", { value: location.public_id, text: location.name }));
    filters.hidden = catalog.locations.length < 2;
    render("today"); render("backlog");
  })();
  return node;
}

// C03 re-review RR4: maxlength = server limits (organization/api.py PatientInput / PatientUpdate).
function patientForm(patient = {}, { creation = false } = {}) {
  return h("form", { className: "reception-patient-form", novalidate: true },
    h("section", { className: "card reception-form-section" }, h("h2", { text: "Dati anagrafici" }), h("div", { className: "grid grid--2" },
      h("label", { className: "field", for: "first-name" }, "Nome", h("input", { id: "first-name", name: "first_name", required: true, maxlength: "100", value: patient.first_name || "", readonly: patient.public_id ? true : undefined })),
      h("label", { className: "field", for: "last-name" }, "Cognome", h("input", { id: "last-name", name: "last_name", required: true, maxlength: "100", value: patient.last_name || "", readonly: patient.public_id ? true : undefined })),
      h("label", { className: "field", for: "dob" }, "Data di nascita", h("input", { id: "dob", name: "date_of_birth", type: "date", required: true, value: patient.date_of_birth || "", readonly: patient.public_id ? true : undefined })),
      creation ? h("label", { className: "field", for: "fiscal-code" }, "Codice fiscale", h("input", { id: "fiscal-code", name: "fiscal_code", maxlength: "32", value: patient.fiscal_code || "" })) : null
    )),
    h("section", { className: "card reception-form-section" }, h("h2", { text: "Contatti" }), h("div", { className: "grid grid--2" },
      h("label", { className: "field", for: "email" }, "E-mail", h("input", { id: "email", name: "email", type: "email", maxlength: "320", value: patient.email || "" })),
      h("label", { className: "field", for: "phone" }, "Telefono", h("input", { id: "phone", name: "phone", type: "tel", maxlength: "64", value: patient.phone || "" })),
      h("label", { className: "field reception-field--wide", for: "address" }, "Indirizzo", h("input", { id: "address", name: "address", maxlength: "320", value: patient.address || "" }))
    ))
  );
}

// C03-F21: confirmation shown once by the detail of the patient just created (in memory, no URL parameter).
let pendingNotice = null;

export function receptionPatientNew({ reception, navigate }) {
  const node = main("Nuovo paziente", "Inserisci i dati amministrativi necessari per registrare un nuovo paziente.", [], "reception-patient-new");
  node.querySelector(".page-header")?.before(h("a", { className: "reception-back-link", href: "/app/reception/patients", "data-route": true }, icon("arrow-left"), h("span", { text: "Pazienti" })));
  const form = patientForm({}, { creation: true });
  const submit = h("button", { className: "button reception-primary-action", type: "submit", text: "Crea paziente" });
  form.append(h("section", { className: "card reception-form-section reception-form-section--portal" }, h("h2", { text: "Accesso al portale" }), h("div", { className: "reception-inline-info" }, icon("info"), h("p", { text: "Dopo la creazione del paziente potrai inviare un invito per l’accesso al Portale Salus. Non è necessario impostare una password in questa fase." })), h("div", { className: "reception-form-actions" }, submit, h("a", { href: "/app/reception/patients", "data-route": true, text: "Annulla" }))));
  const aside = h(
    "aside",
    { className: "reception-new-patient-aside" },
    h(
      "section",
      { className: "card reception-guidance" },
      h(
        "div",
        { className: "reception-guidance__intro" },
        h("span", { className: "reception-guidance__icon" }, icon("info")),
        h("div", {}, h("h2", { text: "Informazioni utili" }), h("p", { text: "Verifica con attenzione i dati anagrafici e il codice fiscale. Potrai sempre modificarli in un secondo momento." }))
      ),
      h("hr"),
      h("h3", { text: "Cosa succede dopo?" }),
      h(
        "ol",
        { className: "reception-guidance__steps" },
        h("li", {}, h("span", { text: "1" }), h("p", { text: "Il paziente viene creato nel sistema." })),
        h("li", {}, h("span", { text: "2" }), h("p", { text: "Potrai inviare un invito per l’accesso al Portale Salus." })),
        h("li", {}, h("span", { text: "3" }), h("p", { text: "Il paziente riceverà le istruzioni tramite il canale configurato dal sistema." }))
      )
    )
  );
  const clearServerValidation = () => {
    form.querySelector(".reception-validation-banner")?.remove();
    form.querySelectorAll(".reception-field--invalid").forEach((field) => field.classList.remove("reception-field--invalid"));
    form.querySelectorAll(".reception-field-error").forEach((error) => error.remove());
    form.querySelectorAll('[data-server-invalid="true"]').forEach((field) => { field.removeAttribute("data-server-invalid"); field.removeAttribute("aria-invalid"); });
  };
  const showFiscalCodeError = () => {
    const field = form.elements.fiscal_code;
    if (!field) return;
    const label = field.closest(".field");
    const errorId = "fiscal-code-server-error";
    field.dataset.serverInvalid = "true";
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", errorId);
    label?.classList.add("reception-field--invalid");
    field.after(h("span", { id: errorId, className: "reception-field-error", text: "Controlla il codice fiscale e inserisci un valore valido." }));
    const banner = h("div", { className: "reception-validation-banner", role: "alert", tabindex: "-1" }, icon("triangle-alert"), h("div", {}, h("strong", { text: "Ci sono dati da correggere" }), h("ul", {}, h("li", {}, h("a", { href: "#fiscal-code", text: "Controlla il codice fiscale", onClick: (event) => { event.preventDefault(); field.focus(); } })))));
    form.prepend(banner);
    banner.focus();
  };
  form.elements.fiscal_code?.addEventListener("input", clearServerValidation);
  // C03-F21: a corrected field loses its inline error at once, and the summary loses its entry.
  form.addEventListener("input", (event) => {
    const field = event.target;
    if (field.getAttribute("aria-invalid") !== "true" || field.dataset.serverInvalid === "true" || !field.checkValidity()) return;
    field.removeAttribute("aria-invalid");
    document.getElementById(`${field.id}-error`)?.remove();
    const described = (field.getAttribute("aria-describedby") || "").split(" ").filter((value) => value && value !== `${field.id}-error`);
    if (described.length) field.setAttribute("aria-describedby", described.join(" ")); else field.removeAttribute("aria-describedby");
    const summary = form.querySelector(".error-summary");
    summary?.querySelector(`a[href="#${field.id}"]`)?.closest("li")?.remove();
    if (summary && !summary.querySelector("li")) summary.remove();
  });
  // C03-F20: advisory homonym check before creation; the operator decides, the server still validates.
  let homonymsAccepted = false;
  for (const name of ["first_name", "last_name", "date_of_birth"]) form.elements[name]?.addEventListener("input", () => { homonymsAccepted = false; form.querySelector(".reception-homonym-warning")?.remove(); });
  const showHomonyms = (matches) => {
    form.querySelector(".reception-homonym-warning")?.remove();
    const duplicate = matches?.some((row) => row.sameBirthDate);
    const title = matches === null ? "Non è stato possibile verificare gli omonimi" : duplicate ? "Possibile paziente già registrato" : "Esistono pazienti con lo stesso nome";
    const message = matches === null ? "Controlla nell’elenco pazienti prima di creare una nuova scheda." : duplicate ? "Almeno un paziente ha anche la stessa data di nascita. Verifica che non sia la stessa persona." : "Verifica data di nascita e codice fiscale prima di creare una nuova scheda.";
    // C03 a11y A2: the focused warning is named by its title and described by what to check.
    const warning = h("section", { className: "card reception-homonym-warning", tabindex: "-1", "aria-labelledby": "reception-homonym-title", "aria-describedby": "reception-homonym-message" },
      h("h2", { id: "reception-homonym-title", text: title }), h("p", { id: "reception-homonym-message", text: message }),
      matches?.length ? h("ul", { className: "reception-homonym-list" }, ...matches.map((row) => h("li", {},
        h("strong", { text: `${row.first_name} ${row.last_name}` }), h("small", { text: [...patientChoiceFacts(row), row.status === "DECEASED" ? "Deceduto" : null].filter(Boolean).join(" · ") }),
        h("a", { href: `/app/reception/patients/${row.public_id}`, "data-route": true, text: "Apri scheda" })))) : null,
      h("div", { className: "reception-form-actions" },
        h("button", { className: "button", type: "button", text: "Crea comunque", onClick: () => { homonymsAccepted = true; warning.remove(); form.requestSubmit(); } }),
        h("button", { className: "button button--secondary", type: "button", text: "Modifica i dati", onClick: () => form.elements.first_name.focus() })));
    form.prepend(warning); warning.focus();
  };
  // C10.2.1 EXT-C102-02: the create sends no Idempotency-Key. `inFlight` refuses a second submit while one is running (Enter,
  // double click, «Crea comunque», form.requestSubmit), whatever the button state; `verifyLock` (the focused notice) refuses
  // any creation after an answer that may have been applied, until the operator has checked the patient list from here.
  let inFlight = false; let verifyLock = null;
  // review R1021-01/02: the check searches the values that were sent (`sent`); the fields stay visible but read-only meanwhile,
  // and a «Crea comunque» given before the uncertain answer never covers the next submit.
  const lockUntilVerified = (failure, sent) => {
    homonymsAccepted = false;   // review R1021-01
    const fields = [...form.querySelectorAll("input")].filter((field) => !field.readOnly);
    fields.forEach((field) => { field.readOnly = true; });
    const status = h("p", { className: "reception-create-verify-status", role: "status" });
    const verify = h("button", { className: "button button--secondary", type: "button", onClick: async () => {
      setBusy(verify, true); status.textContent = "";
      try {
        const matches = homonymMatches((await reception.patientPage(sent.last_name, 1, 100)).items, sent);
        verifyLock = null; failure.remove(); submit.disabled = false;
        fields.forEach((field) => { field.readOnly = false; });
        if (matches.length) { showHomonyms(matches); return; }      // the existing card is offered first; «Crea comunque» stays explicit
        const clear = h("div", { className: "reception-create-error", tabindex: "-1" }, alertBox("Nell’elenco dei pazienti non risulta una scheda con questi dati. Puoi confermare la registrazione.", "info"));
        form.prepend(clear); clear.focus();
      } catch { status.textContent = "La verifica dell’elenco non è riuscita: la registrazione resta bloccata. Puoi ripetere soltanto la verifica."; }
      // final review R1021F-03: a failed check re-enables the button the busy state had disabled; the focus returns to it
      finally { if (verify.isConnected) { setBusy(verify, false); if (!document.activeElement || document.activeElement === document.body) verify.focus(); } }
    } }, icon("search"), h("span", { text: "Verifica nell’elenco pazienti" }));
    failure.append(h("div", { className: "reception-form-actions" }, verify), status);
    verifyLock = failure; submit.disabled = true;
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (inFlight) return;
    if (verifyLock) { verifyLock.focus(); return; }
    // C03 a11y A7: an earlier creation error never stays above the outcome of a new submit.
    clearServerValidation(); form.querySelector(".error-summary")?.remove(); form.querySelector(".reception-create-error")?.remove(); if (validationSummary(form)) return;
    inFlight = true; setBusy(submit, true); const values = Object.fromEntries(new FormData(form)); Object.keys(values).forEach((key) => { if (values[key] === "") values[key] = null; });
    try {
      if (!homonymsAccepted) {
        let matches = null;
        try { matches = homonymMatches((await reception.patientPage(values.last_name, 1, 100)).items, values); } catch { matches = null; }
        if (matches === null || matches.length) { showHomonyms(matches); return; }
      }
      const row = await reception.createPatient(values);
      pendingNotice = { id: row.public_id, title: "Paziente registrato", text: values.email ? "Ora puoi prenotare una visita o inviare l’invito al portale." : "Ora puoi prenotare una visita. Per l’invito al portale aggiungi un indirizzo e-mail.", tone: "success" };
      navigate(`/app/reception/patients/${row.public_id}`, { replace: true });
    }
    catch (error) {
      // C10.2 B (BL-C101-03): one classifier (reception-logic patientCreateFailure) for the fiscal-code conflict, a wait,
      // a request still in progress and any other failure.
      const failed = patientCreateFailure(error);
      if (failed.duplicate) showFiscalCodeError();
      // Round-4 review S4: focus the prepended error, as the contact save does (J-BUG-01); the old one was cleared on submit.
      else {
        const failure = h("div", { className: "reception-create-error", tabindex: "-1" }, alertBox(failed.text, failed.lock ? "warning" : "danger"));
        if (failed.lock) lockUntilVerified(failure, values);
        form.prepend(failure); failure.focus();
      }
    }
    finally { inFlight = false; setBusy(submit, false); if (verifyLock) submit.disabled = true; }
  };
  node.append(h("div", { className: "reception-two-column reception-two-column--form" }, form, aside)); return node;
}

export function receptionPatientDetail({ id, reception, portal, api, store }) {
  const node = main("Dettaglio paziente", "Dati amministrativi e accesso al Portale Paziente.", [], "reception-patient-detail");
  node.querySelector(".page-header")?.remove();
  node.prepend(h("a", { className: "reception-back-link", href: "/app/reception/patients", "data-route": true }, icon("arrow-left"), h("span", { text: "Pazienti" })));
  // C03-F21: a heading exists at mount, so the document title and route announcement are not "Salus · Salus".
  const body = h("div", {}, h("h1", { className: "reception-patient-loading-title", text: "Scheda paziente" }), loadingState()); node.append(body);
  let notice = pendingNotice?.id === id ? pendingNotice : null; pendingNotice = null;
  const report = (title, text, tone = "success") => { notice = { title, text, tone }; };
  const focusNotice = (target) => {
    const open = document.querySelector("#overlay-root dialog[open]");
    if (open) open.addEventListener("close", () => { if (target.isConnected) target.focus(); }, { once: true });
    else target.focus();
  };
  const load = async () => {
    try {
      const patient = await reception.loadPatient(id); let appointments = []; let catalog = { practitioners: [] };
      try { const [result, cat] = await Promise.all([api.listAppointments({ patient_public_id: id, page: 1, page_size: 25 }), loadCatalog(api)]); appointments = result.payload.items || []; catalog = cat; } catch { /* optional enrichment */ }
      // C03.1 F34: consent state and history (read-only; recording from this area waits for the purpose catalogue, OPEN-03).
      let consents = null; let consentsFailed = false;
      if (store?.hasCapability?.("privacy.consent.collect")) {
        try { consents = consentView(await api.getPatientConsents(id)); } catch { consentsFailed = true; }
      }
      const outcome = notice; notice = null;
      // C04.3 R1: a 409 is explained on the reloaded portal state (the text is then a function of the fresh card view).
      const outcomeText = outcome && (typeof outcome.text === "function" ? outcome.text(portalAccessView(patient.portal_access, patient)) : outcome.text);
      const noticeNode = outcome ? h("div", { className: "reception-action-notice", tabindex: "-1" }, alertBox(`${outcome.title}. ${outcomeText}`, outcome.tone)) : null;
      const form = patientForm(patient); form.id = "reception-contact-form";
      const save = h("button", { className: "button", type: "submit", text: "Salva contatti" });
      // C03 re-review RR5: update_patient answers 409 for a patient who is not ACTIVE, so "Modifica" is offered to active patients only.
      const editButton = h("button", { className: "button button--secondary reception-patient-edit", type: "button", "aria-expanded": "false", "aria-controls": form.id }, icon("pencil"), h("span", { text: "Modifica" }));
      const header = h("section", { className: "reception-patient-hero reception-patient-hero--detail" }, h("span", { className: "reception-avatar reception-avatar--xl", text: initials(patient) }), h("div", {}, h("h1", { text: fullName(patient) }), h("p", { text: [formatDate(patient.date_of_birth), age(patient.date_of_birth), maskFiscalCode(patient.fiscal_code)].filter(Boolean).join(" · ") })), statusBadge(patient.status || "ACTIVE"), patient.status === "ACTIVE" ? editButton : null);
      const contactCard = h("section", { className: "card reception-patient-card" }, sectionTitle("Contatti"), h("dl", { className: "reception-contact-list" }, h("div", {}, icon("mail"), h("dt", { text: "E-mail" }), h("dd", { text: patient.email || "Non disponibile" })), h("div", {}, icon("phone"), h("dt", { text: "Telefono" }), h("dd", { text: patient.phone || "Non disponibile" })), h("div", {}, icon("map-pin"), h("dt", { text: "Indirizzo" }), h("dd", { text: patient.address || "Non disponibile" }))));
      // C03-F24: one edit state, explicit exit, and the saved values are shown at once.
      const setEditing = (value) => {
        form.hidden = !value; contactCard.hidden = value; editButton.setAttribute("aria-expanded", String(value));
        form.querySelector(".reception-form-error")?.remove();
        if (value) form.querySelector("input:not([readonly])")?.focus(); else editButton.focus();
      };
      form.append(h("div", { className: "reception-form-actions" }, save, h("button", { className: "button button--secondary", type: "button", text: "Annulla", onClick: () => setEditing(false) })));
      form.hidden = true;
      editButton.onclick = () => setEditing(form.hidden);
      form.onsubmit = async (event) => {
        // C03 review R4: the previous attempt's outcome goes before validation (one alert per attempt).
        event.preventDefault(); form.querySelector(".reception-form-error")?.remove(); if (validationSummary(form)) return; setBusy(save, true);
        try {
          await reception.updatePatient(Object.fromEntries([...new FormData(form)].filter(([key]) => ["email", "phone", "address"].includes(key))));
          report("Contatti aggiornati", "I nuovi recapiti sono stati salvati.");
          await load();
        } catch (error) {
          // C03 FASE J (J-BUG-01): the outcome is prepended above the fields, so focus it (announced and scrolled into view).
          // C03 review R3: "Rivedi dati" reloads through the notice path, which says so and focuses the outcome.
          const failure = h("div", { className: "reception-form-error", tabindex: "-1" }, error.status === 412 ? staleDataAlert(() => { report("Dati aggiornati", "Sono mostrati i contatti attuali: ripeti la modifica se è ancora necessaria.", "warning"); load(); }) : alertBox(contactSaveFailure(error), "danger"));
          form.prepend(failure); failure.focus();
        } finally { if (save.isConnected) setBusy(save, false); }
      };
      // C03-F22/F23 / ADR-043 D4: the portal card follows portal_access (present only with patient.portal.invite).
      // C03 review R1: invite only an ACTIVE patient with an e-mail (server 404 / 409 otherwise); revoke does not depend on it.
      const view = portalAccessView(patient.portal_access, patient);
      const pendingInvitation = view?.revokeLabel === "Ritira invito";
      const portalActions = [];
      if (view?.canInvite) portalActions.push(h("button", { className: "button button--secondary", type: "button", onClick: async (event) => {
        const button = event.currentTarget; setBusy(button, true); portalCard.querySelector(".reception-portal-error")?.remove();
        try {
          const result = await portal.invite(id, "PATIENT_REQUESTED");
          const delivered = result.payload.data.delivery_succeeded;
          report(delivered ? "Invito inviato" : "Invito registrato", delivered ? "Il paziente riceverà le istruzioni per attivare l’accesso." : "La consegna non è riuscita: contatta l’assistenza.", delivered ? "success" : "warning");
          await load();
        } catch (error) {
          // 404/409: the patient or the link changed meanwhile; show the current state with the explanation.
          if (commandOutcome(error) !== "busy" && (error.status === 404 || error.status === 409)) { report("Invito non inviato", error.status === 409 ? (view) => portalConflictNotice("invite", view) : portalFailure(error, "invite"), "danger"); await load(); }
          else portalCard.append(h("div", { className: "reception-portal-error" }, alertBox(portalFailure(error, "invite"), "danger")));
        }
        finally { if (button.isConnected) setBusy(button, false); }
      } }, icon("mail"), h("span", { text: view.label === "Invito inviato" ? "Reinvia invito" : "Invia invito" })));
      // C04.2 F34 / ADR-046: relink the patient's own previous account, only after the identity check at the desk; the token
      // goes to the registered e-mail and the patient sets a new password, then signs in again.
      if (view?.canRelink) portalActions.push(h("button", { className: "button button--secondary", type: "button", onClick: () => confirmationDialog({
        title: "Ricollegare l’account precedente?",
        message: "Il paziente riceverà all’indirizzo e-mail registrato un link per scegliere una nuova password. Potrà poi accedere di nuovo con il suo account precedente; le sessioni e i link di prima restano non validi.",
        acknowledgeLabel: "Ho verificato l’identità del paziente con un documento di riconoscimento.",
        confirmLabel: view.relinkLabel, errorMessage: (error) => portalFailure(error, "relink"),
        onConfirm: async () => {
          let result;
          try { result = await portal.relink(id, "IDENTITY_VERIFIED_AT_DESK"); }
          catch (error) {
            // 404/409: the patient or the link changed meanwhile; close, show the current state with the explanation.
            if (commandOutcome(error) === "busy") throw error;   // Q05: nothing changed, the dialog says so and stays
            if (error.status === 404 || error.status === 409) { report("Ricollegamento non avviato", error.status === 409 ? (view) => portalConflictNotice("relink", view) : portalFailure(error, "relink"), "danger"); await load(); return; }
            throw error;
          }
          const delivered = result.payload.data.delivery_succeeded;
          report(delivered ? "Ricollegamento avviato" : "Ricollegamento registrato", delivered ? "Il paziente riceverà le istruzioni all’indirizzo e-mail registrato." : "La consegna non è riuscita: contatta l’assistenza.", delivered ? "success" : "warning");
          await load();
        },
      }) }, icon("rotate-ccw"), h("span", { text: view.relinkLabel })));
      if (view?.canRevoke) portalActions.push(h("button", { className: "button button--danger", type: "button", onClick: () => confirmationDialog({
        title: pendingInvitation ? "Ritirare l’invito al portale?" : "Revocare l’accesso al portale?",
        message: pendingInvitation ? "Il link dell’invito non potrà più essere usato. Potrai inviarne uno nuovo in seguito." : "Il paziente non potrà più accedere finché non riceverà un nuovo invito.",
        confirmLabel: view.revokeLabel, danger: true, errorMessage: (error) => portalFailure(error, "revoke"),
        onConfirm: async () => {
          try { await portal.revoke(id, "PATIENT_REQUESTED"); }
          catch (error) {
            // C04.2 L36 row 4: 404/409, the access changed meanwhile; close, show the current state with the explanation.
            if (commandOutcome(error) === "busy") throw error;   // Q05: nothing changed, the dialog says so and stays
            if (error.status === 404 || error.status === 409) { report("Revoca non eseguita", portalFailure(error, "revoke"), "danger"); await load(); return; }
            throw error;
          }
          report(pendingInvitation ? "Invito ritirato" : "Accesso revocato", pendingInvitation ? "Il link dell’invito non è più valido." : "Il paziente non può più accedere al portale.");
          await load();
        },
      }) }, icon("trash"), h("span", { text: view.revokeLabel })));
      const portalCard = h("section", { className: "card reception-portal-card" },
        h("div", { className: "reception-section-title" }, h("h2", { text: "Accesso portale" }), view ? h("span", { className: `badge${view.tone ? ` badge--${view.tone}` : ""}`, text: view.label }) : null),
        h("p", { className: "muted", text: view?.detail || (view ? "Il paziente può accedere al Portale Salus quando il collegamento account è attivo." : "Lo stato dell’accesso al portale non è disponibile per il tuo profilo.") }),
        view?.inviteBlocked ? h("p", { className: "reception-inline-info" }, icon("info"), h("span", { text: view.inviteBlocked })) : null,
        portalActions.length ? h("div", { className: "reception-form-actions" }, ...portalActions) : null);
      const upcoming = appointments.filter((row) => row.status === "BOOKED").slice(0, 2); const recent = appointments.filter((row) => row.status !== "BOOKED").slice(0, 2);
      const appointmentList = (title, rows) => h("section", { className: "card reception-patient-visits" }, sectionTitle(title, h("a", { href: title === "Prossime visite" ? "/app/reception/book" : "/app/reception/agenda", "data-route": true }, h("span", { text: title === "Prossime visite" ? "Nuova prenotazione" : "Vedi tutte" }), icon("arrow-right"))), rows.length ? h("div", { className: "reception-mini-visits" }, ...rows.map((row) => { const practitioner = catalog.practitioners?.find((item) => item.public_id === row.practitioner_public_id); return h("a", { href: `/app/reception/appointments/${row.public_id}`, "data-route": true }, h("span", { className: "reception-mini-visits__date" }, icon("calendar-days"), h("span", {}, h("strong", { text: appointmentDate(row.starts_at) }), h("small", { text: appointmentTime(row.starts_at) }))), h("span", { className: "reception-mini-visits__service" }, h("span", {}, h("strong", { text: row.service_name }), practitioner ? h("small", { text: `${practitioner.first_name} ${practitioner.last_name}` }) : null), statusBadge(receptionStatusCode(row))), h("span", { className: "button button--secondary button--compact", text: "Apri" })); })) : h("p", { className: "muted", text: "Nessuna visita disponibile." }));
      const consentItem = (item) => h("li", {}, h("div", { className: "reception-consent-list__head" }, h("strong", { text: item.purpose }), h("span", { className: `badge badge--${item.tone}`, text: item.decision })), h("small", { text: item.meta }));
      // C04 PD-11: server-side pages of the consent history inside the same disclosure (no hard limit)
      const consentHistory = (first) => {
        const block = h("div", { className: "reception-consent-history__page", "aria-live": "polite" });
        const render = (view) => {
          const go = async (target) => {
            block.setAttribute("aria-busy", "true");
            try { render(consentView(await api.getPatientConsents(id, target))); }
            catch { block.replaceChildren(h("p", { className: "muted", text: "Non è stato possibile caricare lo storico. Riprova." }), nav(view)); }
            finally { block.removeAttribute("aria-busy"); }
          };
          const nav = (current) => pagination({ page: current.page, hasNext: current.hasNext, onPrevious: () => go(current.page - 1), onNext: () => go(current.page + 1) });
          const controls = view.hasPrevious || view.hasNext ? nav(view) : null;
          controls?.setAttribute("aria-label", "Pagine dello storico dei consensi");
          block.replaceChildren(h("ul", { className: "reception-consent-list" }, ...view.history.map(consentItem)),
            view.historyNote ? h("p", { className: "muted", text: view.historyNote }) : null, controls);
        };
        render(first);
        return h("details", { className: "reception-consent-history" }, h("summary", { text: `Storico delle registrazioni (${first.total})` }), block);
      };
      const consentCard = h("section", { className: "card reception-consent-card" }, sectionTitle("Consensi"),
        !consents ? h("div", { className: "reception-consent-placeholder" }, icon("file-text"), h("div", {}, h("strong", { text: "Consensi non disponibili" }), h("p", { text: consentsFailed ? "Non è stato possibile caricare i consensi. Ricarica la pagina per riprovare." : "I consensi non sono consultabili con il tuo profilo." })))
          : consents.current.length ? h("ul", { className: "reception-consent-list", "aria-label": "Stato attuale dei consensi" }, ...consents.current.map(consentItem))
            : h("p", { className: "muted", text: "Nessun consenso registrato per questo paziente." }),
        consents?.history.length ? consentHistory(consents) : null,
        consents ? h("p", { className: "muted reception-consent-note", text: "Sola consultazione: la registrazione dei consensi non è disponibile in quest’area." }) : null);
      const limit = h("section", { className: "reception-inline-info reception-inline-info--strong" }, icon("info"), h("div", {}, h("strong", { text: "Accesso limitato" }), h("p", { text: "Come addetto alla reception puoi gestire solo le informazioni amministrative del paziente. I contenuti clinici non sono disponibili in questa area." })));
      body.replaceChildren(...[noticeNode, header, h("div", { className: "reception-two-column reception-patient-detail-grid" }, h("div", { className: "stack" }, contactCard, form, appointmentList("Prossime visite", upcoming), appointmentList("Visite recenti", recent)), h("aside", { className: "stack" }, portalCard, consentCard, limit))].filter(Boolean));
      if (noticeNode) focusNotice(noticeNode);
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}
