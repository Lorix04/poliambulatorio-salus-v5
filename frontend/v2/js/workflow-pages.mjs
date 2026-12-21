import {
  alertBox, confirmationDialog, emptyState, formatDate, h, loadingState, mountDialog,
  pageHeader, pagination, serviceError, setBusy, statusBadge, summaryList, validationSummary,
} from "./components.mjs";
import { collectAllPages, normalizePage } from "./pagination-state.mjs";
import { icon } from "./icons.mjs";
import { datePicker, monthTitle, stripDayLabel } from "./date-picker.mjs";
import { filterReports, groupByMonth, reportPeriodField } from "./report-period.mjs";
import { patientChangeSheet, visitDateBox, visitFacts } from "./patient-change-sheet.mjs";
import { NOTIFICATIONS_CHANGED, notificationTarget } from "./audit-notifications.mjs";
import { appointmentFacts, iconFacts, patientCatalog, reportServiceLabel, reportTitle } from "./patient-pages.mjs";
import { appointmentStatusCode, reportStatusText } from "./clinical-projections.mjs";
import { describeSlotAlternatives, patientAppointmentError } from "./scheduling-appointments.mjs";
import { ACCESS_LOG_FILTERS, accessCountText, accessRowView, consentRowView, PURPOSE_NOTE } from "./patient-privacy-logic.mjs";
import { appointmentTabs, changedSince, patientChangeWindow, PATIENT_STALE_TEXT, PATIENT_WINDOW_LIMITS, uniquePatientSlots } from "./patient-logic.mjs";
import { AFTER_START_RESCHEDULE_REASONS, RECTIFICATION_REASONS, administrativeTimeline, agendaTitle, bookingFailure, closureState, commandDialogFailure, commandSettles, homonymMatches, isVisitDay, lastCheckInAt, maskFiscalCode, patientChoiceFacts, receptionStatusCode, rectificationFailure, staffPatientIdentity, startedAlready, visitDayHint } from "./reception-logic.mjs";

const PAGE_SIZE = 25;
const ROME_TZ = "Europe/Rome";
const romeDayFormat = new Intl.DateTimeFormat("en-GB", { timeZone: ROME_TZ, year: "numeric", month: "2-digit", day: "2-digit" });
function dayInRome(value = new Date()) {
  const parts = Object.fromEntries(romeDayFormat.formatToParts(value).map(({ type, value }) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}
const todayInRome = () => dayInRome();
function addCivilDays(day, count) {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}
const dateTime = (value) => formatDate(value, { dateStyle: "medium", timeStyle: "short", timeZone: ROME_TZ });
const appointmentLongParts = (value) => {
  const date = new Date(value);
  const label = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ }).format(date);
  return { date: label ? label[0].toLocaleUpperCase("it-IT") + label.slice(1) : label, time: new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(date) };
};
const normalizeAgendaSearch = (value) => value.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase("it-IT").trim();
const money = (amount, currency = "EUR") => { if (amount === null || amount === undefined) return "Non indicato"; const value = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(amount)); return currency === "EUR" ? `€ ${value}` : `${value} ${currency}`; };
const main = (className, title, intro, actions = []) => h("main", { className, id: "main-content", tabindex: "-1" }, pageHeader(title, intro, actions));
const routeButton = (href, label, secondary = false) => h("a", { className: `button${secondary ? " button--secondary" : ""}`, href, "data-route": true, text: label });

function appointmentTable(items, prefix = "/app/reception") {
  if (!items.length) return emptyState("Nessuna visita", "Non risultano appuntamenti per i criteri selezionati.", routeButton(`${prefix}/book`, "Nuova prenotazione"));
  const table = h("table", { className: "data-table data-table--responsive" },
    h("thead", {}, h("tr", {}, ...["Quando", "Prestazione", "Stato", "Azioni"].map((label) => h("th", { scope: "col", text: label })))), h("tbody"));
  for (const row of items) table.lastChild.append(h("tr", {},
    h("td", { "data-label": "Quando", text: dateTime(row.starts_at) }),
    h("td", { "data-label": "Prestazione", text: row.service_name }),
    h("td", { "data-label": "Stato" }, statusBadge(appointmentStatusCode(row))),
    h("td", { "data-label": "Azioni" }, h("a", { href: `${prefix}/appointments/${row.public_id}`, "data-route": true, text: "Apri" }))));
  return h("div", { className: "table-wrap" }, table);
}

function pageControls(page, load) {
  return pagination({ page: page.page, hasNext: page.hasNext, onPrevious: () => load(page.page - 1), onNext: () => load(page.page + 1) });
}

function receptionAgendaLoading() {
  const columns = ["Ora", "Paziente", "Prestazione", "Professionista", "Stanza", "Stato", "Azioni"];
  return h("section", { className: "card reception-agenda-loading-table", role: "status", "aria-busy": "true", "aria-label": "Caricamento agenda" },
    h("table", { className: "data-table" },
      h("thead", {}, h("tr", {}, ...columns.map(label => h("th", { scope: "col", text: label })))),
      h("tbody", {}, ...Array.from({ length: 6 }, () => h("tr", {}, ...columns.map(() => h("td", {}, h("span", { className: "skeleton skeleton--cell", "aria-hidden": "true" }))))))));
}

export function receptionAgenda({ reception, api, store, session, signal }) {
  const node = main("page-main reception-page reception-agenda-page", "Agenda", "", [routeButton("/app/reception/book", "Nuova prenotazione")]);
  const header = node.querySelector(".page-header");
  // Keep the established desktop title; mobile presents the more descriptive design copy.
  const mobileTitle = h("span", { className: "reception-mobile-title" });
  header?.querySelector("h1")?.append(mobileTitle);
  const bookingLink = header?.querySelector('a[href="/app/reception/book"]');
  if (bookingLink) {
    bookingLink.setAttribute("aria-label", "Nuova prenotazione");
    bookingLink.replaceChildren(
      h("span", { className: "reception-booking-label--desktop", text: "Nuova prenotazione" }),
      h("span", { className: "reception-booking-label--mobile" }, icon("plus"), "Nuova prenotazione")
    );
  }
  const agendaDay = new URLSearchParams(document.location.search).get("data");
  const dateInput = h("input", { id: "agenda-date", name: "date", type: "date", required: true,
    value: /^\d{4}-\d{2}-\d{2}$/.test(agendaDay) ? agendaDay : todayInRome(), className: "reception-date-control__input" });
  if (!dateInput.value) dateInput.value = todayInRome();
  const rememberDay = () => {
    const url = new URL(document.location.href);
    url.searchParams.set("data", dateInput.value);
    history.replaceState(history.state, "", url);
  };
  const dateText = h("strong", { className: "reception-date-control__text" });
  dateInput.setAttribute("aria-label", "Seleziona la data dell’agenda");
  const refreshDateText = () => {
    // Noon UTC always maps to the selected civil date in Europe/Rome, including DST changes.
    const date = new Date(`${dateInput.value}T12:00:00Z`);
    const text = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ }).format(date);
    // The native date input stays keyboard-accessible; mobile gets a truly shorter label.
    const compact = new Intl.DateTimeFormat("it-IT", { day: "numeric", month: "short", year: "numeric", timeZone: ROME_TZ }).format(date);
    const full = text ? text[0].toUpperCase("it-IT") + text.slice(1) : dateInput.value;
    dateText.textContent = window.matchMedia("(max-width: 56.25rem)").matches ? compact : full;
    dateText.title = full;
    // C03-F06: the heading follows the selected day. C04.1 F48: the tab title stays the static «Agenda · Salus».
    const title = agendaTitle(dateInput.value, todayInRome());
    mobileTitle.textContent = title.slice("Agenda".length);
  };
  refreshDateText();
  const compactDates = window.matchMedia("(max-width: 56.25rem)");
  compactDates.addEventListener("change", refreshDateText, { signal });
  const form = h("form", { className: "reception-agenda-toolbar" },
    h("button", { className: "icon-button reception-day-button", type: "button", "aria-label": "Giorno precedente", onClick: () => shiftDate(-1) }, icon("arrow-left")),
    h("label", { className: "reception-date-control", for: "agenda-date" }, icon("calendar-days"), dateText, dateInput),
    h("button", { className: "icon-button reception-day-button reception-next-day", type: "button", "aria-label": "Giorno successivo", onClick: () => shiftDate(1) }, icon("arrow-right")),
    h("button", { className: "button button--secondary button--compact reception-today-button", type: "button", text: "Oggi", onClick: () => { dateInput.value = todayInRome(); rememberDay(); refreshDateText(); load(); } })
  );
  const searchInput = h("input", {
    id: "agenda-search", type: "search", placeholder: "Nome o visita",
    "aria-describedby": "agenda-search-scope", disabled: true,
  });
  const tools = h("div", { className: "reception-agenda-find" },
    h("label", { className: "reception-agenda-search-label", for: searchInput.id, text: "Cerca appuntamenti" }),
    h("div", { className: "reception-agenda-search" }, icon("search"), searchInput),
    h("small", { id: "agenda-search-scope", className: "reception-agenda-search-scope",
      text: "Solo gli appuntamenti autorizzati della giornata." }));
  header?.after(h("div", { className: "reception-agenda-controls" }, form, tools));
  const filters = h("form", { className: "reception-filter-grid", "aria-label": "Filtri agenda" });
  // Keep the actual filter positions visible while the catalog request is pending.
  // Disabled skeleton choices are replaced by real options before interaction is enabled.
  const placeholderFilters = () => {
    if (filters.childElementCount) return;
    filters.dataset.placeholder = "true";
    for (const label of ["Sede", "Professionista", "Prestazione", "Stato"]) {
      filters.append(h("label", { className: "field reception-filter" },
        h("span", { className: "reception-filter__label", text: label }),
        h("select", { disabled: true, "aria-label": `${label}, caricamento` }, h("option", { text: "Caricamento…" }))));
    }
  };
  placeholderFilters();
  const results = h("section", { className: "reception-agenda-results", "aria-live": "polite" });
  let filterDialog = null;
  const filterCount = h("span", { className: "reception-filter-count", "aria-hidden": "true", hidden: true });
  const mobileAgenda = window.matchMedia("(max-width:56.25rem)");
  const openFilters = () => {
    if (filterDialog?.isConnected) return;
    const title = h("h2", { id: "reception-agenda-filter-title", text: "Filtri agenda" });
    const dialog = h("dialog", {
      className: "dialog reception-filter-sheet", id: "reception-agenda-filter-sheet", "aria-labelledby": title.id,
    }, h("div", { className: "dialog__header" }, title,
      h("button", { className: "icon-button", type: "button", "aria-label": "Chiudi filtri",
        onClick: () => dialog.close() }, icon("x"))),
      h("div", { className: "dialog__body" }, filters),
      h("div", { className: "dialog__actions" }, h("button", {
        className: "button", type: "button", text: "Mostra appuntamenti", onClick: () => dialog.close(),
      }))
    );
    filters.classList.remove("is-collapsed");
    mobileFilterToggle.setAttribute("aria-expanded", "true");
    filterDialog = dialog;
    dialog.addEventListener("close", () => {
      filters.classList.add("is-collapsed");
      results.before(filters);
      mobileFilterToggle.setAttribute("aria-expanded", "false");
      filterDialog = null;
    }, { once: true });
    mountDialog(dialog, mobileFilterToggle);
  };
  const mobileFilterToggle = h("button", {
    className: "button button--secondary reception-mobile-filter-toggle", type: "button",
    "aria-label": "Filtra appuntamenti", "aria-expanded": "false", "aria-haspopup": "dialog",
    "aria-controls": "reception-agenda-filters",
    onClick: openFilters,
  }, icon("settings"), h("span", { text: "Filtra" }));
  mobileAgenda.addEventListener("change", () => { if (!mobileAgenda.matches) filterDialog?.close(); }, { signal });
  tools.append(h("div", { className: "reception-filter-trigger" }, mobileFilterToggle, filterCount));
  filters.id = "reception-agenda-filters";
  filters.classList.add("is-collapsed");
  node.append(filters, results);
  let generation = 0;
  let cached = [];
  let scopeMismatch = false;
  // AppointmentService/Identity authorize the request server-side. This is a
  // defensive UI invalidation on *observed* session/capability changes only.
  const currentContext = () => typeof store?.snapshot === "function" ? store.snapshot().session : session ?? null;
  const contextSignature = (value) => JSON.stringify(value ? [value.user_public_id, value.account_context, value.active_role, value.organization_public_id] : null);
  const canManage = (value) => Array.isArray(value?.capabilities) && value.capabilities.includes("appointment.manage");
  let contextAtMount = contextSignature(currentContext());
  let hadExplicitManage = canManage(currentContext());
  let accessInvalidated = false;
  const clearSensitiveRows = () => {
    accessInvalidated = true; // Require a fresh, authorized route mount to resume.
    cached = [];
    scopeMismatch = false;
    generation += 1; // Invalidates every outstanding catalog/agenda completion.
    // Remove stale staff/location option labels as well as patient rows.
    filters.querySelectorAll("select").forEach((control) => {
      control.replaceChildren(h("option", { value: "", text: "Accesso non disponibile" }));
      control.disabled = true;
    });
    filters.querySelectorAll("button").forEach((control) => { control.disabled = true; });
    dateInput.disabled = true;
    searchInput.value = "";
    searchInput.disabled = true;
    mobileFilterToggle.disabled = true;
    form.querySelectorAll("button").forEach((control) => { control.disabled = true; });
    if (filterDialog?.open) filterDialog.close();
    filterCount.hidden = true;
    mobileFilterToggle.removeAttribute("aria-description");
    results.replaceChildren(alertBox("Il contesto di accesso è cambiato. Ricarica l’area autorizzata.", "warning"));
  };
  if (store?.subscribe) {
    const unsubscribe = store.subscribe((snapshot) => {
      const next = snapshot.session;
      const nextSignature = contextSignature(next);
      // An explicitly reduced capability list is a revocation. If a complete
      // list disappears after a grant, fail closed rather than infer permission.
      const revoked = (Array.isArray(next?.capabilities) && !canManage(next)) ||
        (hadExplicitManage && !Array.isArray(next?.capabilities));
      if (canManage(next)) hadExplicitManage = true;
      if (nextSignature !== contextAtMount || revoked) {
        contextAtMount = nextSignature;
        clearSensitiveRows();
      }
    });
    signal?.addEventListener("abort", unsubscribe, { once: true });
  }
  signal?.addEventListener("abort", clearSensitiveRows, { once: true });
  const stillCurrent = (id, key) => !accessInvalidated && id === generation && !signal?.aborted && key === contextSignature(currentContext());
  const agendaRows = (day) => reception.todayAgenda ? reception.todayAgenda(day) : reception.todayAppointments(day);
  const reconcile = (rows, fresh) => {
    // A mismatch means two server projections disagree. Fail closed, rather than
    // silently treating catalogue filtering as a security control.
    const known = new Set(fresh.locations.map((location) => String(location.public_id)));
    // A successfully loaded, empty catalog is NOT a failed catalog. If the
    // authorized agenda still contains site-bound rows, conceal the mismatch.
    // Conversely, empty catalog + empty agenda is an ordinary empty state.
    scopeMismatch = rows.some((row) => !row.location_public_id || !known.has(String(row.location_public_id)));
    return scopeMismatch ? [] : rows;
  };
  let catalog = { services: [], locations: [], practitioners: [], rooms: [] };
  let catalogUnavailable = false;
  // Hold only the user's last choice, never unauthorized/stale catalog options.
  // On restoration retain a choice only if the NEW authorized catalog contains it.
  const desiredSelections = { location: "", service: "", practitioner: "" };
  const shiftDate = (delta) => { const date = new Date(`${dateInput.value}T12:00:00Z`); date.setUTCDate(date.getUTCDate() + delta); dateInput.value = date.toISOString().slice(0, 10); rememberDay(); refreshDateText(); load(); };
  const selectField = (id, label, items, valueKey, labeler) => h("label", { className: "field reception-filter", for: id }, h("span", { className: "reception-filter__label" }, icon(id.includes("practitioner") ? "user-round" : id.includes("service") ? "activity" : id.includes("status") ? "circle" : "map-pin"), h("span", { text: label })), h("select", { id, name: id, disabled: catalogUnavailable, "aria-label": catalogUnavailable ? `${label}: catalogo non disponibile` : label },
    h("option", { value: "", text: catalogUnavailable ? "Non disponibile" : label === "Prestazione" ? "Tutte" : "Tutti" }),
    ...(!catalogUnavailable ? items.map((item) => h("option", { value: item[valueKey], text: labeler(item) })) : [])));
  // Replace options on EACH successful catalog load, not just when filters are absent.
  // Change is delegated once to the persistent form (no duplicate listeners on retry).
  const rebuildFilters = () => {
    const previousStatus = filters.elements.status?.value || "";
    for (const id of Object.keys(desiredSelections)) {
      const selected = filters.elements[id];
      if (selected && !selected.disabled) desiredSelections[id] = selected.value;
    }
    const specs = [
      ["location", "Sede", catalog.locations, (item) => item.name],
      ["practitioner", "Professionista", catalog.practitioners, (item) => `${item.first_name} ${item.last_name}`],
      ["service", "Prestazione", catalog.services, (item) => item.name],
    ];
    filters.replaceChildren(
      ...specs.map(([id, label, items, labeler]) => selectField(id, label, items, "public_id", labeler)),
      h("label", { className: "field reception-filter", for: "status" }, h("span", { className: "reception-filter__label" }, icon("circle"), h("span", { text: "Stato" })), h("select", { id: "status", name: "status", "aria-label": "Stato" }, h("option", { value: "", text: "Tutti" }), ...[["BOOKED","Prenotata"],["CHECKED_IN","Check-in"],["FULFILLED","Completata"],["NO_SHOW","No-show"],["CANCELLED","Annullata"]].map(([value,label]) => h("option", { value, text: label })))),
      h("button", { className: "button button--quiet reception-reset-filter", type: "button", onClick: () => { desiredSelections.location = desiredSelections.service = desiredSelections.practitioner = ""; filters.reset(); render(); } }, icon("rotate-ccw"), h("span", { text: "Azzera filtri" }))
    );
    delete filters.dataset.placeholder;
    for (const id of Object.keys(desiredSelections)) {
      const control = filters.elements[id];
      if (!catalogUnavailable) {
        const exists = [...control.options].some((opt) => opt.value === desiredSelections[id]);
        if (!exists) desiredSelections[id] = "";
        control.value = desiredSelections[id];
      }
    }
    filters.elements.status.value = previousStatus;
  };
  filters.addEventListener("change", (event) => {
    if (Object.hasOwn(desiredSelections, event.target.name) && !event.target.disabled) {
      desiredSelections[event.target.name] = event.target.value;
    }
    render();
  });
  const render = () => {
    const location = filters.elements.location?.value || ""; const service = filters.elements.service?.value || ""; const practitioner = filters.elements.practitioner?.value || ""; const status = filters.elements.status?.value || "";
    const query = normalizeAgendaSearch(searchInput.value);
    const activeFilters = [location, service, practitioner, status].filter(Boolean).length;
    filterCount.hidden = !activeFilters;
    filterCount.textContent = String(activeFilters);
    if (activeFilters) mobileFilterToggle.setAttribute("aria-description", `${activeFilters} ${activeFilters === 1 ? "filtro attivo" : "filtri attivi"}`);
    else mobileFilterToggle.removeAttribute("aria-description");
    const rows = cached.filter((row) => (!location || row.location_public_id === location)
      && (!service || row.service_public_id === service) && (!practitioner || row.practitioner_public_id === practitioner)
      && (!status || row.status === status)
      && (!query || [fullReceptionName(row.patient), row.service_name || ""].some((value) => normalizeAgendaSearch(value).includes(query))));
    const canCheckIn = store?.hasCapability?.("appointment.check_in") ?? false;
    const now = new Date();
    const table = rows.length
      ? receptionAgendaTable(rows, catalog, canCheckIn, now)
      : emptyState("Nessun appuntamento", query ? "Prova un altro nome o una prestazione." : "Non risultano visite per i filtri selezionati.");
    const upcomingIndex = dateInput.value === dayInRome(now)
      ? rows.findIndex((row) => row.status === "BOOKED" && Date.parse(row.starts_at) >= now.getTime())
      : -1;
    const jumpToUpcoming = upcomingIndex > 0 ? h("button", {
      className: "button button--quiet reception-next-appointment", type: "button",
      text: `Prossimo · ${appointmentLongParts(rows[upcomingIndex].starts_at).time}`,
      "aria-description": "Vai all’appuntamento nella lista",
      onClick: () => {
        // Use the row from the current, authorized and filtered result.
        const link = table.querySelectorAll(".reception-row-actions a")[upcomingIndex];
        link.focus({ preventScroll: true });
        link.scrollIntoView({ block: "center" });
      },
    }) : null;
    const late = rows.filter((row) => row.late); const noShow = rows.filter((row) => row.status === "NO_SHOW");
    const toClose = rows.filter((row) => closureState(row) === "to-close");
    const rail = h("aside", { className: "reception-agenda-rail", dataset: { hasNotices: String(Boolean(late.length || noShow.length || toClose.length)) } },
      h("section", { className: "card reception-highlight-card" }, h("h2", { text: "In evidenza" }),
        // C03.1 S6: the highlight links to the closure queue.
        toClose.length ? h("a", { className: "reception-highlight reception-highlight--link", href: "/app/reception/closures", "data-route": true }, h("span", { className: "reception-highlight__icon reception-highlight__icon--warning" }, icon("file-text")), h("div", {}, h("strong", { text: toClose.length === 1 ? "1 visita da chiudere" : `${toClose.length} visite da chiudere` }), h("p", { text: "Accesso clinico invalidato dal medico: apri la coda delle chiusure." }))) : null,
        late.length ? h("div", { className: "reception-highlight" }, h("span", { className: "reception-highlight__icon reception-highlight__icon--warning" }, icon("clock")), h("div", {}, h("strong", { text: late.length === 1 ? "1 paziente arrivato in ritardo" : `${late.length} pazienti arrivati in ritardo` }), h("p", { text: late[0].patient ? fullReceptionName(late[0].patient) : "Verifica il dettaglio appuntamento" }))) : null,
        noShow.length ? h("div", { className: "reception-highlight" }, h("span", { className: "reception-highlight__icon reception-highlight__icon--danger" }, icon("x")), h("div", {}, h("strong", { text: noShow.length === 1 ? "1 assenza registrata" : `${noShow.length} assenze registrate` }), h("p", { text: noShow[0].patient ? fullReceptionName(noShow[0].patient) : "Assenza registrata" }))) : null,
        !late.length && !noShow.length && !toClose.length ? h("p", { className: "muted", text: "Nessuna criticità amministrativa nella selezione corrente." }) : null),
    );
    if (catalogUnavailable) {
      results.replaceChildren(h("div", { className: "reception-catalog-warning", role: "status" },
        alertBox("Appuntamenti disponibili, ma i filtri di sede, prestazione e professionista non sono aggiornati.", "warning"),
        h("button", { type: "button", className: "button button--secondary button--compact", text: "Riprova cataloghi", onClick: () => retryCatalogs() })
      ));
    }
    const warning = catalogUnavailable ? results.firstChild : null;
    results.replaceChildren(h("div", { className: "reception-agenda-layout" },
      h("section", { className: "card reception-agenda-table-card" },
        h("div", { className: "reception-section-title" },
          h("h2", { text: "Appuntamenti della giornata" }),
          h("div", { className: "reception-agenda-overview" },
            h("span", { className: "muted", text: `${rows.length} ${rows.length === 1 ? "appuntamento" : "appuntamenti"}${late.length ? ` · ${late.length} ${late.length === 1 ? "arrivato" : "arrivati"} in ritardo` : ""}` }),
            jumpToUpcoming)),
        table),
      rail));
    if (warning) results.prepend(warning);
    if (scopeMismatch && !catalogUnavailable) results.prepend(h("div", { className: "reception-scope-warning", role: "alert" }, alertBox("Le sedi e gli appuntamenti restituiti dal server non sono coerenti. I dati sono stati nascosti per sicurezza; aggiorna la pagina o contatta l’amministratore.", "warning")));
  };
  searchInput.addEventListener("input", render);
  const retryCatalogs = async () => {
    if (accessInvalidated) return;
    const current = ++generation;
    const context = contextSignature(currentContext());
    const day = dateInput.value;
    const button = results.querySelector(".reception-catalog-warning button");
    if (button) { button.disabled = true; button.textContent = "Aggiornamento cataloghi…"; }
    let catalogRecovered = false;
    try {
      const fresh = await allCatalog(api);
      catalogRecovered = true;
      if (!stillCurrent(current, context) || day !== dateInput.value) return;
      // A restored catalog may reflect a narrowed scope. Do not display the old
      // projection while asking the authorized endpoint to revalidate every row.
      cached = [];
      scopeMismatch = false;
      searchInput.disabled = true;
      results.replaceChildren(receptionAgendaLoading());
      const authorizedRows = await agendaRows(day);
      if (!stillCurrent(current, context) || day !== dateInput.value) return;
      catalog = fresh;
      catalogUnavailable = false;
      cached = reconcile(authorizedRows, fresh);
    } catch (error) {
      if (!stillCurrent(current, context) || day !== dateInput.value) return;
      if (error?.status === 401 || error?.status === 403) {
        cached = [];
        scopeMismatch = false;
        results.replaceChildren(serviceError(error, load));
        return;
      }
      // Retain the previously served agenda only for a temporary *catalog*
      // error. Once revalidation begins, a failed agenda request must fail closed.
      if (!catalogRecovered) {
        catalog = { services: [], locations: [], practitioners: [], rooms: [] };
        catalogUnavailable = true;
      } else {
        cached = [];
        results.replaceChildren(serviceError(error, load));
        return;
      }
    }
    rebuildFilters();
    searchInput.disabled = false;
    render();
  };
  const load = async () => {
    if (accessInvalidated) return;
    const current = ++generation;
    const context = contextSignature(currentContext());
    const day = dateInput.value;
    if (!filters.childElementCount) placeholderFilters();
    // Old-day and old-context appointments must not survive a new load/error.
    cached = [];
    scopeMismatch = false;
    searchInput.disabled = true;
    results.replaceChildren(receptionAgendaLoading());
    try {
      const [agendaResult, catalogResult] = await Promise.allSettled([
        agendaRows(day), allCatalog(api),
      ]);
      if (!stillCurrent(current, context) || day !== dateInput.value) return;
      if (agendaResult.status === "rejected") throw agendaResult.reason;
      if (catalogResult.status === "rejected" && [401, 403].includes(catalogResult.reason?.status)) throw catalogResult.reason;
      catalogUnavailable = catalogResult.status === "rejected";
      catalog = catalogUnavailable ? { services: [], locations: [], practitioners: [], rooms: [] } : catalogResult.value;
      // The backend endpoint is the authority for site/tenant authorization.
      // A disagreeing catalog is a reason to conceal rows, never to grant access.
      cached = catalogUnavailable ? agendaResult.value : reconcile(agendaResult.value, catalog);
      rebuildFilters();
      searchInput.disabled = false;
      render();
    } catch (error) {
      if (stillCurrent(current, context)) {
        cached = [];
        scopeMismatch = false;
        if (filters.dataset.placeholder === "true") {
          filters.replaceChildren(); delete filters.dataset.placeholder;
        }
        results.replaceChildren(serviceError(error, load));
      }
    }
  };
  dateInput.addEventListener("change", () => { if (dateInput.value) { rememberDay(); refreshDateText(); load(); } });
  if (Array.isArray(currentContext()?.capabilities) && !canManage(currentContext())) clearSensitiveRows();
  else load();
  return node;
}

function fullReceptionName(patient) { return [patient?.first_name, patient?.last_name].filter(Boolean).join(" ") || "Paziente"; }
function receptionAge(dob) { if (!dob) return null; const b = new Date(`${dob}T12:00:00`), n = new Date(); let y = n.getFullYear()-b.getFullYear(); if (n.getMonth()<b.getMonth() || (n.getMonth()===b.getMonth() && n.getDate()<b.getDate())) y-=1; return y > 0 ? `${y} anni` : null; }
function receptionAgendaTable(rows, catalog, canCheckIn, now = Date.now()) {
  const table = h("table", { className: "reception-table reception-table--agenda" }, h("thead", {}, h("tr", {}, ...["Ora", "Paziente", "Prestazione", "Professionista", "Stanza", "Stato", "Azioni"].map((label) => h("th", { scope: "col", text: label })))), h("tbody"));
  for (const row of rows) {
    const patient = row.patient;
    const practitioner = catalog.practitioners.find((item) => item.public_id === row.practitioner_public_id);
    const roomLabel = row.room_name || row.room_label || (row.room_public_id ? "Ambulatorio assegnato" : "—");
    const siteName = catalog.locations.find((location) => location.public_id === row.location_public_id)?.name;
    const nextAction = appointmentActions(row, { actor: "RECEPTION", canManage: false, canCheckIn, now }).includes("check-in") ? "Check-in" : "Apri";
    table.tBodies[0].append(h("tr", { className: row.late ? "reception-table__late" : "" },
      h("td", { "data-label": "Ora" }, h("strong", { text: new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(new Date(row.starts_at)) })),
      h("td", { "data-label": "Paziente" }, h("div", { className: "reception-person reception-person--compact" }, h("span", { className: "reception-avatar", text: patient ? `${patient.first_name?.[0] || ""}${patient.last_name?.[0] || ""}`.toUpperCase() : "PA" }), h("span", { className: "reception-person__copy" }, h("strong", { text: fullReceptionName(patient) }), patient?.date_of_birth ? h("small", { text: [formatDate(patient.date_of_birth), patient.date_of_birth ? receptionAge(patient.date_of_birth) : null].filter(Boolean).join(" · ") }) : null))),
      h("td", { "data-label": "Prestazione" }, h("span", { className: "reception-cell-stack" },
        h("strong", { text: row.service_name }), siteName ? h("small", { text: siteName }) : null,
        // C03.1 U4: shown only where the Stanza column folds (intermediate desktop widths), so the room stays readable.
        roomLabel !== "—" ? h("small", { className: "reception-room-inline", text: roomLabel }) : null)),
      h("td", { "data-label": "Professionista" }, h("span", { className: "reception-cell-stack" }, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Assegnato" }))),
      h("td", { "data-label": "Stanza", text: roomLabel }),
      h("td", { "data-label": "Stato" }, statusBadge(receptionStatusCode(row)),
        row.late ? h("small", { className: "reception-late", text: "Arrivo in ritardo" }) : null,
        closureState(row) === "to-close" ? h("small", { className: "reception-late", text: "Da chiudere amministrativamente" }) : null),
      h("td", { "data-label": "Azioni" }, h("div", { className: "reception-row-actions" }, h("a", {
        className: `button button--secondary button--compact${nextAction === "Check-in" ? " reception-row-checkin" : ""}`,
        href: `/app/reception/appointments/${row.public_id}`, "data-route": true, text: nextAction,
        "aria-label": `${nextAction} · appuntamento di ${fullReceptionName(patient)}`,
      })))
    ));
  }
  return h("div", { className: "reception-table-wrap" }, table);
}

export function receptionPatients({ reception }) {
  const node = main("page-main reception-page reception-patients-page", "Pazienti", "Ricerca e gestione dei pazienti della tua organizzazione.", [routeButton("/app/reception/patients/new", "Nuovo paziente")]);
  const form = h("form", { className: "card reception-patient-search", role: "search" },
    h("label", { className: "field reception-search-field reception-search-field--wide", for: "patient-query" },
      h("span", { text: "Cerca paziente" }),
      h("span", { className: "reception-search-input" }, icon("search"),
        h("input", { id: "patient-query", name: "q", type: "search", autocomplete: "off", maxlength: 160, placeholder: "Nome, codice fiscale, e-mail o telefono" }))),
    h("label", { className: "field reception-patient-filter", for: "patient-status" }, "Stato",
      h("select", { id: "patient-status", name: "status" },
        ...[["", "Tutti"], ["ACTIVE", "Attivi"], ["DECEASED", "Deceduti"]].map(([value, text]) => h("option", { value, text })))),
    h("label", { className: "field reception-patient-filter", for: "patient-sort" }, "Ordina per",
      h("select", { id: "patient-sort", name: "sort" },
        h("option", { value: "name", text: "Cognome (A-Z)" }), h("option", { value: "dob", text: "Data di nascita" }))),
    h("div", { className: "cluster" }, h("button", { className: "button", type: "submit", text: "Cerca" }),
      h("button", { className: "button button--quiet reception-patient-reset", type: "reset", text: "Azzera filtri" }))
  );
  const results = h("section", { "aria-live": "polite", tabindex: "-1", "aria-label": "Risultati della ricerca pazienti" });
  let generation = 0;
  let submittedQuery = "";
  const criteria = () => ({ q: form.elements.q.value.trim(), status: form.elements.status.value || undefined, sort: form.elements.sort.value });
  const render = (data, filters) => {
    const items = data.items;
    if (!items.length) {
      const title = filters.q ? "Nessun risultato per la ricerca" : filters.status ? "Nessun risultato per i filtri" : "Nessun paziente registrato";
      const message = filters.q || filters.status ? "Modifica la ricerca o azzera i filtri." : "Quando registri un paziente, comparirà in questo elenco.";
      results.replaceChildren(emptyState(title, message));
      return;
    }
    const table = h("table", { className: "reception-table reception-table--patients" }, h("thead", {}, h("tr", {}, ...["Paziente", "Data di nascita", "Codice fiscale", "Contatto", "Stato", "Azioni"].map((label) => h("th", { scope: "col", text: label })))), h("tbody"));
    for (const row of items) table.tBodies[0].append(h("tr", {},
      h("td", { "data-label": "Paziente" }, h("div", { className: "reception-person reception-person--compact" }, h("span", { className: "reception-avatar", text: `${row.first_name?.[0] || ""}${row.last_name?.[0] || ""}`.toUpperCase() }), h("span", { className: "reception-person__copy" }, h("strong", { text: `${row.first_name} ${row.last_name}` })))),
      h("td", { "data-label": "Data di nascita", text: formatDate(row.date_of_birth) }),
      h("td", { "data-label": "Codice fiscale", text: maskFiscalCode(row.fiscal_code) || "Non disponibile" }),
      h("td", { "data-label": "Contatto" }, h("span", { className: "reception-cell-stack" }, h("span", { text: row.email || "Non disponibile" }), row.phone ? h("small", { text: row.phone }) : null)),
      h("td", { "data-label": "Stato" }, statusBadge(row.status || "ACTIVE")),
      h("td", { "data-label": "Azioni" }, h("a", { className: "button button--secondary button--compact", href: `/app/reception/patients/${row.public_id}`, "data-route": true, text: "Apri" }))
    ));
    results.replaceChildren(h("section", { className: "card reception-patient-results" },
      h("div", { className: "reception-patient-results__toolbar" }, h("strong", { text: data.total === 1 ? "1 risultato" : data.total + " risultati" })),
      h("div", { className: "reception-table-wrap" }, table),
      pageControls(data, (page) => {
        results.focus();
        load(page, filters);
      })
    ));
  };
  const load = async (page = 1, filters = criteria()) => {
    const current = ++generation;
    submittedQuery = filters.q;
    results.replaceChildren(loadingState("Ricerca pazienti…"));
    try {
      const data = await reception.patientPage(filters.q, page, PAGE_SIZE, { status: filters.status, sort: filters.sort });
      if (current === generation) render(data, filters);
    } catch (error) {
      if (current === generation) results.replaceChildren(serviceError(error, () => load(page, filters)));
    }
  };
  form.onsubmit = (event) => { event.preventDefault(); load(); };
  form.onreset = () => queueMicrotask(() => load());
  form.elements.status.addEventListener("change", () => load());
  form.elements.sort.addEventListener("change", () => load());
  form.elements.q.addEventListener("input", () => {
    if (submittedQuery && !form.elements.q.value.trim()) load();
  });
  node.append(form, results);
  load();
  return node;
}

export function appointmentActions(row, { actor, canManage = true, canCheckIn = true, now = Date.now(), patientActive = true }) {
  // MB-03 / ADR-043 D3: a started visit invalidated by the Doctor is closed administratively by Reception.
  if (actor === "RECEPTION" && canManage && closureState(row) === "to-close") return ["close-administratively"];
  // C03.1 F10 / ADR-044 D2: a check-in registered by mistake is rectified by Reception on the visit day only; the server
  // refuses (409) once the visit has clinical activity, and the Doctor's path stays.
  if (actor === "RECEPTION" && canCheckIn && row.status === "CHECKED_IN" && !row.clinical_access_invalidated && isVisitDay(row.starts_at, now)) return ["rectify-check-in"];
  if (row.status !== "BOOKED") return [];
  if (actor === "PATIENT") return canManage ? ["reschedule", "cancel"] : [];
  if (actor !== "RECEPTION") return [];
  const actions = canManage ? ["reschedule", "cancel"] : [];
  // ADR-043 D1: the server accepts a check-in only on the local (Europe/Rome) visit day and for an ACTIVE patient.
  if (canCheckIn && patientActive && isVisitDay(row.starts_at, now)) actions.unshift("check-in");
  if (canCheckIn && new Date(now).valueOf() >= new Date(row.starts_at).valueOf() + 900_000) actions.push("no-show");
  return actions;
}

// Exported for the C03.5 browser component contract (round-4 review S2).
// C03.1 F10/F15: `reasons` ([{code, label}]) replaces the free text with a closed list (no option preselected);
// `consequences` lists what the command changes, shown before the reason.
export function reasonDialog({ title, message, contextRows = [], consequences = [], reasons = null, confirmLabel, danger = false, onConfirm, errorMessage = commandDialogFailure }) {
  const summary = contextRows.length ? h("dl", { className: "state-dialog__summary" }, ...contextRows.flatMap(([label, value]) => [h("dt", { text: label }), h("dd", { text: value })])) : null;
  const effects = consequences.length ? h("div", { className: "reason-dialog__consequences" }, h("strong", { text: "Cosa succede" }), h("ul", {}, ...consequences.map((text) => h("li", { text })))) : null;
  const field = reasons
    ? h("select", { id: "appointment-reason", name: "reason", required: true }, h("option", { value: "", text: "Seleziona il motivo" }), ...reasons.map(({ code, label }) => h("option", { value: code, text: label })))
    : h("input", { id: "appointment-reason", name: "reason", maxlength: "64", required: true });
  const form = h("form", { method: "dialog", className: "stack", novalidate: true },
    h("div", { className: "dialog__body" }, h("h2", { text: title }), message && h("p", { text: message }), summary, effects, h("label", { className: "field", for: "appointment-reason" }, "Motivo", field)),
    h("div", { className: "dialog__actions" }));
  const dialog = h("dialog", { "aria-label": title }, form);
  const cancel = h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() });
  const confirm = h("button", { className: `button${danger ? " button--danger" : ""}`, type: "submit", text: confirmLabel });
  form.lastChild.append(cancel, confirm);
  // C10.2.1 EXT-C102-02: removing Confirm is not enough, Enter in the text field still submits the form (implicit submission
  // without a submit button): once settled, or while the command runs, no submit reaches onConfirm again.
  let settledNow = false; let running = false;
  form.onsubmit = async (event) => {
    event.preventDefault(); if (settledNow || running) return; if (validationSummary(form)) return; running = true; setBusy(confirm, true); cancel.disabled = true;
    try { await onConfirm(form.elements.reason.value); dialog.close(); }
    catch (error) {
      // C05.1 A11Y-C051-02: errorMessage may return { text, tone, settled } for a write that may already be applied; then
      // the dialog shows a warning (not an error) and drops Confirm so the same command is not sent again from here.
      const result = errorMessage(error); const { text, tone = "danger", settled = false } = result && typeof result === "object" ? result : { text: result };
      form.querySelector(".alert")?.remove(); const failure = alertBox(text, tone); failure.tabIndex = -1; form.firstChild.append(failure);
      settledNow = settledNow || settled;
      if (settled) confirm.remove();
    }
    finally {
      running = false; setBusy(confirm, false); cancel.disabled = false;
      // Round-4 review S2 (as A1): disabling the focused confirm moved focus to <body>; after a failure the error takes it.
      if (dialog.open && !dialog.contains(document.activeElement)) form.querySelector(".alert")?.focus();
    }
  };
  mountDialog(dialog); form.elements.reason.focus(); return dialog;
}

async function allCatalog(api, { includeRooms = false } = {}) {
  const [services, locations, practitioners, rooms] = await Promise.all([
    collectAllPages((page, size) => api.listServices(page, size)),
    collectAllPages((page, size) => api.listLocations(page, size)),
    collectAllPages((page, size) => api.listPractitioners(page, size)),
    includeRooms ? collectAllPages((page, size) => api.listRooms(page, size)).catch(() => ({ items: [] })) : { items: [] },
  ]);
  return { services: services.items, locations: locations.items, practitioners: practitioners.items,
    roomLabels: new Map(rooms.items.map((room) => [room.public_id, room.name || "Ambulatorio assegnato"])) };   // C11-QA Q-06: no room code
}

// C10.2.1 EXT-C102-03: a Patient command refused locally because the detail it was offered from is no longer reliable.
const SUSPENDED = "C1021_SUSPENDED";
const suspendedError = (text) => Object.assign(new Error(text), { code: SUSPENDED });
const patientDialogError = (error) => (error?.code === SUSPENDED ? error.message : patientAppointmentError(error));
// Q-C102-02 A: after BOOKING_WINDOW_CLOSED (or a local suspension) the dialog offers no second Confirm; Indietro stays.
const patientRetryAfter = (error) => error?.code !== SUSPENDED && error?.code !== "BOOKING_WINDOW_CLOSED";
const VERIFY_FIRST_TEXT = "Verifica lo stato aggiornato della visita prima di qualsiasi altra operazione";

function reschedulePanel({ api, scheduling, row, actor, onSuccess, catalog: knownCatalog = null, onSettled = () => {},
  initial = null, isSuspended = () => null, onWindowClosed = () => {} }) {
  const panel = h("section", { className: "card stack", hidden: !initial?.open }, h("h2", { text: "Sposta appuntamento" }), loadingState("Caricamento opzioni…"));
  // C10.2.1 EXT-C102-03: while the Patient detail is suspended (stale reading, window closed or unknown) the typed values stay
  // visible but no search, no slot and no confirmation can be used; the reason is announced in the panel (role=status).
  let suspendedReason = null; let formRef = null;
  const applySuspension = () => {
    // review R1021-05: a control that loses its usability while focused would leave the focus on <body>; it moves to the notice
    const focusInside = Boolean(suspendedReason) && panel.contains(document.activeElement) && document.activeElement.matches("input, select, button");
    for (const control of panel.querySelectorAll("form input, form select, form button, .slot-button")) control.disabled = Boolean(suspendedReason);
    let notice = panel.querySelector(".patient-reschedule-suspended");
    if (!suspendedReason) {           // final review R1021F-06: a focused notice hands the focus to the first usable control
      const hadNoticeFocus = Boolean(notice) && notice === document.activeElement;
      notice?.remove(); if (hadNoticeFocus) panel.querySelector("form input, form select, form button")?.focus(); return;
    }
    if (!notice) { notice = h("p", { className: "patient-reschedule-suspended", role: "status", tabindex: "-1" }); panel.querySelector("h2")?.after(notice); }
    if (notice.textContent !== suspendedReason) notice.textContent = suspendedReason;
    if (focusInside) notice.focus();
  };
  panel.setSuspended = (reason) => { suspendedReason = reason || null; applySuspension(); };
  panel.values = () => ({ open: !panel.hidden, date: formRef?.elements.date.value || "", practitioner: formRef?.elements.practitioner.value || "" });
  (async () => {
    try {
      const catalog = knownCatalog || await allCatalog(api, { includeRooms: actor === "RECEPTION" });
      const form = h("form", { className: "stack", novalidate: true },
        h("div", { className: "grid grid--2" },
          h("label", { className: "field", for: "reschedule-date" }, "Nuova data", h("input", { id: "reschedule-date", name: "date", type: "date", min: todayInRome(), required: true })),
          h("label", { className: "field", for: "reschedule-practitioner" }, "Professionista (facoltativo)", h("select", { id: "reschedule-practitioner", name: "practitioner" }, h("option", { value: "", text: "Prima disponibilità" }), ...catalog.practitioners.map((item) => h("option", { value: item.public_id, text: `${item.first_name} ${item.last_name}` }))))),
        h("button", { className: "button button--secondary", type: "submit", text: "Cerca nuovi orari" }));
      const slots = h("div", { "aria-live": "polite" });
      formRef = form;
      if (initial?.date) form.elements.date.value = initial.date;
      if (initial?.practitioner) form.elements.practitioner.value = initial.practitioner;
      form.onsubmit = async (event) => {
        event.preventDefault(); if (suspendedReason) return; if (validationSummary(form)) return; slots.replaceChildren(loadingState());
        try {
          const items = await scheduling.search({ service_public_id: row.service_public_id, location_public_id: row.location_public_id, date_from: form.elements.date.value, date_to: form.elements.date.value, practitioner_public_id: form.elements.practitioner.value || undefined });
          if (!items.length) { slots.replaceChildren(emptyState("Nessun orario disponibile", "Prova una data diversa.")); return; }
          // C04 D4 (C04-F19): a patient sees one row per time; the server assigns the room (Reception keeps room choice).
          const choices = actor === "PATIENT" ? uniquePatientSlots(items) : items;
          const alternatives = describeSlotAlternatives(choices);
          const professionals = new Map(catalog.practitioners.map((person) => [person.public_id, `${person.first_name} ${person.last_name}`]));
          const site = catalog.locations.find((location) => location.public_id === row.location_public_id)?.name || row.location_name;
          // The reschedule contract preserves the booked price snapshot.
          const price = money(row.price_amount, row.price_currency);
          const day = formatDate(items[0].starts_at, { dateStyle: "long", timeZone: ROME_TZ });
          const context = [day, site, `Tariffa applicata: ${price}`].filter(Boolean).join(" · ");
          const list = h("div", { className: "slot-list appointment-reschedule-results" });
          for (const item of choices) {
            const time = dateTime(item.starts_at);
            const professional = professionals.get(item.practitioner_public_id) || "Professionista disponibile";
            const option = catalog.roomLabels.get(item.room_public_id) || alternatives.get(item.slot_id);
            const message = [time, professional, site, price, option].filter(Boolean).join(" · ");
            const select = () => {
              scheduling.selectSlot(item);
              const change = async (reason) => {
                await scheduling.reschedule(reason);
                await onSuccess();
              };
              if (actor === "PATIENT") {
                confirmationDialog({
                  title: "Conferma nuovo orario", message, confirmLabel: "Sposta appuntamento",
                  reasonLabel: "Richiesta del paziente", errorMessage: patientDialogError, retryAfter: patientRetryAfter,
                  onConfirm: async () => {
                    if (isSuspended()) throw suspendedError(isSuspended());     // no If-Match from a reading that is no longer valid
                    try { await change("PATIENT_REQUEST"); } catch (error) {
                      if (error?.code === "BOOKING_WINDOW_CLOSED") onWindowClosed();
                      if (error?.code === "SLOT_ALREADY_BOOKED") form.requestSubmit();
                      throw error;
                    }
                  },
                });
              } else {
                // C03.1 F15: after the start time the server accepts only a dedicated reason from a closed list.
                const afterStart = startedAlready(row);
                reasonDialog({ title: "Conferma nuovo orario", message, confirmLabel: "Sposta appuntamento",
                  reasons: afterStart ? AFTER_START_RESCHEDULE_REASONS : null,
                  consequences: afterStart ? ["La visita viene spostata al nuovo orario e non risulta come assenza.", "Lo spostamento dopo l’orario di inizio resta nella cronologia amministrativa con il motivo."] : [],
                  onConfirm: async (reason) => {
                  try { await change(reason); } catch (error) {
                    // C03 review R3: a slot taken meanwhile refreshes the options behind the dialog.
                    if (error?.code === "SLOT_ALREADY_BOOKED") form.requestSubmit();
                    onSettled(error);            // C10.2.1: an outcome that may be applied locks the page until it is re-read
                    throw error;
                  }
                } });
              }
            };
            list.append(h("button", { className: "slot-button", type: "button", onClick: select },
              h("strong", { text: formatDate(item.starts_at, { timeStyle: "short", timeZone: ROME_TZ }) }),
              h("span", { text: professional }), option && h("span", { text: option })));
          }
          slots.replaceChildren(h("p", { className: "muted", text: context }), list);
          applySuspension();
        } catch (error) { slots.replaceChildren(serviceError(error)); }
      };
      // C03-F15: the server accepts a reschedule after the start time (evidence D12); the operator is told explicitly.
      const started = actor === "RECEPTION" && startedAlready(row) ? alertBox("L’orario di inizio di questa visita è già passato: per spostarla indica uno dei motivi previsti. Lo spostamento non risulta come assenza.", "warning") : null;
      panel.replaceChildren(...[h("h2", { text: "Sposta appuntamento" }), started, form, slots].filter(Boolean));
      applySuspension();
    } catch (error) { panel.replaceChildren(serviceError(error)); }
  })();
  return panel;
}

function appointmentDetailCard(row) {
  return h("article", { className: "card" },
    h("div", { className: "card__header" }, h("h2", { text: row.service_name }), statusBadge(appointmentStatusCode(row))),
    summaryList([["Data e ora", dateTime(row.starts_at)], ["Fine prevista", dateTime(row.ends_at)], ["Durata", row.duration_minutes ? `${row.duration_minutes} minuti` : null], ["Importo", row.price_amount ? `${row.price_amount} ${row.price_currency || ""}` : "Non indicato"]]));
}

export function receptionBook({ api, scheduling, reception, patientMode = false }) {
  const base = patientMode ? "/app/patient" : "/app/reception";
  const node = main(patientMode ? "patient-main" : "page-main reception-page reception-booking-page", patientMode ? "Prenota una visita" : "Nuova prenotazione", patientMode ? "Scegli prestazione, sede e orario." : "Segui i passaggi per prenotare una visita per il paziente.");
  if (!patientMode) node.querySelector(".page-header")?.before(h("a", { className: "reception-back-link", href: "/app/reception/agenda", "data-route": true }, icon("arrow-left"), h("span", { text: "Agenda" })));
  const body = h("div", {}, loadingState("Caricamento opzioni…")); node.append(body);
  (async () => {
    try {
      // C03-F17: no download of the whole patient registry; Reception searches the server (step 1).
      const catalog = await allCatalog(api, { includeRooms: !patientMode });
      const option = (value, label) => h("option", { value, text: label });
      if (patientMode) {
        const form = h("form", { className: "card stack", novalidate: true }, h("h2", { text: "Dati della visita" }),
          h("div", { className: "grid grid--2" },
            h("label", { className: "field", for: "booking-service" }, "Prestazione", h("select", { id: "booking-service", name: "service_public_id", required: true }, option("", "Seleziona una prestazione"), ...catalog.services.map((row) => option(row.public_id, row.name)))),
            h("label", { className: "field", for: "booking-location" }, "Sede", h("select", { id: "booking-location", name: "location_public_id", required: true }, option("", "Seleziona una sede"), ...catalog.locations.map((row) => option(row.public_id, row.name)))),
            h("label", { className: "field", for: "booking-date" }, "Data", h("input", { id: "booking-date", name: "date_from", type: "date", min: todayInRome(), required: true })),
            h("label", { className: "field", for: "booking-practitioner" }, "Professionista (facoltativo)", h("select", { id: "booking-practitioner", name: "practitioner_public_id" }, option("", "Prima disponibilità"), ...catalog.practitioners.map((row) => option(row.public_id, `${row.first_name} ${row.last_name}`))))));
        const search = h("button", { className: "button", type: "submit", text: "Cerca disponibilità" });
        const slots = h("section", { "aria-live": "polite" });
        form.append(h("div", { className: "form-actions" }, search));
        form.onsubmit = async (event) => { event.preventDefault(); if (validationSummary(form)) return; const values = Object.fromEntries(new FormData(form)); slots.replaceChildren(loadingState("Ricerca disponibilità…")); try { const items = await scheduling.search({ service_public_id: values.service_public_id, location_public_id: values.location_public_id, date_from: values.date_from, date_to: values.date_from, practitioner_public_id: values.practitioner_public_id || undefined }); const list = h("div", { className: "slot-list" }); for (const slot of items) list.append(h("button", { className: "slot-button", type: "button", text: dateTime(slot.starts_at), onClick: async () => { scheduling.selectSlot(slot); const appointment = await scheduling.book(); location.assign(`${base}/appointments/${appointment.public_id}`); } })); slots.replaceChildren(items.length ? list : emptyState("Nessuna disponibilità", "Prova un’altra data, sede o prestazione.")); } catch (error) { if (error.name !== "AbortError") slots.replaceChildren(serviceError(error)); } };
        body.replaceChildren(form, slots); return;
      }

      const pageHeaderNode = node.querySelector(".page-header");
      const backLinkNode = node.querySelector(".reception-back-link");
      const setPageCopy = (title, intro, backLabel = "Agenda") => { pageHeaderNode?.querySelector("h1")?.replaceChildren(title); const p = pageHeaderNode?.querySelector(".page-intro"); if (p) p.textContent = intro; if (backLinkNode) backLinkNode.querySelector("span").textContent = backLabel; };
      const stepper = h("ol", { className: "reception-booking-steps", "aria-label": "Passaggi prenotazione" });
      const stepLabels = ["Paziente", "Prestazione", "Disponibilità", "Conferma"];
      const setStep = (active) => { stepper.replaceChildren(...stepLabels.map((label, index) => h("li", { className: index + 1 < active ? "is-complete" : index + 1 === active ? "is-active" : "" }, h("span", { text: index + 1 < active ? "✓" : String(index + 1) }), h("strong", { text: label })))); };
      setStep(1);

      const form = h("form", { className: "reception-booking-form", novalidate: true });
      // C03-F17: server search of ACTIVE patients; every result shows facts that tell homonyms apart.
      let chosenPatient = null;
      let patientGeneration = 0;
      let patientTimer = null;
      const patientSearch = h("input", { id: "booking-patient", type: "search", name: "patient_query", autocomplete: "off", maxlength: 160,
        placeholder: "Nome, codice fiscale, e-mail o telefono", "aria-describedby": "booking-patient-hint" });
      const patientHint = h("p", { id: "booking-patient-hint", className: "reception-booking-patient-hint", text: "Sono mostrati solo i pazienti attivi. Verifica data di nascita e codice fiscale prima di scegliere." });
      const patientError = h("p", { className: "field__error", id: "booking-patient-error", hidden: true, text: "Seleziona un paziente dai risultati della ricerca." });
      const patientResults = h("div", { className: "reception-patient-options", "aria-live": "polite" });
      const patientPreview = h("div", { className: "reception-booking-patient-preview" });
      const patientInitials = (patient) => `${patient.first_name?.[0] || ""}${patient.last_name?.[0] || ""}`.toUpperCase();
      const renderPatientPreview = () => {
        const patient = chosenPatient;
        patientPreview.replaceChildren();
        if (!patient) return;
        patientPreview.append(h("div", { className: "reception-booking-selected-patient" }, h("span", { className: "reception-avatar reception-avatar--xl", text: patientInitials(patient) }), h("div", {}, h("strong", { text: `${patient.first_name} ${patient.last_name}` }), h("small", { text: [...patientChoiceFacts(patient), receptionAge(patient.date_of_birth)].filter(Boolean).join(" · ") })), h("span", { className: "badge badge--success", text: "Selezionato" }), h("button", { className: "button button--quiet button--compact", type: "button", text: "Cambia", onClick: () => { chosenPatient = null; renderPatientPreview(); invalidate(); patientSearch.focus(); } })));
      };
      const choosePatient = (patient) => {
        clearTimeout(patientTimer); patientGeneration += 1; // C03 review R7: a pending search must not re-render the list.
        chosenPatient = patient;
        patientError.hidden = true; patientSearch.removeAttribute("aria-invalid"); patientSearch.setAttribute("aria-describedby", "booking-patient-hint");
        patientResults.replaceChildren(); renderPatientPreview(); invalidate();
        serviceSelect.focus();
      };
      const searchPatients = async () => {
        clearTimeout(patientTimer);
        const query = patientSearch.value.trim();
        const current = ++patientGeneration;
        if (query.length < 2) { patientResults.replaceChildren(query ? h("p", { className: "muted", text: "Scrivi almeno 2 caratteri." }) : ""); return; }
        patientResults.replaceChildren(loadingState("Ricerca pazienti…"));
        try {
          const page = await reception.patientPage(query, 1, 10, { status: "ACTIVE" });
          if (current !== patientGeneration) return;
          if (!page.items.length) {
            patientResults.replaceChildren(h("p", { className: "muted", text: "Nessun paziente attivo trovato. Verifica i dati oppure registra un nuovo paziente." }), h("a", { className: "button button--secondary button--compact", href: "/app/reception/patients/new", "data-route": true, text: "Nuovo paziente" }));
            return;
          }
          const list = h("ul", { className: "reception-patient-options__list", "aria-label": page.total === 1 ? "1 paziente trovato" : `${page.total} pazienti trovati` });
          for (const patient of page.items) list.append(h("li", {}, h("button", { className: "reception-patient-option", type: "button", onClick: () => choosePatient(patient) },
            h("span", { className: "reception-avatar", "aria-hidden": "true", text: patientInitials(patient) }),
            h("span", { className: "reception-patient-option__copy" }, h("strong", { text: `${patient.first_name} ${patient.last_name}` }), h("small", { text: patientChoiceFacts(patient).join(" · ") })),
            h("span", { className: "reception-patient-option__action", text: "Scegli" }))));
          patientResults.replaceChildren(list, page.total > page.items.length ? h("p", { className: "muted", text: `Sono mostrati i primi ${page.items.length} di ${page.total} risultati: affina la ricerca.` }) : "");
        } catch (error) {
          if (current === patientGeneration && error.name !== "AbortError") patientResults.replaceChildren(serviceError(error, searchPatients));
        }
      };
      patientSearch.addEventListener("input", () => { clearTimeout(patientTimer); patientTimer = setTimeout(searchPatients, 300); });
      // Enter searches patients instead of submitting the availability form.
      patientSearch.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); searchPatients(); } });
      const patientSection = h("section", { className: "card reception-booking-card reception-booking-card--patient" },
        h("h2", { text: "Paziente" }),
        h("label", { className: "field reception-patient-picker", for: "booking-patient" }, "Cerca paziente", h("span", { className: "reception-search-input" }, icon("search"), patientSearch)),
        patientHint, patientError, patientResults, patientPreview
      );
      const serviceSelect = h("select", { id: "booking-service", name: "service_public_id", required: true }, option("", "Seleziona una prestazione"), ...catalog.services.map((row) => option(row.public_id, row.name)));
      const locationSelect = h("select", { id: "booking-location", name: "location_public_id", required: true }, option("", "Seleziona una sede"), ...catalog.locations.map((row) => option(row.public_id, row.name)));
      const practitionerSelect = h("select", { id: "booking-practitioner", name: "practitioner_public_id" }, option("", "Nessuna preferenza"), ...catalog.practitioners.map((row) => option(row.public_id, `${row.first_name} ${row.last_name}`)));
      const today = todayInRome();
      const bookingDate = h("input", { id: "booking-date", name: "date_from", type: "date", min: today, required: true, value: today });
      const serviceSection = h("section", { className: "card reception-booking-card reception-booking-card--service" },
        h("h2", { text: "Prestazione" }),
        h("label", { className: "field", for: "booking-service" }, "Prestazione", serviceSelect),
        h("label", { className: "field", for: "booking-location" }, "Sede", locationSelect),
        h("label", { className: "field", for: "booking-practitioner" }, "Preferenza professionista", practitionerSelect),
        h("label", { className: "field reception-booking-date-field", for: "booking-date" }, "Data di partenza", bookingDate),
        h("div", { className: "reception-booking-hint" }, icon("info"), h("p", { text: "La disponibilità sarà calcolata in base alla prestazione selezionata, alla sede e all’eventuale preferenza del professionista." }))
      );
      const search = h("button", { className: "button reception-primary-action", type: "submit" }, h("span", { text: "Cerca disponibilità" }), icon("arrow-right"));
      const back = h("a", { className: "button button--secondary", href: "/app/reception/agenda", "data-route": true }, icon("arrow-left"), h("span", { text: "Torna indietro" }));
      form.append(patientSection, serviceSection, h("div", { className: "reception-booking-actions reception-booking-actions--between" }, back, search));

      const guidance = h("aside", { className: "reception-booking-side" },
        h("section", { className: "card reception-booking-guidance", "aria-label": "Prenotazione assistita" },
          h("span", { className: "reception-guidance-card__icon" }, icon("calendar-days")),
          h("h2", { text: "Stai prenotando una nuova visita" }),
          h("p", { className: "muted", text: "Scegli il paziente e la prestazione: nel passaggio successivo vedrai le disponibilità e potrai scegliere data e orario." }),
          h("hr"), h("h3", { text: "Passaggi successivi" }),
          h("ol", { className: "reception-guidance__steps" },
            h("li", {}, h("span", { text: "3" }), h("p", {}, h("strong", { text: "Visualizza le disponibilità" }), h("small", { text: "Seleziona data e orario." }))),
            h("li", {}, h("span", { text: "4" }), h("p", {}, h("strong", { text: "Conferma" }), h("small", { text: "Rivedi i dettagli e completa la prenotazione." })))
          )
        ),
        h("section", { className: "reception-inline-info reception-booking-suggestion" }, icon("info"), h("div", {}, h("strong", { text: "Suggerimento" }), h("p", { text: "Puoi modificare il paziente o la prestazione in qualsiasi momento prima di confermare la prenotazione." })))
      );
      const bookingLayout = h("div", { className: "reception-booking-layout" }, form, guidance);
      const slots = h("section", { className: "reception-booking-results", "aria-live": "polite" });
      const review = h("section", { className: "reception-booking-review", hidden: true });

      const selected = () => ({ patient: chosenPatient, service: catalog.services.find((item) => item.public_id === serviceSelect.value), location: catalog.locations.find((item) => item.public_id === locationSelect.value) });
      const filters = (dateOverride = null) => ({ service_public_id: serviceSelect.value, location_public_id: locationSelect.value, date_from: dateOverride || bookingDate.value, date_to: dateOverride || bookingDate.value, practitioner_public_id: practitionerSelect.value || undefined });
      const invalidate = () => { scheduling.invalidateSlot(); review.hidden = true; review.replaceChildren(); slots.replaceChildren(); bookingLayout.hidden = false; setStep(chosenPatient ? 2 : 1); setPageCopy("Nuova prenotazione", "Segui i passaggi per prenotare una visita per il paziente."); };
      serviceSelect.addEventListener("change", invalidate); locationSelect.addEventListener("change", invalidate); practitionerSelect.addEventListener("change", invalidate); bookingDate.addEventListener("change", invalidate);
      const patientFact = (name, value, secondary = null, className = "") => h("div", { className: `reception-summary-fact${className ? ` ${className}` : ""}` }, icon(name), h("span", {}, h("strong", { text: value }), secondary ? h("small", { text: secondary }) : null));

      const renderReview = (slot) => {
        scheduling.selectSlot(slot); const { patient, service, location } = selected(); const practitioner = catalog.practitioners.find((item) => item.public_id === slot.practitioner_public_id); const parts = appointmentLongParts(slot.starts_at);
        setPageCopy("Conferma prenotazione", "Verifica i dettagli e completa la prenotazione.", "Disponibilità");
        const summaryRows = [
          ["user-round", "Paziente", patient ? `${patient.first_name} ${patient.last_name}` : "Paziente", patient ? staffPatientIdentity(patient) || null : null],
          ["activity", "Prestazione", service?.name || "Prestazione", null],
          ["calendar-days", "Data e ora", parts.date, parts.time],
          ["user-round", "Professionista", practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile", null],
          ["map-pin", "Sede", location?.name || "Sede", catalog.roomLabels.get(slot.room_public_id) || "Ambulatorio assegnato"],
          ["clock", "Durata", service?.duration_minutes ? `${service.duration_minutes} minuti` : "Non indicata", null],
          ["euro", "Tariffa", money(service?.price_amount, service?.price_currency), null],
        ];
        const summaryCard = h(
          "section",
          { className: "card reception-review-summary-card" },
          h("div", { className: "reception-section-title" }, h("h2", { text: "Riepilogo" })),
          h(
            "div",
            { className: "reception-review-summary-list" },
            ...summaryRows.map(([ic, label, value, sub]) => h(
              "div",
              { className: "reception-review-summary-row" },
              icon(ic),
              h("span", { className: "reception-review-summary-label", text: label }),
              h("span", { className: "reception-review-summary-value" }, h("strong", { text: value }), sub ? h("small", { text: sub }) : null),
              h("button", {
                className: "button button--quiet button--compact reception-review-modify",
                type: "button",
                text: "Modifica",
                onClick: () => {
                  review.hidden = true;
                  bookingLayout.hidden = false;
                  slots.hidden = false;
                  setStep(3);
                  setPageCopy("Nuova prenotazione", "Segui i passaggi per prenotare una visita per il paziente.", "Agenda");
                },
              })
            ))
          )
        );
        const preConfirm = h("aside", { className: "reception-review-side" },
          h("section", { className: "reception-inline-info reception-inline-info--strong reception-before-confirm" },
            icon("info"), h("div", {},
              h("h2", { text: "Prima di confermare" }),
              h("p", { text: "Verifica con il paziente che data, orario e recapiti siano corretti." }))));
        const actions = h("div", { className: "reception-review-actions" }, h("button", { className: "button button--secondary", type: "button", id: "reception-review-back", text: "Indietro" }), h("button", { className: "button", type: "button", id: "reception-review-confirm" }, icon("calendar-check"), h("span", { text: "Conferma prenotazione" })));
        review.replaceChildren(h("div", { className: "reception-review-layout" }, summaryCard, preConfirm), actions);
        review.hidden = false; bookingLayout.hidden = true; slots.hidden = true; setStep(4); review.scrollIntoView({ block: "start" });
        review.querySelector("#reception-review-back").onclick = () => { review.hidden = true; bookingLayout.hidden = true; slots.hidden = false; setStep(3); setPageCopy("Nuova prenotazione", "Segui i passaggi per prenotare una visita per il paziente.", "Agenda"); slots.scrollIntoView({ block: "start" }); };
        review.querySelector("#reception-review-confirm").onclick = async (event) => {
          const button = event.currentTarget; setBusy(button, true);
          let slotLost = false;
          review.querySelector(".reception-booking-failure")?.remove();
          try {
            const appointment = await scheduling.book(chosenPatient.public_id); setStep(5);
            setPageCopy("Nuova prenotazione", "La visita è stata registrata in agenda.", "Agenda");   // C11-QA Q-10 (D-FIG-21): the card h2 says «Prenotazione confermata»
            // C03-F18: a confirmed booking cannot be edited into a second booking from this summary.
            review.querySelectorAll(".reception-review-modify").forEach((button) => button.remove());
            const successCard = h("section", { className: "reception-booking-success", role: "status", tabindex: "-1" }, h("span", { className: "reception-success-icon" }, icon("circle-check-big")), h("div", { className: "reception-booking-success__copy" }, h("h2", { text: "Prenotazione confermata" }), h("p", { text: "La prenotazione è stata registrata con successo." }), h("div", { className: "reception-success-facts" }, patientFact("user-round", patient ? `${patient.first_name} ${patient.last_name}` : "Paziente"), patientFact("activity", appointment.service_name || service?.name || "Prestazione"), patientFact("calendar-days", dateTime(appointment.starts_at)), patientFact("map-pin", location?.name || "Sede"))), h("div", { className: "reception-booking-success__actions" }, routeButton(`/app/reception/appointments/${appointment.public_id}`, "Apri appuntamento"), routeButton("/app/reception/agenda", "Vai all’agenda", true), h("button", { className: "button button--quiet", type: "button", text: "Nuova prenotazione", onClick: resetBooking })));
            preConfirm.replaceChildren(successCard); actions.remove(); successCard.focus();
          } catch (error) {
            // C03-F19: explained next to the confirm button and focused; a lost slot must be chosen again.
            const failure = bookingFailure(error);
            if (failure.clearSlot) scheduling.invalidateSlot();
            slotLost = failure.clearSlot;
            const alert = h("div", { className: "reception-booking-failure", tabindex: "-1" }, alertBox(failure.message, "danger"),
              failure.clearSlot ? h("button", { className: "button button--secondary", type: "button", onClick: () => form.requestSubmit() }, icon("calendar-days"), h("span", { text: "Scegli un altro orario" })) : null);
            actions.before(alert); alert.focus();
          }
          finally { if (button.isConnected) { setBusy(button, false); if (slotLost) button.disabled = true; } }
        };
      };

      const showSlots = (items, selectedDate) => {
        if (!items.length) { bookingLayout.hidden = true; slots.hidden = false; slots.replaceChildren(emptyState("Nessuna disponibilità", "Prova un’altra data, sede o prestazione."), h("button", { className: "button button--secondary", type: "button", onClick: () => { slots.hidden = true; bookingLayout.hidden = false; setStep(2); } }, icon("arrow-left"), h("span", { text: "Torna indietro" }))); return; }
        bookingLayout.hidden = true; review.hidden = true; const { patient, service, location } = selected();
        const summary = h("section", { className: "card reception-booking-summary" }, patientFact("user-round", patient ? `${patient.first_name} ${patient.last_name}` : "Paziente", patient?.date_of_birth ? `${formatDate(patient.date_of_birth)} · ${receptionAge(patient.date_of_birth) || ""}` : null), patientFact("activity", service?.name || "Prestazione", "Prestazione selezionata"), patientFact("map-pin", location?.name || "Sede", "Sede selezionata"), h("button", { className: "button button--quiet button--compact reception-booking-edit", type: "button", onClick: () => { slots.hidden = true; bookingLayout.hidden = false; setStep(2); bookingLayout.scrollIntoView({ block: "start" }); } }, icon("pencil"), h("span", { text: "Modifica" })));
        const tabs = h("div", { className: "reception-date-tabs", role: "group", "aria-label": "Date disponibilità" });
        const list = h("div", { className: "reception-slot-list" });
        const selectedBar = h("div", { className: "reception-selected-slot", hidden: true });
        // C11-QA Q-08: «Continua» without a time says why, next to the button (REGOLE §4.14).
        const continueHint = h("p", { className: "field__error", role: "alert", tabindex: "-1", hidden: true, text: "Scegli un orario dall’elenco per continuare." });
        let chosenSlot = null;
        const setSelectedRow = (selectedRow) => {
          for (const row of list.querySelectorAll(".reception-slot-row")) {
            const active = row === selectedRow;
            row.classList.toggle("is-selected", active);
            const button = row.querySelector(".reception-slot-select");
            button.setAttribute("aria-pressed", String(active));
            button.textContent = active ? "Selezionato" : "Seleziona";
            // C03 re-review RR6 (WCAG 2.5.3): the accessible name contains the visible label in both states.
            button.setAttribute("aria-label", `${active ? "Selezionato:" : "Seleziona"} ${button.dataset.description}`);
          }
        };
        const renderSelectedBar = (slot, practitioner) => { const parts = appointmentLongParts(slot.starts_at); selectedBar.hidden = false; selectedBar.replaceChildren(h("span", { className: "reception-selected-slot__check" }, icon("check")), h("div", {}, h("strong", { text: "Orario selezionato" }), h("span", { text: `${parts.date} · ${parts.time}` })), h("div", { className: "reception-selected-slot__meta" }, icon("user-round"), h("span", {}, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista" }), h("small", { text: catalog.roomLabels.get(slot.room_public_id) || "Ambulatorio assegnato" }))), h("button", { className: "button button--quiet button--compact", type: "button", text: "Cambia orario", onClick: () => { chosenSlot = null; selectedBar.hidden = true; setSelectedRow(null); } })); };
        // C11-QA Q-07 (REGOLE §4.12): an empty day offers the first day with free times (same service, site and practitioner).
        const firstDayButton = (from) => h("button", { className: "button button--secondary", type: "button", onClick: async (event) => {
          const button = event.currentTarget; setBusy(button, true);
          try {
            const slot = await api.firstAvailable({ ...filters(from), date_to: addCivilDays(from, 59) });
            if (!slot?.starts_at) { button.replaceWith(h("p", { className: "muted", role: "status", text: "Nessun orario libero nei prossimi 60 giorni." })); return; }
            const [year, month, day] = dayInRome(new Date(slot.starts_at)).split("-").map(Number);
            baseDate.setFullYear(year, month - 1, day); buildTabs(); tabs.querySelector(".reception-date-tab")?.click();
          } catch (error) { if (error.name !== "AbortError") list.replaceChildren(serviceError(error)); }
          finally { if (button.isConnected) setBusy(button, false); }
        } }, icon("calendar-days"), h("span", { text: "Vai al primo giorno disponibile" }));
        const renderSlotRows = (rows) => {
          list.replaceChildren(); if (!rows.length) { list.append(emptyState("Nessuna disponibilità", "Scegli un’altra data.", firstDayButton(bookingDate.value), "calendar-x")); return; }
          const choices = describeSlotAlternatives(rows);
          for (const slot of rows) {
            const practitioner = catalog.practitioners.find((item) => item.public_id === slot.practitioner_public_id); const slotLocation = catalog.locations.find((item) => item.public_id === slot.location_public_id) || location;
            const room = catalog.roomLabels.get(slot.room_public_id) || choices.get(slot.slot_id) || slotLocation?.name || "Sede selezionata";
            const description = [formatDate(slot.starts_at, { timeStyle: "short", timeZone: ROME_TZ }),
              practitioner && (practitioner.first_name + " " + practitioner.last_name), room].filter(Boolean).join(" · ");
            const selectButton = h("button", { className: "button button--secondary reception-slot-select", type: "button",
              text: "Seleziona", "aria-pressed": "false", "aria-label": "Seleziona " + description, "data-description": description });
            const row = h("div", { className: "reception-slot-row" }, h("span", { className: "reception-slot-row__time" }, h("strong", { text: formatDate(slot.starts_at, { timeStyle: "short", timeZone: ROME_TZ }) })), h("span", { className: "reception-slot-row__detail" }, icon("user-round"), h("span", {}, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile" }))), h("span", { className: "reception-slot-row__detail" }, icon("door-open"), h("span", {}, h("strong", { text: room }), slot.room_floor ? h("small", { text: slot.room_floor }) : null)), h("span", { className: "reception-slot-row__price" }, icon("euro"), h("span", {}, h("strong", { text: money(service?.price_amount, service?.price_currency) }), h("small", { text: "Tariffa privata" }))), selectButton);
            selectButton.onclick = () => { chosenSlot = slot; setSelectedRow(row); renderSelectedBar(slot, practitioner); };
            list.append(row);
          }
        };
        const searchDate = async (value) => { bookingDate.value = value; list.replaceChildren(loadingState("Ricerca disponibilità…")); try { const found = await scheduling.search(filters(value)); renderSlotRows(found); } catch (error) { if (error.name !== "AbortError") list.replaceChildren(serviceError(error)); } };
        const baseDate = new Date(`${selectedDate}T12:00:00`);
        // C11-QA Q-07 (REGOLE §4.9): the strip marks the days with free times, from one /availability/days read per strip.
        const markStrip = async () => { const dates = [...tabs.querySelectorAll(".reception-date-tab")].map((button) => button.dataset.date); if (!dates.length) return; try { const days = new Set((await api.availabilityDays({ ...filters(dates[0]), date_to: dates.at(-1) })).payload.days || []); for (const button of tabs.querySelectorAll(".reception-date-tab")) if (days.has(button.dataset.date) && !button.querySelector(".date-picker__dot")) button.append(h("span", { className: "date-picker__dot", "aria-hidden": "true" }), h("span", { className: "sr-only", text: "disponibile" })); } catch { /* a hint only: the slot search stays authoritative */ } };
        const buildTabs = () => { tabs.replaceChildren(); for (let index = 0; index < 4; index += 1) { const date = new Date(baseDate); date.setDate(baseDate.getDate() + index); const value = new Intl.DateTimeFormat("en-CA").format(date); const { day, weekday } = stripDayLabel(value); /* C11 D-FIG-10: the strip always shows the year */ tabs.append(h("button", { className: `reception-date-tab${index === 0 ? " is-active" : ""}`, type: "button", dataset: { date: value }, onClick: async (event) => { tabs.querySelectorAll(".reception-date-tab").forEach((button) => button.classList.remove("is-active")); event.currentTarget.classList.add("is-active"); otherDates.setValue(value); selectedBar.hidden = true; chosenSlot = null; await searchDate(value); } }, h("strong", { text: day }), h("small", { text: weekday }))); } markStrip(); };
        buildTabs();
        // C11 D-FIG-09/32 (owner design): «Altre date» opens the month calendar; dots mark the days with free slots
        // (GET /availability/days, one call per month) and the chosen day becomes the first day of the strip.
        const otherDates = datePicker({ id: "booking-other-date", value: selectedDate, min: todayInRome(),
          loadDays: async (from, to) => (await api.availabilityDays({ ...filters(from), date_to: to })).payload.days,
          onSelect: (value) => { const [year, month, day] = value.split("-").map(Number); baseDate.setFullYear(year, month - 1, day); buildTabs(); tabs.querySelector(".reception-date-tab")?.click(); } });
        otherDates.element.classList.add("reception-other-dates");
        const dateNav = h("div", { className: "reception-date-strip" }, h("button", { className: "icon-button", type: "button", "aria-label": "Date precedenti", onClick: () => { baseDate.setDate(baseDate.getDate()-1); buildTabs(); tabs.querySelector(".reception-date-tab")?.click(); } }, icon("chevron-left")), tabs, h("button", { className: "icon-button", type: "button", "aria-label": "Date successive", onClick: () => { baseDate.setDate(baseDate.getDate()+1); buildTabs(); tabs.querySelector(".reception-date-tab")?.click(); } }, icon("chevron-right")), otherDates.element);
        const resultCard = h("section", { className: "card reception-availability-card" }, h("div", { className: "reception-section-title" }, h("div", {}, h("h2", { text: "Prime disponibilità" }), h("p", { className: "muted", text: "Seleziona una data e scegli l’orario più adatto." }))), dateNav, list, selectedBar, continueHint, h("div", { className: "reception-availability-actions" }, h("button", { className: "button button--secondary", type: "button", onClick: () => { slots.hidden = true; bookingLayout.hidden = false; setStep(2); } }, icon("arrow-left"), h("span", { text: "Torna indietro" })), h("button", { className: "button", type: "button", onClick: () => { if (chosenSlot) { continueHint.hidden = true; renderReview(chosenSlot); } else { continueHint.hidden = false; continueHint.focus(); } } }, h("span", { text: "Continua" }), icon("arrow-right"))));
        slots.hidden = false; slots.replaceChildren(summary, resultCard); renderSlotRows(items); setStep(3); setPageCopy("Nuova prenotazione", "Segui i passaggi per prenotare una visita per il paziente.");
      };
      const focusResults = () => { const heading = slots.querySelector("h2"); if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); } };   // C11-QA Q-05
      const resetBooking = () => {
        chosenPatient = null; patientSearch.value = ""; patientResults.replaceChildren(); renderPatientPreview();
        for (const control of [serviceSelect, locationSelect, practitionerSelect]) control.value = "";
        bookingDate.value = todayInRome(); invalidate(); node.scrollIntoView({ block: "start" }); patientSearch.focus();
      };
      form.onsubmit = async (event) => {
        event.preventDefault();
        const invalid = validationSummary(form);
        if (!chosenPatient) {
          patientError.hidden = false; patientSearch.setAttribute("aria-invalid", "true");
          patientSearch.setAttribute("aria-describedby", "booking-patient-hint booking-patient-error");
          if (!invalid) patientSearch.focus();
          return;
        }
        if (invalid) return;
        scheduling.invalidateSlot();
        slots.hidden = false;
        slots.replaceChildren(loadingState("Ricerca disponibilità…"));
        setStep(3);
        const requested = filters();
        try {
          let found = await scheduling.search(requested);
          let displayedDay = requested.date_from;
          if (!found.length) {
            const first = await scheduling.first({ ...requested, date_to: addCivilDays(requested.date_from, 7) });
            if (first) {
              displayedDay = dayInRome(new Date(first.starts_at));
              found = await scheduling.search(filters(displayedDay));
            }
          }
          bookingDate.value = displayedDay;
          showSlots(found, displayedDay);
          slots.scrollIntoView({ block: "start" });
          focusResults();
        } catch (error) {
          if (error.name !== "AbortError") { slots.replaceChildren(serviceError(error)); focusResults(); }
        }
      };
      body.replaceChildren(stepper, bookingLayout, slots, review);
    } catch (error) { body.replaceChildren(serviceError(error)); }
  })();
  return node;
}
export function receptionAppointment({ id, reception, scheduling, api, store }) {
  const node = main("page-main reception-page reception-appointment-page", "Dettaglio appuntamento", "Gestisci l’accoglienza e le azioni amministrative della visita.");
  const pageHeaderNode = node.querySelector(".page-header");
  node.querySelector(".page-header")?.before(h("a", { className: "reception-back-link", href: "/app/reception/agenda", "data-route": true }, icon("arrow-left"), h("span", { text: "Agenda" })));
  const body = h("section", {}, loadingState()); node.append(body);
  // C03-F32: the catalog is read once per page, not again after every command.
  let catalogRequest = null;
  const catalogOnce = () => (catalogRequest ??= allCatalog(api, { includeRooms: true }).catch((error) => { catalogRequest = null; throw error; }));
  // C03-F12/F13/F14: the outcome of a command is announced and receives focus once its dialog has closed.
  let notice = null;
  const report = (title, text) => { notice = { title, text }; };
  const focusNotice = () => {
    const target = body.querySelector(".reception-action-notice"); if (!target) return;
    const open = document.querySelector("#overlay-root dialog[open]");
    if (open) open.addEventListener("close", () => { if (target.isConnected) target.focus(); }, { once: true });
    else target.focus();
  };
  const load = async () => {
    try {
      const row = await scheduling.load(id); const patient = await reception.loadPatient(row.patient_public_id); const catalog = await catalogOnce();
      const location = catalog.locations.find((item) => item.public_id === row.location_public_id); const practitioner = catalog.practitioners.find((item) => item.public_id === row.practitioner_public_id); const service = catalog.services.find((item) => item.public_id === row.service_public_id); const parts = appointmentLongParts(row.starts_at);
      const now = Date.now();
      const canCheckIn = store.hasCapability("appointment.check_in");
      const actions = appointmentActions(row, { actor: "RECEPTION", canManage: store.hasCapability("appointment.manage"), canCheckIn, now, patientActive: patient.status === "ACTIVE" });
      const closure = closureState(row);
      pageHeaderNode?.querySelector("h1")?.replaceChildren(row.service_name || "Visita"); const intro = pageHeaderNode?.querySelector(".page-intro"); if (intro) intro.textContent = "Dettagli dell’appuntamento";
      pageHeaderNode?.querySelector(".reception-header-status")?.remove(); pageHeaderNode?.firstElementChild?.append(h("span", { className: "reception-header-status" }, statusBadge(receptionStatusCode(row))));
      const roomLabel = row.room_name || catalog.roomLabels.get(row.room_public_id) || "Non indicato";
      const patientName = `${patient.first_name} ${patient.last_name}`;
      // C11-QA Q-03: the masked fiscal code tells two patients with the same name and date of birth apart at check-in.
      const visitSummary = [["Paziente", [patientName, staffPatientIdentity(patient)].filter(Boolean).join(" · ")], ["Visita", row.service_name || "Visita"], ["Data e ora", dateTime(row.starts_at)], ["Sede", location?.name || "Sede assegnata"]];
      const outcome = notice; notice = null;
      const noticeNode = outcome ? h("section", { className: "reception-checkin-success reception-action-notice", role: "status", tabindex: "-1" }, h("span", { className: "reception-checkin-success__icon" }, icon("circle-check-big")), h("div", {}, h("strong", { text: outcome.title }), h("p", { text: outcome.text }))) : null;
      const statusSuccess = !noticeNode && row.status === "CHECKED_IN" && !row.clinical_access_invalidated ? h("section", { className: "reception-checkin-success", role: "status", tabindex: "-1" }, h("span", { className: "reception-checkin-success__icon" }, icon("circle-check-big")), h("div", {}, h("strong", { text: "Check-in registrato" }), h("p", { text: "Presenza registrata: la visita è ora disponibile nel flusso assistenziale previsto." }))) : null;
      const summaryCard = h("article", { className: "card reception-appointment-summary reception-appointment-summary--mockup" }, h("div", { className: "reception-section-title" }, h("h2", { text: "Dati della visita" })), h("div", { className: "reception-appointment-summary-list" },
        patientFactLocal("user-round", "Paziente", patientName),
        patientFactLocal("calendar-days", "Data e ora", `${formatDate(row.starts_at, { dateStyle: "long", timeZone: ROME_TZ })} · ${parts.time}`),
        patientFactLocal("map-pin", "Sede", location?.name || "Sede assegnata")
      ));
      const serviceCard = h("article", { className: "card reception-service-card" },
        h("div", { className: "reception-service-card__head" },
          h("span", { className: "reception-service-card__icon", "aria-hidden": "true" }, icon("activity")),
          h("div", {}, h("h2", { text: "Dettagli operativi" }), service?.description ? h("p", { text: service.description }) : null)),
        h("div", { className: "reception-service-card__facts" },
          patientFactLocal("clock", "Durata prevista", row.duration_minutes ? `${row.duration_minutes} minuti` : "Non indicata"),
          patientFactLocal("euro", "Tariffa", money(row.price_amount, row.price_currency)),
          patientFactLocal("file-text", "Note amministrative", "Nessuna nota"),
          patientFactLocal("door-open", "Stanza", roomLabel),
          patientFactLocal("user-round", "Professionista", practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista assegnato")));
      // C03.1: the timeline is the staff-only server history (`administrative_history`), rendered as text nodes only.
      const timelineEvents = administrativeTimeline(row);
      const stateCard = h("article", { className: "card reception-admin-timeline-card" },
        h("h2", { text: "Cronologia amministrativa" }),
        timelineEvents?.length
          ? h("ol", { className: "reception-admin-timeline" }, ...timelineEvents.map((event) => h("li", { className: event.current ? "is-current" : "" }, h("span", { className: "reception-admin-timeline__dot" }), h("div", {}, h("strong", { text: event.title }), h("p", { text: event.detail })))))
          : h("p", { className: "reception-admin-timeline__note", text: "Cronologia amministrativa non disponibile per questa visita." }));
      const patientCard = h("article", { className: "card reception-appointment-patient" }, h("div", { className: "reception-section-title" }, h("h2", { text: "Paziente" }), h("a", { href: `/app/reception/patients/${patient.public_id}`, "data-route": true }, h("span", { text: "Apri paziente" }), icon("external-link"))), h("div", { className: "reception-patient-hero reception-patient-hero--compact" }, h("span", { className: "reception-avatar reception-avatar--xl", text: `${patient.first_name?.[0] || ""}${patient.last_name?.[0] || ""}`.toUpperCase() }), h("div", {}, h("h3", { text: patientName }), h("p", { text: [formatDate(patient.date_of_birth), receptionAge(patient.date_of_birth)].filter(Boolean).join(" · ") }))), h("dl", { className: "reception-contact-list" }, h("div", {}, icon("mail"), h("dt", { text: "E-mail" }), h("dd", { text: patient.email || "Non disponibile" })), h("div", {}, icon("phone"), h("dt", { text: "Telefono" }), h("dd", { text: patient.phone || "Non disponibile" })), patient.address ? h("div", {}, icon("map-pin"), h("dt", { text: "Indirizzo" }), h("dd", { text: patient.address })) : null));
      const organizationCard = h("article", { className: "card reception-appointment-context" }, h("h2", { text: "Organizzazione" }), h("div", { className: "reception-context-row" }, h("span", { className: "reception-guidance-card__icon" }, icon("building")), h("div", {}, h("strong", { text: location?.name || "Centro Salus" }), h("p", { text: [location?.address, roomLabel !== "Non indicato" ? roomLabel : null].filter(Boolean).join(" · ") || "Sede assegnata" }))), h("div", { className: "reception-context-row" }, h("span", { className: "reception-guidance-card__icon" }, icon("user-round")), h("div", {}, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista assegnato" }))));
      const controls = h("section", { className: "card reception-appointment-actions" }, h("h2", { text: "Azioni" }));
      const actionGrid = h("div", { className: "reception-action-grid" });
      // C10.2.1 EXT-C102-02 (Q-C102-04): after an answer that may have been applied (accepted with an unreadable body, unknown
      // outcome, in progress) no command of this page is sent again before the detail is re-read: every command control is
      // disabled and the only way on is «Verifica lo stato aggiornato» (a GET). Refusals answered before any change keep the page.
      const settleUnknown = (error) => {
        if (!commandSettles(error)) return;
        // review R1021-03: the reschedule panel keeps its own lock (a slot search answering later redraws it still disabled)
        reschedule.setSuspended(VERIFY_FIRST_TEXT);
        for (const part of [summaryCard, closureCard, controls, reschedule].filter(Boolean)) {
          for (const control of part.querySelectorAll("button, input, select")) control.disabled = true;
        }
        if (body.querySelector(".reception-verify-required")) return;
        // final review R1021F-02: one re-read (the busy button takes no second click); the focus then goes to the page heading
        const verify = h("button", { className: "button", type: "button", onClick: async () => {
          setBusy(verify, true); await load();
          const active = document.activeElement;
          if (!active || active === document.body || !active.isConnected) { const heading = pageHeaderNode?.querySelector("h1"); if (heading) { heading.tabIndex = -1; heading.focus(); } }
        } }, icon("rotate-ccw"), h("span", { text: "Verifica lo stato aggiornato" }));
        body.querySelector(".reception-appointment-main")?.prepend(h("section", { className: "card reception-verify-required", role: "status" },
          h("p", { text: `${VERIFY_FIRST_TEXT}: da questa pagina non viene inviato nessun altro comando.` }), verify));
        const open = document.querySelector("#overlay-root dialog[open]");
        if (open) open.addEventListener("close", () => { if (verify.isConnected) verify.focus(); }, { once: true });
      };
      const guarded = async (command) => { try { return await command(); } catch (error) { settleUnknown(error); throw error; } };
      const reschedule = reschedulePanel({ api, scheduling, row, actor: "RECEPTION", catalog, onSettled: (error) => settleUnknown(error), onSuccess: async () => {
        report("Nuovo orario confermato", `La visita è ora fissata per ${dateTime(scheduling.selectedAppointment()?.starts_at)}.`);
        await load();
      } });
      reschedule.classList.add("reception-reschedule-panel");
      const canRegister = actions.includes("check-in");
      if (canRegister) {
        // C03-F16: the server cannot verify identity, so the operator confirms it explicitly.
        const checkIn = h("button", { className: "button", type: "button",
          onClick: () => confirmationDialog({
            title: "Confermare il check-in?",
            message: "Confronta nome, cognome e data di nascita con un documento d’identità del paziente prima di confermare.",
            contextRows: visitSummary,
            acknowledgeLabel: "Ho verificato l’identità del paziente con un documento",
            confirmLabel: "Registra check-in",
            errorMessage: commandDialogFailure,
            retryAfter: (error) => !commandSettles(error),   // C10.2 review B4 / C10.2.1: no second submission of a possibly applied write
            onConfirm: async () => {
              await guarded(() => scheduling.checkIn());
              report("Check-in registrato", `${patientName}: presenza registrata. La visita è ora disponibile nel flusso assistenziale previsto.`);
              await load();
            },
          }),
        }, icon("circle-check-big"), h("span", { text: "Registra check-in" }));
        summaryCard.append(h("div", { className: "reception-primary-action" }, checkIn));
      } else if (row.status === "BOOKED" && canCheckIn) {
        // C03 review R2/R12: say why check-in is not offered (patient not active, future day, past day).
        const hint = visitDayHint(row.starts_at, now);
        const text = !hint && patient.status !== "ACTIVE" ? "Check-in non disponibile: il paziente non risulta attivo. Verifica la scheda del paziente."
          : hint === "future" ? `Il check-in si registra il giorno della visita (${formatDate(row.starts_at, { dateStyle: "long", timeZone: ROME_TZ })}).`
            : hint === "past" ? "La data della visita è passata: il check-in non è più possibile. Puoi registrare l’assenza o spostare la visita." : null;
        if (text) summaryCard.append(h("div", { className: "reception-inline-info" }, icon("info"), h("p", { text })));
      }
      if (actions.includes("rectify-check-in")) {
        // C03.1 F10 / ADR-044 D8: identity, visit and check-in time, consequences, closed reason list; a distinct,
        // non-default action. patient_public_id binds the command to the patient shown here (D1).
        const checkInAt = lastCheckInAt(row);
        const practitionerName = practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista assegnato";
        const rectify = h("button", { className: "button button--danger-outline", type: "button", onClick: () => reasonDialog({
          title: "Rettificare il check-in?",
          message: "Usa la rettifica solo se il check-in è stato registrato per errore. Confronta i dati con il paziente o con la prenotazione corretta prima di confermare.",
          contextRows: [["Paziente", patientName], ["Data di nascita", formatDate(patient.date_of_birth)], ["Orario", dateTime(row.starts_at)], ["Professionista", practitionerName], ["Prestazione", row.service_name || "Visita"], ["Check-in", checkInAt ? dateTime(checkInAt) : "Non disponibile"]],
          consequences: [
            "Il medico perde l’accesso alla visita ottenuto con questo check-in.",
            "L’appuntamento torna «Prenotato» e l’orario resta occupato.",
            "Il check-in si può registrare di nuovo oggi; dopo 15 minuti dall’inizio la visita può risultare assente.",
          ],
          reasons: RECTIFICATION_REASONS, confirmLabel: "Rettifica check-in", danger: true, errorMessage: rectificationFailure,
          onConfirm: async (reason) => {
            await guarded(() => scheduling.rectifyCheckIn(reason, patient.public_id));
            report("Check-in rettificato", "L’appuntamento è tornato «Prenotato»; l’orario resta occupato.");
            await load();
          },
        }) }, icon("rotate-ccw"), h("span", { text: "Rettifica check-in" }));
        summaryCard.append(h("div", { className: "reception-rectify" },
          h("div", { className: "reception-inline-info" }, icon("info"), h("p", { text: "Check-in registrato per errore? Puoi rettificarlo oggi, finché la visita non è avviata e non ha attività cliniche." })),
          h("div", { className: "reception-action-grid" }, rectify)));
      } else if (row.status === "CHECKED_IN" && !row.clinical_access_invalidated) {
        // ADR-044 D2 / ADR-037: after the visit day (or without check-in rights) the path is the responsible Doctor.
        summaryCard.append(h("div", { className: "reception-inline-info" }, icon("info"), h("p", { text: "Check-in registrato per errore? Dopo il giorno della visita la segreteria non può rettificarlo: contatta il medico responsabile, che può invalidare l’accesso clinico." })));
      }
      if (actions.includes("reschedule")) actionGrid.append(h("button", { className: "button button--secondary", type: "button", onClick: () => { reschedule.hidden = !reschedule.hidden; if (!reschedule.hidden) reschedule.querySelector("input")?.focus(); } }, icon("calendar-days"), h("span", { text: "Sposta appuntamento" })));
      if (actions.includes("cancel")) actionGrid.append(h("button", { className: "button button--danger-outline", type: "button", onClick: () => reasonDialog({
        title: "Annullare l’appuntamento?", message: "L’orario tornerà disponibile per altre prenotazioni.", contextRows: visitSummary,
        confirmLabel: "Annulla appuntamento", danger: true,
        onConfirm: async (reason) => { await guarded(() => scheduling.cancel(reason)); report("Appuntamento annullato", "L’orario è di nuovo disponibile per altre prenotazioni."); await load(); },
      }) }, icon("trash"), h("span", { text: "Annulla appuntamento" })));
      if (actions.includes("no-show")) actionGrid.append(h("button", { className: "button button--quiet", type: "button", onClick: () => reasonDialog({
        title: "Registrare l’assenza?", message: "Il paziente risulterà assente alla visita.", contextRows: visitSummary,
        confirmLabel: "Segna assente",
        onConfirm: async (reason) => { await guarded(() => scheduling.noShow(reason)); report("Assenza registrata", `${patientName} risulta assente alla visita.`); await load(); },
      }) }, icon("x"), h("span", { text: "Segna assente" })));
      controls.append(actionGrid.childElementCount ? actionGrid : h("div", { className: "reception-inline-info" }, icon("info"), h("p", { text: "Nessuna azione amministrativa disponibile per lo stato corrente." })));
      // MB-03 / ADR-043 D3: closure of a started visit invalidated by the responsible Doctor.
      const closureCard = closure ? h("section", { className: `card reception-closure-card reception-closure-card--${closure}`, "aria-labelledby": "reception-closure-title" },
        h("h2", { id: "reception-closure-title", text: closure === "closed" ? "Visita chiusa amministrativamente" : "Chiusura amministrativa da completare" }),
        h("p", { text: "Il medico responsabile ha invalidato l’accesso clinico di questa visita già avviata. La visita resta registrata come avvenuta e l’orario non viene riassegnato." }),
        h("p", { text: closure === "closed" ? `Chiusa il ${dateTime(row.administratively_closed_at)}. Per una nuova prestazione crea una nuova prenotazione.` : "Chiudi la pratica indicando il motivo. Per una nuova prestazione crea poi una nuova prenotazione." }),
        h("div", { className: "cluster" },
          actions.includes("close-administratively") ? h("button", { className: "button", type: "button", onClick: () => reasonDialog({
            title: "Chiudere amministrativamente la visita?",
            message: "La visita resta registrata come avvenuta, l’orario non viene riassegnato e il paziente non riceve notifiche.",
            contextRows: visitSummary, confirmLabel: "Chiudi amministrativamente",
            onConfirm: async (reason) => { await guarded(() => scheduling.closeAdministratively(reason)); report("Visita chiusa amministrativamente", "Per una nuova prestazione crea una nuova prenotazione."); await load(); },
          }) }, icon("file-text"), h("span", { text: "Chiudi amministrativamente" })) : null,
          closure === "closed" ? h("a", { className: "button button--secondary", href: "/app/reception/book", "data-route": true, text: "Nuova prenotazione" }) : null)) : null;
      const day = new Intl.DateTimeFormat("en-CA", { timeZone: ROME_TZ }).format(new Date(row.starts_at));
      const agendaHref = `/app/reception/agenda?data=${day}`;
      node.querySelector(".reception-back-link").href = agendaHref;
      const backToAgenda = h("a", { className: "button reception-return-agenda", href: agendaHref, "data-route": true }, icon("arrow-left"), h("span", { text: "Torna all’agenda" }));
      const otherActions = row.status !== "CHECKED_IN" && (!canRegister || actionGrid.childElementCount) ? controls : null;
      const left = h("div", { className: "stack reception-appointment-main" }, summaryCard, closureCard, otherActions, reschedule, serviceCard, stateCard, row.status === "CHECKED_IN" ? backToAgenda : null);
      const right = h("aside", { className: "stack reception-appointment-rail" }, patientCard, row.status === "CHECKED_IN" ? null : organizationCard);
      body.replaceChildren(...[noticeNode || statusSuccess, h("div", { className: "reception-appointment-layout" }, left, right)].filter(Boolean));
      if (noticeNode) focusNotice();
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  const patientFactLocal = (ic, label, value) => h("div", { className: "reception-appointment-summary-row" }, icon(ic), h("span", { className: "reception-appointment-summary-label", text: label }), h("strong", { text: value }));
  load(); return node;
}
export function patientAppointments({ scheduling, api }) {
  const node = main("patient-main patient-appointments-page", "I miei appuntamenti", "Qui trovi tutti i tuoi appuntamenti, prossimi e passati.", [routeButton("/app/patient/book", "+ Prenota una visita")]);
  const body = h("section", { className: "patient-appointments", "aria-live": "polite" }, loadingState()); node.append(body);
  const load = async () => {
    body.replaceChildren(loadingState());
    try {
      const rows = await scheduling.listAll();
      let catalog = null;
      try { catalog = await patientCatalog(api); } catch { /* Catalog enrichment is optional for list readability. */ }
      // C04.1 F32: the list carries service/practitioner/location public ids; names come from the catalogue (no N+1)
      // C04 D5 (C04-F15): three distinct views; past includes cancelled visits, newest first
      const views = appointmentTabs(rows);
      const tabs = h("div", { className: "patient-segmented", role: "group", "aria-label": "Filtra appuntamenti" });
      const sections = h("div", { className: "patient-appointment-sections" });
      const render = (filter = "upcoming") => {
        tabs.querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.filter === filter)));
        sections.replaceChildren();
        for (const [title, group] of views.groups(filter)) {
          const isPast = group === views.past;
          const section = h("section", { className: `patient-appointment-group${isPast ? " patient-appointment-group--past" : ""}` }, h("h2", { text: title }));
          if (!group.length) section.append(emptyState(isPast ? "Nessuna visita passata" : "Nessun prossimo appuntamento", isPast ? "Le visite concluse o annullate compariranno qui." : "Puoi prenotare una nuova visita.", isPast ? null : routeButton("/app/patient/book", "Prenota una visita")));
          for (const row of group) {
            const day = new Date(row.starts_at);
            const service = catalog?.serviceById?.get(row.service_public_id);
            const practitioner = catalog?.practitionerById?.get(row.practitioner_public_id);
            const location = catalog?.locationById?.get(row.location_public_id);
            const tile = h("time", { className: "patient-date-tile", datetime: row.starts_at },
              h("strong", { text: new Intl.DateTimeFormat("it-IT", { day: "numeric", timeZone: ROME_TZ }).format(day) }),
              h("span", { text: new Intl.DateTimeFormat("it-IT", { month: "short", timeZone: ROME_TZ }).format(day).replace(".", "").toUpperCase() }),
              h("small", { text: new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(day) })
            );
            const richFact = (iconName, primary, secondary = null) => h("span", { className: "patient-appointment-row__fact" }, icon(iconName), h("span", {}, h("strong", { text: primary }), secondary ? h("small", { text: secondary }) : null));
            section.append(h("article", { className: "card patient-appointment-row" }, tile,
              h("div", { className: "patient-appointment-row__body" },
                h("div", { className: "patient-appointment-row__heading" }, h("div", {}, h("h3", { text: row.service_name || service?.name || "Visita" }))),
                h("div", { className: "patient-appointment-row__facts" },
                  practitioner ? richFact("user-round", `${practitioner.first_name} ${practitioner.last_name}`) : null,
                  location ? richFact("map-pin", location.name) : null
                )
              ),
              h("div", { className: "patient-appointment-row__status" }, statusBadge(appointmentStatusCode(row, "patient"))),
              h("div", { className: "patient-appointment-row__actions" },
                h("a", { className: "button button--secondary", href: `/app/patient/appointments/${row.public_id}`, "data-route": true, text: "Dettagli" })
              )
            ));
          }
          sections.append(section);
        }
      };
      // "Vedi tutti" was the previous label; CURRENT mockup uses "Tutti" (C04: now a distinct view, upcoming and past).
      for (const [filter, label, count] of [["upcoming", "Prossimi", views.upcoming.length], ["past", "Passati", views.past.length], ["all", "Tutti", rows.length]]) {
        tabs.append(h("button", { className: "patient-segmented__button", type: "button", dataset: { filter }, "aria-pressed": filter === "upcoming" ? "true" : "false", onClick: () => render(filter) }, h("span", { text: `${label} (${count})` })));
      }
      body.replaceChildren(tabs, sections); render("upcoming");
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

export function patientAppointment({ id, scheduling, api, store, signal }) {
  const node = h("main", { className: "patient-main patient-appointment-page visit-detail", id: "main-content", tabindex: "-1" });
  const body = h("section", {}, loadingState()); node.append(body);
  // C10.2 A (D-C101-01 B): the server's patient_change_window decides what is offered. It is re-read by one timer derived
  // from server instants, by a throttled return to the tab and by «Aggiorna». A re-read redraws only the action area: no
  // command is sent, the controller's If-Match ETag is untouched (api.getAppointment, not scheduling.load), and an open
  // change sheet with its values stays as it is; the server re-checks the window on every command.
  // C10.2.1 EXT-C102-01: the timer and the tab return are unattended reads (X-Salus-Background: 1, no idle extension); «Aggiorna»
  // and «Ricarica i dettagli» are the user's reads. EXT-C102-03: `loaded` is what the page was built on; a re-read that differs
  // (changedSince) suspends every command until «Ricarica i dettagli»; `suspension` is the reason shown to an open sheet.
  // C11 P1/P2/P3 (owner mockup 01, defaults 2026-12-21): «Sposta» and «Annulla» open the bottom sheet (patient-change-sheet.mjs);
  // the detail shows «Sede» only (no room, B-01); no help block (C11-QA phase 3).
  let timer = null; let automaticReads = 0; let lastReturnRead = -Infinity; let refreshControls = null;
  let loaded = null; let suspension = null; let suspensionAction = null; let carried = null; let reloading = false; let sheet = null; let focusAfterSheet = null;
  const stopTimer = () => { if (timer !== null) { clearTimeout(timer); timer = null; } };
  signal?.addEventListener("abort", stopTimer, { once: true });
  signal?.addEventListener("abort", () => sheet?.close(), { once: true });        // the sheet does not outlive the route
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !refreshControls || signal?.aborted) return;
    const at = performance.now(); if (at - lastReturnRead < PATIENT_WINDOW_LIMITS.returnThrottleMs) return;
    lastReturnRead = at; refreshControls({ background: true });
  }, signal ? { signal } : undefined);
  // C04-F40: a completed reschedule/cancellation is confirmed by a focused notice above the refreshed detail.
  const load = async (notice) => {
    const before = loaded?.starts_at;        // D-FIG-39: the start the move began from (the reading the sheet was opened on)
    // D-FIG-37/39 (REGOLE 4.13): an outcome is a specific status box, never the generic left-bordered banner
    const outcomeBox = (title, from, to) => h("div", { className: "visit-detail__state visit-detail__state--moved", role: "status" }, icon("circle-check-big"),
      h("div", { className: "visit-detail__state-text" }, h("strong", { text: title }),
        from && to && from !== to ? h("p", { className: "visit-detail__compare" }, h("span", { className: "visit-detail__compare-label", text: "Prima" }), h("span", { text: dateTime(from) }),
          icon("arrow-right"), h("span", { className: "visit-detail__compare-label", text: "Ora" }), h("strong", { text: dateTime(to) })) : null));
    try {
      const row = await scheduling.load(id);
      loaded = { version: row.version, etag: row.etag, starts_at: row.starts_at, status: row.status }; suspension = null;
      let catalog = null; try { catalog = await patientCatalog(api); } catch { /* Detail remains usable without catalog labels. */ }
      const facts = visitFacts(row, catalog);
      const cancelled = row.status === "CANCELLED";
      const box = visitDateBox(row.starts_at); const when = appointmentLongParts(row.starts_at);
      const back = h("a", { className: "patient-back-link visit-detail__back", href: "/app/patient/appointments", "data-route": true }, icon("arrow-left"), h("span", { text: "I miei appuntamenti" }));
      // owner default 2: the cancellation instant is not in the Patient reading (B-02), so the banner carries no date or time
      const state = cancelled ? h("div", { className: "visit-detail__state" }, icon("calendar-x"), h("span", { text: "Visita annullata" })) : null;
      const badge = row.status === "BOOKED" ? h("span", { className: "visit-detail__pill", dataset: { status: row.status }, text: "Prenotata" })
        : cancelled ? h("span", { className: "visit-detail__pill visit-detail__pill--neutral", dataset: { status: row.status }, text: "Annullata" })
          : statusBadge(appointmentStatusCode(row, "patient"));
      const hero = h("div", { className: "visit-detail__hero" },
        h("div", { className: "visit-detail__date", "aria-hidden": "true" }, h("span", { className: "visit-detail__weekday", text: box.weekday }),
          h("span", { className: "visit-detail__day", text: box.day }), h("span", { className: "visit-detail__month", text: box.monthYear })),
        h("div", { className: "visit-detail__heading" }, h("h1", { text: row.service_name }),
          h("p", { className: "sr-only", text: `${when.date}, ore ${when.time}` }),
          h("div", { className: "visit-detail__meta" }, badge, h("span", { className: "visit-detail__time", "aria-hidden": "true" }, icon("clock"), h("span", { text: when.time })))));
      const fact = (label, value) => (value ? h("div", { className: "visit-detail__fact" }, h("p", { className: "visit-detail__label", text: label }), h("p", { className: "visit-detail__value", text: value })) : null);
      const pair = [fact("Durata", facts.duration), fact("Tariffa", facts.price)].filter(Boolean);
      const factsCard = h("section", { className: "visit-detail__facts", "aria-labelledby": "visit-detail-facts" },
        h("h2", { className: "sr-only", id: "visit-detail-facts", text: "Dettagli appuntamento" }),
        fact("Professionista", facts.practitioner), fact("Sede", facts.site),
        pair.length ? h("div", { className: `visit-detail__pair${pair.length === 1 ? " is-single" : ""}` }, ...pair) : null);
      const tip = cancelled ? null : row.status === "CHECKED_IN" && row.clinical_access_invalidated ? alertBox("La registrazione di questa visita è stata invalidata dalla struttura e non costituisce documentazione clinica valida. Per informazioni contatta la struttura sanitaria.", "warning")
        : h("div", { className: "visit-detail__tip" }, icon("info"), h("p", { text: "Presentati qualche minuto prima dell’orario previsto." }));
      // C11-QA phase 3: no help block (no site contacts in the API, B-03: it led nowhere).
      const content = h("div", { className: `patient-appointment-detail visit-detail__content${cancelled ? " is-cancelled" : ""}` }, hero, factsCard, tip);
      // C04 D5 (C04-F20): offer only what the server accepts; inside 24 hours the reason is shown as text
      const controls = h("div", { className: "patient-appointment-detail__actions visit-detail__bar" });
      // Q-C102-02 A: one re-read of the eligibility after BOOKING_WINDOW_CLOSED (the blocked Confirm makes it one per sheet)
      const windowClosed = () => { setSuspension(patientAppointmentError({ code: "BOOKING_WINDOW_CLOSED" })); refreshControls(); };
      const openChange = (kind, trigger, initial = null) => {
        const mine = patientChangeSheet({ kind, api, scheduling, row, catalog, today: todayInRome(), trigger, initial, isSuspended: () => suspension,
          onWindowClosed: windowClosed, onStale: () => refreshControls(), errorText: patientDialogError, retryAllowed: patientRetryAfter, suspendedError,
          onRescheduled: () => load("Appuntamento spostato"),
          onCancelled: () => load("Appuntamento annullato."),
          // the notice of a completed command takes the focus once the sheet is gone (the page behind a modal is inert)
          onClose: () => { if (sheet === mine) sheet = null; const done = focusAfterSheet; focusAfterSheet = null; if (done?.isConnected) done.focus(); } });
        sheet = mine; sheet.setSuspended(suspension, suspensionAction);
      };
      const live = h("p", { className: "sr-only", role: "status" });
      let drawn = false;
      const setSuspension = (reason, action = null) => {
        const next = reason || null; const changed = next !== suspension; suspension = next; suspensionAction = next ? action : null;
        sheet?.setSuspended(next, suspensionAction);
        if (drawn && changed && next) live.textContent = next;      // a change after the first drawing is announced once
      };
      // «Ricarica i dettagli»: a normal read of everything (detail, version, ETag via scheduling.load, actions); the chosen day stays
      // review R1021-04/06: one reload at a time (a double click reads once and keeps the values); the focus goes to the new detail
      const reloadDetails = async (event) => {
        if (reloading) return; reloading = true; setBusy(event?.currentTarget, true);
        carried = sheet?.values() ?? null; const previous = sheet;      // it stays open (busy button) until the new reading
        try { await load(); } finally { reloading = false; }
        const again = carried; carried = null;
        const trigger = again?.open ? body.querySelector(again.kind === "annulla" ? ".visit-detail__cancel" : ".visit-detail__move") : null;
        if (previous) previous.close();                                  // the sheet of the old reading never sends a command
        if (trigger) { openChange(again.kind, trigger, again); return; }
        if (document.activeElement && document.activeElement !== document.body && document.activeElement.isConnected) return;
        const heading = body.querySelector(".patient-appointment-detail h2");
        if (heading) { heading.tabIndex = -1; heading.focus(); } else body.querySelector("button")?.focus();   // the retry of a failed read
      };
      const moveButton = h("button", { className: "button visit-detail__move", type: "button", "aria-label": "Sposta appuntamento", onClick: (event) => openChange("sposta", event.currentTarget) }, icon("calendar-days"), h("span", { text: "Sposta" }));
      const cancelButton = h("button", { className: "button button--danger visit-detail__cancel", type: "button", "aria-label": "Annulla appuntamento", onClick: (event) => openChange("annulla", event.currentTarget) }, icon("trash"), h("span", { text: "Annulla" }));
      const bookAgain = cancelled && store.hasCapability("appointment.create") ? h("a", { className: "button visit-detail__book", href: "/app/patient/book", "data-route": true }, icon("calendar-plus"), h("span", { text: "Prenota una nuova visita" })) : null;
      const renderControls = (row) => {         // the row of this reading (first load or a re-read), never the browser clock
        stopTimer();
        const stale = staleSeen;
        const changeWindow = stale ? { allowed: false, reason: PATIENT_STALE_TEXT, unknown: false, refreshInMs: null } : patientChangeWindow(row);
        const actions = changeWindow.allowed ? appointmentActions(row, { actor: "PATIENT", canManage: store.hasCapability("appointment.create") }) : [];
        const hadFocus = controls.contains(document.activeElement);
        const note = changeWindow.reason ? h("p", { className: "patient-appointment-detail__note", role: "note", tabindex: "-1" }, icon("info"), h("span", { text: changeWindow.reason })) : null;
        const retry = stale ? h("button", { className: "button", type: "button", onClick: reloadDetails }, icon("rotate-ccw"), h("span", { text: "Ricarica i dettagli" }))
          : changeWindow.unknown ? h("button", { className: "button button--secondary", type: "button", onClick: () => refreshControls() }, icon("rotate-ccw"), h("span", { text: "Aggiorna" })) : null;
        const children = [note, retry, actions.includes("reschedule") ? moveButton : null, actions.includes("cancel") ? cancelButton : null, stale ? null : bookAgain].filter(Boolean);
        const focused = document.activeElement; const before = [...controls.children];
        const openDialog = document.querySelector("#overlay-root dialog[open]");
        // review F1: an unchanged action area is left in place (re-inserting a node drops its focus in Chromium)
        if (before.length !== children.length || before.some((child, index) => child !== children[index])) controls.replaceChildren(...children);
        controls.hidden = !children.length;
        controls.classList.toggle("has-pair", Boolean(children.includes(moveButton) && children.includes(cancelButton)));
        node.classList.toggle("has-action-bar", !controls.hidden);
        const fallback = retry || note || children[0];
        if (hadFocus && !controls.contains(document.activeElement)) (children.includes(focused) ? focused : fallback)?.focus();   // the focused command was withdrawn
        // review F2: a dialog opened from a command that this reading withdrew returns the focus here when it closes
        if (openDialog && before.some((child) => child.tagName === "BUTTON" && !children.includes(child))) {
          openDialog.addEventListener("close", () => {
            const current = document.activeElement;
            if ((!current || current === document.body || !current.isConnected) && fallback?.isConnected) fallback.focus();
          }, { once: true });
        }
        setSuspension(changeWindow.allowed ? null : changeWindow.reason || "La visita non si può più spostare o annullare online.",
          stale ? { label: "Ricarica i dettagli", run: reloadDetails } : changeWindow.unknown ? { label: "Aggiorna", run: () => refreshControls() } : null);
        if (changeWindow.refreshInMs !== null && automaticReads < PATIENT_WINDOW_LIMITS.maxAutomaticReads) {
          timer = setTimeout(() => { timer = null; automaticReads += 1; refreshControls({ background: true }); }, changeWindow.refreshInMs);
        }
      };
      let reads = 0; let staleSeen = false;
      refreshControls = async ({ background = false } = {}) => {
        const mine = ++reads;          // review F3: only the latest re-read is drawn; an older answer arriving later is ignored
        let fresh; let freshEtag = null;
        try { const result = await api.getAppointment(id, { background }); fresh = result.payload.data; freshEtag = result.headers?.get?.("ETag") ?? null; }
        catch { fresh = { ...row, patient_change_window: undefined }; }   // no reliable answer: «Aggiorna»
        // review R1021-12: a reading equal to what this page's own command just returned is not a change made by someone else
        const own = scheduling.selectedAppointment();
        const stale = changedSince(loaded, fresh, freshEtag) && (!own || changedSince(own, fresh, freshEtag));
        // once the reading is superseded only «Ricarica i dettagli» makes the page coherent again (renderControls reads staleSeen)
        if (mine === reads) staleSeen = staleSeen || stale;
        if (mine === reads && !signal?.aborted && controls.isConnected) renderControls(fresh);
      };
      renderControls(row); drawn = true;
      body.replaceChildren(...[back, state, content, controls, live].filter(Boolean));
      if (notice) { const done = cancelled && state ? state : outcomeBox(notice, before, row.starts_at); done.tabIndex = -1; done.classList.add("visit-detail__notice");
        done.setAttribute("role", "status"); if (done !== state) body.insertBefore(done, content);
        done.scrollIntoView?.({ block: "start" }); focusAfterSheet = sheet ? done : null;     // a sheet still open keeps the focus
        setTimeout(() => { if (done.isConnected) done.focus(); }, 0); }
    } catch (error) { body.replaceChildren(...(notice ? [outcomeBox(notice)] : []), serviceError(error, () => load(notice))); }
  };
  load(); return node;
}

export function patientReports({ api }) {
  // C11 (owner mockup 02_paziente_referti_v2, 2026-12-21): filters «Periodo» and «Tipo», list grouped by month.
  const node = main("patient-main report-archive", "Referti", "");
  const body = h("section", { className: "report-archive__body" }, loadingState()); node.append(body);
  const empty = (title, message, action) => h("div", { className: "report-archive__empty", role: "status" }, icon("file-text"), h("h2", { text: title }), h("p", { text: message }), action);
  const load = async () => {
    body.replaceChildren(loadingState());
    try {
      const data = await collectAllPages((page, size) => api.listReports(page, size));
      const rows = data.items.filter((row) => ["FINAL", "AMENDED", "ENTERED_IN_ERROR"].includes(row.status)).map((row) => ({ ...row, day: dayInRome(new Date(row.created_at)) }));
      if (!rows.length) {
        body.replaceChildren(empty("Nessun referto disponibile", "Quando un referto finalizzato sarà disponibile, lo troverai qui.",
          h("a", { className: "button button--quiet", href: "/app/patient/home", "data-route": true, text: "Torna alla Home" })));
        return;
      }
      const type = h("select", { id: "report-type", name: "type", onChange: () => render() }, h("option", { value: "", text: "Tutti i tipi" }),
        ...[...new Set(rows.map((row) => row.report_type).filter(Boolean))].map((code) => h("option", { value: code, text: reportTitle({ report_type: code }) })));
      const period = reportPeriodField({ id: "report-period", labelId: "report-period-label", today: todayInRome(),
        oldest: rows.reduce((day, row) => (row.day < day ? row.day : day), rows[0].day), rows: () => filterReports(rows, {}, type.value), onChange: () => render() });
      const count = h("p", { role: "status" });
      const resetFilters = () => { period.reset(); type.value = ""; render(); period.element.focus(); };
      const reset = h("button", { className: "button button--quiet", type: "button", text: "Azzera filtri", onClick: resetFilters });
      const found = h("div", { className: "report-archive__found" }, count, reset);
      const list = h("div", { className: "report-archive__list" });
      const reportRow = (row) => {
        // C04-F43: the list is built from the summary only; reading every report here filled the Patient access log with
        // consultations never made (N+1). Version and attachments are on the detail page (C04-F17: never the lock counter).
        // C04 D6 (C04-F23): the badge uses the same words as the «Stato» field.
        // The Patient summary says that a report is invalidated, not when: the row states only that it is no longer valid.
        const badge = statusBadge(row.status); badge.textContent = reportStatusText(row.status);
        badge.id = `report-status-${row.public_id}`;
        const service = reportServiceLabel(row); const date = new Date(row.created_at);
        const part = (options) => new Intl.DateTimeFormat("it-IT", { ...options, timeZone: ROME_TZ }).format(date);
        return h("li", { className: "report-archive__row" },
          h("time", { className: "report-archive__day", id: `report-day-${row.public_id}`, datetime: row.day }, h("strong", { "aria-hidden": "true", text: part({ day: "numeric" }) }), h("small", { "aria-hidden": "true", text: part({ weekday: "short" }) }),
            h("span", { className: "sr-only", text: part({ weekday: "long", day: "numeric", month: "long", year: "numeric" }) })),
          h("h3", { id: `report-title-${row.public_id}`, text: reportTitle(row) }), service ? h("p", { className: "report-archive__service", text: service }) : null, badge,
          row.status === "ENTERED_IN_ERROR" ? h("p", { className: "report-archive__invalid", text: "Non più valido" }) : null,
          h("a", { className: "button button--quiet", href: `/app/patient/reports/${row.public_id}`, "data-route": true,
            "aria-describedby": ["title", "day", "status"].map((part) => `report-${part}-${row.public_id}`).join(" ") }, h("span", { text: "Apri" }), icon("arrow-right")));
      };
      const render = () => {
        const visible = filterReports(rows, period.value, type.value);
        count.textContent = visible.length === 1 ? "1 referto" : `${visible.length} referti`;
        reset.hidden = !(period.value.from || type.value); found.hidden = !visible.length;
        if (!visible.length) {
          const what = type.value ? `Nessun «${reportTitle({ report_type: type.value })}»` : "Nessun referto";
          list.replaceChildren(empty(`${what} in questo periodo`, "Prova con un periodo più ampio.", h("button", { className: "button button--quiet", type: "button", text: "Azzera filtri", onClick: resetFilters })));
          return;
        }
        list.replaceChildren(...groupByMonth(visible).map(([month, items]) => h("section", { className: "report-archive__month" }, h("h2", { text: monthTitle(month) }), h("ul", {}, ...items.map(reportRow)))));
      };
      body.replaceChildren(
        h("div", { className: "report-archive__filters" },
          h("div", { className: "report-archive__field" }, h("span", { id: "report-period-label", text: "Periodo" }), period.element),
          h("div", { className: "report-archive__field" }, h("label", { for: "report-type", text: "Tipo" }), h("div", { className: "report-archive__select" }, type, icon("chevron-down")))),
        h("p", { className: "report-archive__note", text: "Un referto invalidato resta in elenco ma non è più valido. Per dubbi, chiedi al tuo medico o alla segreteria." }),
        found, list);
      render();
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

function privacyTable(columns, rows) {
  const table = h("table", { className: "data-table patient-privacy-table" }, h("thead", {}, h("tr", {}, ...columns.map((label) => h("th", { scope: "col", text: label })))), h("tbody"));
  for (const row of rows) table.tBodies[0].append(h("tr", {}, ...row.map((cell, index) => h("td", { dataset: { label: columns[index] || "Dato" } }, cell instanceof Node ? cell : String(cell ?? "Non disponibile")))));
  return h("div", { className: "table-wrap patient-privacy-table-wrap" }, table);
}

export function patientPrivacy({ api }) {
  const node = h("main", { className: "patient-main patient-privacy-page", id: "main-content", tabindex: "-1" });
  const backToProfile = h("a", { className: "patient-back-link patient-privacy-back-link", href: "/app/patient/profile", "data-route": true }, icon("arrow-left"), h("span", { text: "Profilo" }));
  const noticeCard = h("section", { className: "card patient-privacy-notice" }, h("h2", { text: "Informativa privacy" }));
  const noticeBody = h("div", { className: "patient-privacy-notice__content" }, loadingState());
  noticeCard.append(noticeBody);

  async function loadNotice() {
    try {
      const notice = await api.getCurrentPrivacyNotice();
      if (!notice) {
        noticeBody.replaceChildren(h("p", { text: "Nessuna informativa pubblicata." }));
        return;
      }
      const action = h("button", { className: "button patient-privacy-notice__action", type: "button", onClick: (event) => {
        const dialog = h("dialog", { className: "dialog patient-privacy-notice-dialog", "aria-label": "Informativa privacy" },
          h("div", { className: "dialog__header" }, h("h2", { text: "Informativa privacy" }), h("button", { className: "icon-button", type: "button", "aria-label": "Chiudi", onClick: () => dialog.close() }, icon("x"))),
          h("div", { className: "dialog__body" }, h("p", { text: notice.body || "Nessun contenuto disponibile." })));
        mountDialog(dialog, event.currentTarget);
      } }, icon("file-text"), h("span", { text: "Leggi informativa" }));
      noticeBody.replaceChildren(
        h("span", { className: "patient-round-icon patient-round-icon--large", "aria-hidden": "true" }, icon("file-text")),
        h("div", { className: "patient-privacy-notice__summary" }, h("strong", { text: "Informativa attuale" }),
          h("span", { className: "muted", text: "Versione " + notice.version_code }),
          notice.published_at ? h("span", { className: "muted", text: "Pubblicata il " + formatDate(notice.published_at) }) : null),
        h("p", { className: "patient-privacy-notice__body", text: notice.body || "Nessun contenuto disponibile." }), action);
    } catch (error) { noticeBody.replaceChildren(serviceError(error, loadNotice)); }
  }

  function history({ title, scope, label, loadPage, columns, renderRow, footnote = null, toolbar = null, countText = null }) {
    const heading = h("h2", { tabindex: "-1", text: title });
    const items = h("div", { "aria-live": "polite" }, loadingState());
    const section = h("section", { className: "card patient-privacy-section" }, heading, h("p", { className: "muted", text: scope }),
      toolbar ? toolbar(() => load(1)) : null, items,
      footnote ? h("p", { className: "muted patient-privacy-footnote", text: footnote }) : null);
    let generation = 0;
    const load = async (page = 1) => {
      const current = ++generation;
      items.setAttribute("aria-busy", "true");
      try {
        const result = await loadPage(page, PAGE_SIZE);
        if (current !== generation) return;
        const data = normalizePage(result.payload, page);
        const go = (next) => {
          heading.focus();
          load(next);
        };
        const controls = pagination({ page: data.page, hasNext: data.hasNext,
          onPrevious: () => go(data.page - 1), onNext: () => go(data.page + 1) });
        controls.setAttribute("aria-label", label);
        const count = h("p", { text: countText ? countText(data.total) : data.total === 1 ? "1 registrazione consultabile" : data.total + " registrazioni consultabili" });
        const table = data.items.length ? privacyTable(columns, data.items.map(renderRow)) : emptyState("Nessuna registrazione", "Lo storico è vuoto.");
        items.replaceChildren(count, controls, table);
      } catch (error) {
        if (current === generation) items.replaceChildren(serviceError(error, () => load(page)));
      } finally {
        if (current === generation) items.removeAttribute("aria-busy");
      }
    };
    load();
    return section;
  }

  const consents = history({
    title: "I miei consensi", scope: "Decisioni registrate per il tuo profilo.", label: "Paginazione consensi",
    loadPage: api.listOwnConsents, columns: ["Data", "Finalità", "Decisione", "Stato"], footnote: PURPOSE_NOTE,
    renderRow: (row) => {
      // C04 D9 (C031-BL-P2): state from the API current / superseded flags, purpose as recorded (OPEN-01)
      const view = consentRowView(row);
      return [
        formatDate(row.recorded_at, { dateStyle: "medium", timeZone: ROME_TZ }),
        h("div", { className: "patient-privacy-purpose" }, h("strong", { text: view.purpose }), h("small", { text: view.notice }),
          view.note ? h("small", { text: view.note }) : null),
        h("span", { className: "patient-access-result", text: view.decision }),
        h("span", { className: `patient-consent-state patient-consent-state--${view.tone}`, text: view.state }),
      ];
    },
  });
  let actor = ACCESS_LOG_FILTERS[0].value;
  const accesses = history({
    title: "Accessi ai miei dati", scope: "Accessi consultabili per il tuo profilo. Identità degli operatori e dettagli tecnici restano riservati.",
    label: "Paginazione accessi", loadPage: (page, size) => api.listOwnAccessLog(page, size, actor), columns: ["Data", "Chi", "Attività"],
    countText: (total) => accessCountText(total, actor),
    // C04.1 F49: Operatori (default) / Personali / Tutti, filtered by the server before count and paging; a change restarts from page 1
    toolbar: (reload) => {
      const group = h("div", { className: "patient-segmented patient-access-filter", role: "group", "aria-label": "Filtra accessi" });
      for (const filter of ACCESS_LOG_FILTERS) {
        group.append(h("button", { className: "patient-segmented__button", type: "button", "aria-pressed": String(filter.value === actor),
          dataset: { filter: filter.value }, text: filter.label, onClick: () => {
            if (filter.value === actor) return;
            actor = filter.value;
            group.querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.filter === actor)));
            reload();
          } }));
      }
      return group;
    },
    renderRow: (row) => {
      // C04 D9: role and activity come from the API actor_role / event_code; own reads are labelled, never hidden
      const view = accessRowView(row);
      return [formatDate(row.occurred_at, { dateStyle: "long", timeStyle: "short", timeZone: ROME_TZ }),
        h("span", { className: "patient-access-subject" }, icon(view.icon), h("span", { text: view.subject })),
        h("span", { text: view.activity })];
    },
  });
  node.append(backToProfile, pageHeader("Privacy", "Consulta informativa, decisioni e accessi ai tuoi dati."),
    h("div", { className: "stack patient-privacy" }, noticeCard, consents, accesses));
  loadNotice();
  return node;
}

export function notificationsPage({ api, session, signal }) {
  const isReception = session?.active_role?.role_code === "RECEPTION";
  const role = session?.active_role?.role_code;
  // C04 D7 (C04-F21): the Patient gets the same full page (search, state filter, order, pagination) in its own shell.
  const isPatient = role === "PATIENT";
  const node = isReception ? main("page-main reception-page reception-notifications-page", "Notifiche", "Comunicazioni del tuo account.")
    : isPatient ? main("patient-main patient-notifications-page", "Notifiche", "Le comunicazioni sui tuoi appuntamenti e referti.")
      : main("page-main", "Notifiche", "Comunicazioni del tuo account.");
  const body = h("section", { className: "stack", "aria-live": "polite" }, loadingState());
  if (!isReception && !isPatient) {
    const load = async (page = 1) => {
      try {
        const { payload } = await api.listNotifications({ page, page_size: PAGE_SIZE });
        const data = normalizePage(payload, page);
        const list = h("div", { className: "notification-list" });
        for (const row of data.items) {
          const article = h("article", { className: row.state === "UNREAD" ? "notification-item notification-item--unread" : "notification-item" },
            h("div", { className: "cluster cluster--between" }, h("strong", { text: row.title }), statusBadge(row.state)),
            h("p", { text: row.message }));
          if (row.state === "UNREAD") {
            const button = h("button", { className: "button button--quiet", type: "button", text: "Segna come letta",
              onClick: async () => {
                setBusy(button, true);
                try {
                  await api.markNotificationRead(row.public_id, '"notification:' + row.public_id + ':' + row.version + '"');
                  document.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
                } catch {
                  article.append(alertBox("Impossibile confermare l’aggiornamento. Riprova.", "danger"));
                } finally { setBusy(button, false); }
              },
            });
            article.append(button);
          }
          list.append(article);
        }
        body.replaceChildren(data.items.length ? list : emptyState("Nessuna notifica", role === "AUDITOR"
          // C09: no event of the outbox is addressed to the Auditor (app/v2/notifications/worker.py), so the page says why it is empty.
          ? "Per il ruolo Auditor non sono previste notifiche automatiche: gli eventi si consultano nel Registro audit." : "Non ci sono nuove comunicazioni."), pageControls(data, load));
      } catch (error) { body.replaceChildren(serviceError(error, () => load(page))); }
    };
    node.append(body);
    document.addEventListener(NOTIFICATIONS_CHANGED, () => load(), { signal });
    load();
    return node;
  }

  const search = h("input", { id: "notification-search", type: "search", maxlength: 160, placeholder: "Cerca nelle notifiche" });
  const sort = h("select", { id: "notification-sort" }, h("option", { value: "desc", text: "Più recenti" }), h("option", { value: "asc", text: "Meno recenti" }));
  const markAll = h("button", { className: "button button--secondary reception-notification-mark-all", type: "button", disabled: true, text: "Segna tutte come lette" });
  const feedback = h("div", { role: "status" });
  const unreadCount = h("strong", { text: "—" });
  const totalCount = h("strong", { text: "—" });
  const counters = h("div", { className: "reception-notification-counts" },
    h("div", {}, unreadCount, h("span", { text: "Non lette" })),
    h("div", {}, totalCount, h("span", { text: "Totali" })));
  const filters = h("div", { className: "reception-notification-tabs", role: "group", "aria-label": "Filtra notifiche" });
  let state;
  let submittedQuery;
  let busy = false;
  let generation = 0;
  let page = 1;
  for (const [value, label] of [[undefined,"Tutte"],["UNREAD","Non lette"],["READ","Lette"]]) {
    const button = h("button", { className: "reception-notification-tab", type: "button", "aria-pressed": String(value === state),
      onClick: () => {
        state = value;
        for (const item of filters.children) item.setAttribute("aria-pressed", String(item === button));
        load();
      },
      text: label,
    });
    filters.append(button);
  }
  // C03-F27: the search button sits next to its field; filters and order share one row; status lives in the rail.
  const form = h("form", { className: "reception-notification-controls", role: "search", "aria-label": "Cerca e filtra le notifiche" },
    h("div", { className: "reception-notification-controls__top" },
      h("label", { for: "notification-search", className: "sr-only", text: "Cerca nelle notifiche" }),
      h("span", { className: "reception-notification-search" }, icon("search"), search),
      h("button", { className: "button button--secondary", type: "submit", text: "Cerca" })),
    h("div", { className: "reception-notification-controls__bottom" }, filters,
      h("label", { for: "notification-sort", className: "reception-notification-order" }, h("span", { text: "Ordina per" }), sort)));
  const list = h("div", { className: "reception-notification-list" });
  const results = h("section", { className: "card reception-notification-card", tabindex: "-1", "aria-label": "Risultati notifiche" }, list);

  form.onsubmit = (event) => { event.preventDefault(); submittedQuery = search.value.trim() || undefined; load(); };
  search.addEventListener("search", () => { if (!search.value.trim()) { submittedQuery = undefined; load(); } });
  sort.onchange = () => load();
  markAll.onclick = () => mutate(() => api.markAllNotificationsRead(), 1, true);
  const notificationIconFor = (row) => String(row.type || "").startsWith("APPOINTMENT_") ? "calendar-days" : String(row.type || "").startsWith("PATIENT_") ? "user-round" : String(row.type || "").startsWith("REPORT_") ? "file-text" : "info";
  const notificationToneFor = (row) => String(row.type || "").startsWith("APPOINTMENT_") ? "appointment" : String(row.type || "").startsWith("PATIENT_") ? "patient" : String(row.type || "").startsWith("REPORT_") ? "report" : "system";
  const resourceLabelFor = (row) => ({ APPOINTMENT: "Prenotazioni", PATIENT: "Pazienti", REPORT: "Referti", AGENDA: "Agenda", SYSTEM: "Sistema" }[String(row.resource_type || "").toUpperCase()] || String(row.resource_type || "").replaceAll("_", " "));
  const routeFor = (row) => notificationTarget(row, role);
  const dayKey = (value) => { const d = new Date(value); const now = new Date(); const today = new Intl.DateTimeFormat("en-CA", { timeZone: ROME_TZ }).format(now); const yesterday = new Date(now); yesterday.setDate(yesterday.getDate()-1); const yd = new Intl.DateTimeFormat("en-CA", { timeZone: ROME_TZ }).format(yesterday); const key = new Intl.DateTimeFormat("en-CA", { timeZone: ROME_TZ }).format(d); return key === today ? "Oggi" : key === yd ? "Ieri" : formatDate(value, { dateStyle: "long", timeZone: ROME_TZ }); };
  const mutate = async (operation, targetPage, bulk = false) => {
    if (busy) return;
    busy = true;
    markAll.disabled = true;
    list.setAttribute("inert", "");
    feedback.replaceChildren();
    try {
      const outcome = await operation();
      if (bulk) feedback.textContent = outcome.updated === 1 ? "1 notifica segnata come letta." : outcome.updated ? outcome.updated + " notifiche segnate come lette." : "Nessuna notifica non letta da aggiornare.";
      else feedback.textContent = "Notifica segnata come letta.";
      document.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
    } catch {
      feedback.replaceChildren(alertBox("Impossibile confermare l’aggiornamento. Verifica lo stato e riprova.", "danger"));
    } finally {
      list.removeAttribute("inert");
      busy = false;
      await load(targetPage);
      if (!document.activeElement || document.activeElement === document.body) results.focus();   // C04-F42: the pressed control is gone or disabled
    }
  };
  const load = async (requestedPage = 1) => {
    const current = ++generation;
    const query = { state, q: submittedQuery, sort: sort.value, page: requestedPage, page_size: PAGE_SIZE };
    results.setAttribute("aria-busy", "true");
    try {
      const [filtered, all, unread] = await Promise.all([
        api.listNotifications(query),
        api.listNotifications({ page_size: 1 }),
        api.listNotifications({ state: "UNREAD", page_size: 1 }),
      ]);
      if (current !== generation) return;
      const data = normalizePage(filtered.payload, requestedPage);
      if (!data.items.length && requestedPage > 1) return load();
      page = data.page;
      markAll.disabled = busy || unread.payload.total === 0;
      unreadCount.textContent = unread.payload.total;
      totalCount.textContent = all.payload.total;
      const count = h("p", { text: data.total === 1 ? "1 risultato" : data.total + " risultati" });
      list.replaceChildren(count);
      if (!data.items.length) list.append(emptyState("Nessuna notifica", "Nessun elemento corrisponde ai criteri selezionati."));
      let currentGroup = null;
      for (const row of data.items) {
        const group = dayKey(row.created_at || new Date());
        if (group !== currentGroup) {
          currentGroup = group;
          list.append(h("div", { className: "reception-notification-group" }, h("strong", { text: group })));
        }
        const target = routeFor(row);
        const openAction = target
          ? h("a", { className: "button button--secondary button--compact", href: target, "data-route": true, text: "Apri" })
          : isReception ? h("button", { className: "button button--secondary button--compact", type: "button", disabled: true, title: "Questa notifica non espone una destinazione apribile", text: "Apri" })
            : null;
        // C04-F46: an explicit action with visible text (the three-dot glyph looked like a menu, its name did not match its label,
        // and read rows kept a disabled control that did nothing).
        const markRead = row.state === "UNREAD"
          ? h("button", { className: "button button--quiet button--compact reception-notification__mark-read", type: "button", "aria-label": `Segna come letta: ${row.title}${row.created_at ? `, ${dateTime(row.created_at)}` : ""}`, onClick: () => mutate(() => api.markNotificationRead(row.public_id, `"notification:${row.public_id}:${row.version}"`), page) }, icon("check"), h("span", { text: "Segna come letta" }))
          : null;
        const article = h("article", { className: `reception-notification${row.state === "UNREAD" ? " is-unread" : ""}` },
          h("span", { className: `reception-notification__dot${row.state === "READ" ? " is-read" : ""}` }),
          h("span", { className: `reception-notification__icon reception-notification__icon--${notificationToneFor(row)}` }, icon(notificationIconFor(row))),
          h("div", { className: "reception-notification__copy" }, h("div", { className: "reception-notification__head" }, h("strong", { text: row.title }), row.state === "UNREAD" ? h("span", { className: "badge badge--info", text: "Nuova" }) : null), h("p", { text: row.message }), h("div", { className: "reception-notification__meta" }, row.created_at ? h("time", { datetime: row.created_at, text: dateTime(row.created_at) }) : null, row.resource_type ? h("span", { text: resourceLabelFor(row) }) : null)),
          h("div", { className: "reception-notification__actions" }, openAction, markRead)
        );
        list.append(article);
      }
      list.append(pageControls(data, (target) => { results.focus(); load(target); }));
    } catch (error) {
      if (current !== generation) return;
      markAll.disabled = true;
      list.replaceChildren(serviceError(error, () => load(requestedPage)));
    } finally {
      if (current === generation) results.removeAttribute("aria-busy");
    }
  };
  const status = h("section", { className: "card reception-notification-status", "aria-labelledby": "notification-status-title" },
    h("h2", { id: "notification-status-title", text: "Stato notifiche" }), counters, markAll, feedback);
  node.append(h("div", { className: "reception-notification-layout" },
    h("div", { className: "reception-notification-main" }, form, results),
    h("aside", { className: "reception-notification-rail" }, status)));
  document.addEventListener(NOTIFICATIONS_CHANGED, () => { if (!busy) load(page); }, { signal });
  load();
  return node;
}
