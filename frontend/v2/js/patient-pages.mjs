import { icon } from "./icons.mjs";
import {
  alertBox, emptyState, formatDate, h, loadingState, pageHeader, serviceError,
  setBusy, statusBadge, summaryList, validationSummary, staleDataAlert,
} from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";
import { documentErrorText, firstAvailabilityView, firstSearchRange, formatFileSize, patientBookingOutcome, patientGreeting, profileChanges, profileFieldErrors, profileSaveFailure, uniquePatientSlots } from "./patient-logic.mjs";
import { appointmentStatusCode, preferredReport } from "./clinical-projections.mjs";
import { commandOutcome } from "./manager-logic.mjs";

const ROME_TZ = "Europe/Rome";
const DATE_TIME = { dateStyle: "long", timeStyle: "short", timeZone: ROME_TZ };
const dateTime = (value) => formatDate(value, DATE_TIME);
const money = (amount, currency = "EUR") => { if (amount === null || amount === undefined) return "Non indicato"; const value = new Intl.NumberFormat("it-IT", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(amount)); return currency === "EUR" ? `€ ${value}` : `${value} ${currency}`; };
const sentenceCase = (value = "") => value ? value[0].toLocaleUpperCase("it-IT") + value.slice(1) : value;
const appointmentDateParts = (value) => {
  const date = new Date(value);
  return {
    date: sentenceCase(new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", timeZone: ROME_TZ }).format(date)),
    time: new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(date),
  };
};
const appointmentDatePartsWithYear = (value) => {
  const date = new Date(value);
  return {
    date: sentenceCase(new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ }).format(date)),
    time: new Intl.DateTimeFormat("it-IT", { hour: "2-digit", minute: "2-digit", timeZone: ROME_TZ }).format(date),
  };
};
const bookingServiceIcon = (row) => {
  const key = `${row?.name || ""} ${row?.code || ""}`.toLocaleLowerCase("it-IT");
  if (key.includes("ecg") || key.includes("elettro")) return "activity";
  if (key.includes("dermat")) return "user-round";
  return "heart-pulse";
};
// C04.1 F60: the booked service's name from the report read; without it the line is omitted (never guessed from the type)
const reportServiceLabel = (row) => row?.service_name || null;
// C05.1 C05-XR-01: each non-empty line of the Doctor's text stays its own paragraph (lists, «Terapia:» lines).
export const parseReportBody = (body = "") => {
  const headings = new Set(["Anamnesi", "Esame obiettivo", "Conclusioni", "Indicazioni"]);
  const sections = [];
  let current = null;
  for (const raw of String(body ?? "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    if (headings.has(line)) {
      current = { title: line, lines: [] };
      sections.push(current);
    } else if (current) current.lines.push(line);
    else {
      current = { title: "Esito", lines: [line] };
      sections.push(current);
    }
  }
  return sections.length ? sections : [{ title: "Esito", lines: ["Contenuto non disponibile."] }];
};
const routeLink = (href, label, className = "button button--secondary") => h("a", { className, href, "data-route": true, text: label });
const main = (title, intro, actions = []) => h("main", { className: "patient-main", id: "main-content", tabindex: "-1" }, pageHeader(title, intro, actions));

function reportTitle(row) {
  const labels = {
    CARDIOLOGY: "Referto cardiologico",
    DERMATOLOGY: "Referto dermatologico",
    RADIOLOGY: "Referto radiologico",
    LABORATORY: "Referto di laboratorio",
    CLINICAL: "Referto clinico",
    VISIT_REPORT: "Referto di visita",
    V1_LEGACY: "Referto clinico",
  };
  if (labels[row?.report_type]) return labels[row.report_type];
  const value = String(row?.report_type || "Referto").toLowerCase().replaceAll("_", " ");
  return value === "referto" ? "Referto" : `Referto ${value}`;
}

async function patientCatalog(api) {
  const [services, locations, practitioners] = await Promise.all([
    collectAllPages((page, size) => api.listServices(page, size)),
    collectAllPages((page, size) => api.listLocations(page, size)),
    collectAllPages((page, size) => api.listPractitioners(page, size)),
  ]);
  return {
    services: services.items,
    locations: locations.items,
    practitioners: practitioners.items,
    serviceById: new Map(services.items.map((row) => [row.public_id, row])),
    locationById: new Map(locations.items.map((row) => [row.public_id, row])),
    practitionerById: new Map(practitioners.items.map((row) => [row.public_id, row])),
  };
}

function appointmentFacts(row, catalog = null) {
  const practitioner = catalog?.practitionerById?.get(row.practitioner_public_id);
  const location = catalog?.locationById?.get(row.location_public_id);
  return [
    ["calendar-days", dateTime(row.starts_at)],
    ["user-round", practitioner ? `Dr. ${practitioner.first_name} ${practitioner.last_name}` : null],
    ["map-pin", location?.name || null],
  ].filter(([, value]) => value);
}

function iconFacts(rows, className = "patient-facts") {
  return h("div", { className }, ...rows.map(([name, value]) => h("span", {}, icon(name), h("span", { text: value }))));
}

function patientAppointmentPreview(row, catalog) {
  if (!row) return h("article", { className: "card patient-home-empty" },
    h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("calendar-days")),
    h("div", {}, h("h2", { text: "Nessun prossimo appuntamento" }), h("p", { text: "Le prossime visite compariranno qui." }))
  );
  const practitioner = catalog?.practitionerById?.get(row.practitioner_public_id);
  const location = catalog?.locationById?.get(row.location_public_id);
  const when = appointmentDateParts(row.starts_at);
  const fact = (iconName, value) => h("li", {}, icon(iconName), value);
  return h("article", { className: "card patient-visit-card patient-home-visit" },
    h("header", { className: "patient-home-visit__header" },
      h("p", { className: "patient-home-visit__label", text: "Prossimo appuntamento" }),
      statusBadge(appointmentStatusCode(row, "patient")),
      h("h2", { text: row.service_name })
    ),
    h("ul", { className: "patient-home-visit__facts", role: "list" },
      fact("calendar-days", h("time", { datetime: row.starts_at, text: `${when.date} · ${when.time}` })),
      location ? fact("map-pin", h("span", { text: location.name })) : null,
      practitioner ? fact("user-round", h("span", { text: `Dr. ${practitioner.first_name} ${practitioner.last_name}` })) : null
    ),
    h("a", { className: "patient-home-visit__detail", href: `/app/patient/appointments/${row.public_id}`, "data-route": true },
      h("span", { text: "Gestisci appuntamento" }), icon("chevron-right"))
  );
}

export function patientHome({ scheduling, portal, api, signal, session }) {
  const node = h("main", { className: "patient-main patient-home patient-home-page", id: "main-content", tabindex: "-1" });
  // C04 D1: the heading exists at mount (document title and route announcement) and greets by Rome time (C031-BL-P1)
  const title = h("h1", { text: patientGreeting(Date.now(), session?.patient?.first_name) });
  const hero = h("header", { className: "patient-hero patient-hero--dashboard" }, title);
  const body = h("div", { className: "patient-home-content" }, hero, loadingState("Preparazione della tua home…"));
  node.append(body);
  const load = async () => {
    try {
      body.replaceChildren(hero, loadingState("Preparazione della tua home…"));
      const reportsRequest = api.listReports(1).catch(() => null);
      const [profile, appointments] = await Promise.all([portal.loadProfile(), scheduling.listAll()]);
      const now = Date.now();
      const nextSummary = appointments
        .filter((row) => row.status === "BOOKED" && new Date(row.starts_at).getTime() >= now)
        .sort((a, b) => new Date(a.starts_at) - new Date(b.starts_at))[0];
      // C04.1 F32: the list row already carries the public ids the preview resolves through the catalogue
      const next = nextSummary;
      let catalog = null;
      if (nextSummary) {
        try { catalog = await patientCatalog(api); } catch { /* the preview degrades to the service name */ }
      }
      if (signal?.aborted) return;
      title.textContent = patientGreeting(Date.now(), profile.first_name || session?.patient?.first_name);
      const book = h("a", { className: "button patient-book-cta", href: "/app/patient/book", "data-route": true },
        icon("search"), h("span", { text: "Cerca e prenota una visita" }), icon("chevron-right")
      );
      body.replaceChildren(hero, h("section", { className: "patient-home-primary", "aria-label": "Appuntamenti" },
        patientAppointmentPreview(next, catalog), book));

      const reports = await reportsRequest;
      if (signal?.aborted) return;
      const report = preferredReport((reports?.payload.items || []).filter((row) => ["FINAL", "AMENDED", "ENTERED_IN_ERROR"].includes(row.status)));
      if (report) body.append(h("section", { className: "patient-home-recent", "aria-labelledby": "patient-home-recent-title" },
        h("h2", { id: "patient-home-recent-title", text: "Ultimo referto" }),
        h("a", { className: "patient-home-row patient-home-recent__link", href: `/app/patient/reports/${report.public_id}`, "data-route": true },
          h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("file-text")),
          h("span", { className: "patient-home-recent__copy" }, h("strong", { text: reportTitle(report) }),
            h("time", { datetime: report.created_at, text: formatDate(report.created_at) }),
            report.status === "ENTERED_IN_ERROR" ? statusBadge("ENTERED_IN_ERROR") : null),
          icon("chevron-right"))
      ));
    } catch (error) {
      if (!signal?.aborted) body.replaceChildren(serviceError(error, load));
    }
  };
  load();
  return node;
}

export function patientProfile({ portal, setLeaveGuard }) {
  const node = main("Il mio profilo", "Consulta e aggiorna i tuoi dati di contatto.");
  node.classList.add("patient-profile-page");
  const body = h("section", {}, loadingState());
  node.append(body);
  const load = async () => {
    try {
      const row = await portal.loadProfile();
      const form = h("form", { className: "patient-profile-primary", novalidate: true },
        h("section", { className: "card patient-profile-card patient-profile-personal" },
          h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("user-round")), h("div", {}, h("h2", { text: "Dati personali" }))),
          summaryList([["Nome", row.first_name], ["Cognome", row.last_name], ["Data di nascita", formatDate(row.date_of_birth, { dateStyle: "long", timeZone: ROME_TZ })], ["Codice fiscale", row.fiscal_code || "Non disponibile"]]),
          h("div", { className: "patient-help-note patient-profile-lock-note" }, icon("info"), h("p", { text: "Per modificare i dati anagrafici principali, contatta la segreteria." }))
        ),
        h("section", { className: "card patient-profile-card patient-profile-contacts" },
          h("div", { className: "patient-profile-contacts__heading" },
            h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("phone")), h("div", {}, h("h2", { text: "Contatti" }), h("p", { className: "muted", text: "Mantieni aggiornati i tuoi recapiti." })))
          ),
          h("div", { className: "patient-profile-fields" },
            h("label", { className: "field patient-profile-field-row", for: "profile-email" }, h("span", { text: "E-mail" }), h("input", { id: "profile-email", name: "email", type: "email", required: true, maxlength: "320", autocomplete: "email", value: row.email || "" })),
            h("label", { className: "field patient-profile-field-row", for: "profile-phone" }, h("span", { text: "Telefono" }), h("input", { id: "profile-phone", name: "phone", type: "tel", inputmode: "tel", maxlength: "64", autocomplete: "tel", value: row.phone || "" })),
            h("label", { className: "field patient-profile-field-row patient-profile-fields__wide", for: "profile-address" }, h("span", { text: "Indirizzo" }), h("input", { id: "profile-address", name: "address", maxlength: "320", autocomplete: "street-address", value: row.address || "" }))
          ),
          h("div", { className: "form-actions" }, h("button", { className: "button", type: "submit" }, icon("save"), h("span", { text: "Salva modifiche" })))
        )
      );
      // C04 D8 (C04-F22/F36): server rules checked per field, «nothing changed» said plainly, unsaved edits guarded.
      let saved = row;
      const values = () => Object.fromEntries(new FormData(form));
      const dirty = () => profileChanges(saved, values()).length > 0;
      setLeaveGuard?.(() => dirty());
      form.addEventListener("input", (event) => event.target.setCustomValidity?.(""));
      form.onsubmit = async (event) => {
        event.preventDefault(); form.querySelector(".error-summary")?.remove();
        const errors = profileFieldErrors(values());
        for (const name of ["email", "phone"]) form.elements[name].setCustomValidity(errors[name] || "");
        if (validationSummary(form)) { form.querySelector('[aria-invalid="true"]')?.focus(); return; }
        // C04.1 QA: one outcome at a time (a repeated 412 stacked alerts), focused and brought into view (it opens above
        // the save button, out of sight on a wide screen).
        const showSaveOutcome = (node) => {
          form.querySelectorAll(".alert, .stale-data-alert").forEach((old) => old.remove());
          node.tabIndex = -1; form.prepend(node);
          node.focus({ preventScroll: true }); node.scrollIntoView({ block: "nearest" });
        };
        if (!dirty()) { showSaveOutcome(alertBox("Nessuna modifica da salvare.", "info")); return; }
        const button = form.querySelector("button[type=submit]"); setBusy(button, true);
        try { saved = await portal.updateProfile(Object.fromEntries(new FormData(form))); showSaveOutcome(alertBox("Recapiti aggiornati.", "success")); }
        catch (error) {
          if (commandOutcome(error) === "busy") { showSaveOutcome(alertBox(profileSaveFailure(error), "danger")); return; }   // Q05: not stale data
          showSaveOutcome(error.status === 412 || error.status === 409 ? staleDataAlert(load, "I tuoi dati sono stati modificati in un’altra scheda o sessione.") : alertBox(profileSaveFailure(error), "danger"));
        }
        finally { setBusy(button, false); }
      };
      const accountCard = h("aside", { className: "stack patient-profile-aside" },
        h("section", { className: "card patient-side-card patient-account-card" },
          h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("settings")), h("div", {}, h("h2", { text: "Account" }), h("p", { className: "muted", text: "Stato e sicurezza del tuo account." }))),
          h("div", { className: "patient-account-panel" }, h("span", { className: "patient-account-panel__dot", "aria-hidden": "true" }), h("div", {}, h("strong", { text: "Attivo" }), h("span", { text: "L’account è associato al tuo profilo paziente." })))
        ),
        h("section", { className: "card patient-side-card patient-profile-privacy-card" },
          h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("shield")), h("div", {}, h("h2", { text: "Privacy" }), h("p", { className: "muted", text: "Informative, consensi e accessi." }))),
          h("p", { text: "Gestisci informativa, consensi e consulta gli accessi ai tuoi dati." }),
          h("a", { className: "button button--secondary button--block", href: "/app/patient/privacy", "data-route": true }, icon("file-text"), h("span", { text: "Vai alla Privacy" }))
        )
      );
      body.replaceChildren(h("div", { className: "patient-profile-layout" }, form, accountCard));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load();
  return node;
}

export function patientReport({ id, api }) {
  const node = h("main", { className: "patient-main patient-report-page", id: "main-content", tabindex: "-1" });
  const body = h("section", {}, loadingState()); node.append(body);
  const load = async () => {
    try {
      // C04.1 F49: the patient's own identity comes with the report read (no second GET /patients/me, no extra «Tu» entry)
      const result = await api.getReport(id);
      const row = result.payload.data;
      const profile = row.patient || null;
      if (!["FINAL", "AMENDED", "ENTERED_IN_ERROR"].includes(row.status)) throw { status: 404 };
      const header = h("header", { className: "patient-detail-header" },
        h("a", { className: "patient-back-link", href: "/app/patient/reports", "data-route": true }, icon("arrow-left"), h("span", { text: "Referti" })),
        h("div", { className: "patient-detail-heading patient-report-title" }, h("h1", { text: reportTitle(row) }), h("span", { className: `badge${row.status === "ENTERED_IN_ERROR" ? " badge--danger" : " badge--success"}`, dataset: { status: row.status }, text: row.status === "AMENDED" ? "Aggiornato" : row.status === "ENTERED_IN_ERROR" ? "Invalidato" : "Finale" }))
      );
      const meta = h("section", { className: "card patient-report-meta-strip" },
        h("div", {}, icon("calendar-days"), h("span", {}, h("small", { text: "Data referto" }), h("strong", { text: formatDate(row.created_at, { dateStyle: "long", timeZone: ROME_TZ }) }))),
        h("div", {}, icon("file-text"), h("span", {}, h("small", { text: "Versione" }), h("strong", { text: String(row.versions?.at?.(-1)?.version_no ?? "Non disponibile") }))),
        h("div", {}, icon("shield-check"), h("span", {}, h("small", { text: "Stato" }), h("strong", { text: row.status === "AMENDED" ? "Aggiornato" : row.status === "ENTERED_IN_ERROR" ? "Invalidato" : "Finale" })))
      );
      const content = h("div", { className: "patient-report-content patient-report-detail", dataset: { safetyNote: "Questo referto contiene dati sanitari personali. Conservalo in modo sicuro." } });
      if (row.status === "ENTERED_IN_ERROR") content.append(alertBox("Questo referto è stato invalidato e il contenuto non è più disponibile. Contatta il centro per informazioni.", "warning"));
      else {
        const versions = (row.versions || []).filter((item) => ["FINAL", "AMENDED"].includes(item.status));
        if (!versions.length) content.append(emptyState("Contenuto non disponibile", "Il referto non contiene versioni consultabili."));
        // C04 D6 (C04-F13): one notice for an updated report, with a real control that reaches the current version
        const papers = [];
        if (versions.length > 1 || row.status === "AMENDED") {
          content.append(h("div", { className: "patient-report-update" },
            icon("info"),
            h("span", { text: "Questo referto è stato aggiornato: la versione corrente è l’ultima della pagina." }),
            h("button", { className: "button button--quiet patient-report-update__action", type: "button", onClick: () => {
              const target = papers[papers.length - 1];
              target?.scrollIntoView({ block: "start" }); target?.focus({ preventScroll: true });
            } }, h("span", { text: "Vai alla versione corrente" }), icon("arrow-right"))
          ));
        }
        for (const version of versions) {
          const sections = parseReportBody(version.body);
          const leftColumn = h("div", { className: "patient-report-paper__identity" });
          if (profile) leftColumn.append(
            h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Paziente" }), h("span", { text: `${profile.first_name || ""} ${profile.last_name || ""}`.trim() }), profile.date_of_birth ? h("small", { text: `Data di nascita: ${formatDate(profile.date_of_birth, { dateStyle: "long", timeZone: ROME_TZ })}` }) : null)
          );
          const service = reportServiceLabel(row);
          leftColumn.append(
            service ? h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Prestazione" }), h("span", { text: service })) : null,
            h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Stato" }), h("span", { text: version.status === "AMENDED" ? "Versione aggiornata" : "Referto finale" }))
          );
          const clinical = h("div", { className: "patient-report-paper__clinical" },
            ...sections.map((section) => h("section", { className: "patient-report-paper__section" }, h("h2", { text: section.title }), ...(section.lines.length ? section.lines : ["Non disponibile."]).map((line) => h("p", { text: line }))))
          );
          const section = h("section", { className: "patient-report-paper", tabindex: "-1", "aria-label": `Versione ${version.version_no}` },
            h("div", { className: "patient-report-paper__brand" },
              h("div", { className: "patient-report-paper__brand-lockup" },
                h("img", { className: "patient-report-brand-logo", src: "/assets/brand/salus-mark.svg", alt: "", width: "52", height: "52" }),
                h("div", {}, h("strong", { text: "Salus" }), h("span", { text: "Centro Medico Polispecialistico" }))
              ),
              h("div", { className: "patient-report-paper__title" }, h("strong", { text: reportTitle(row) }), h("span", { text: `Data referto: ${formatDate(row.created_at, { dateStyle: "long", timeZone: ROME_TZ })}` }))
            ),
            h("div", { className: "patient-report-paper__meta" }, h("span", { text: `Versione ${version.version_no}` }), statusBadge(version.status)),
            h("div", { className: "patient-report-paper__body patient-report-paper__body--structured" }, leftColumn, clinical),
            h("div", { className: "patient-report-paper__footer", text: "Referto finalizzato e disponibile nel tuo fascicolo Salus." })
          );
          content.append(section); papers.push(section);
          if (version.documents?.length) {
            const documents = h("section", { className: "patient-report-documents" }, h("h2", { text: "Documenti allegati" }));
            for (const document of version.documents) {
              // C04 D6 (C04-F14): busy state, explained failures, and a blob URL that outlives the new tab's load
              const status = h("p", { className: "patient-document-row__status", role: "status" });
              const openDocument = async (event, download = false) => {
                const button = event.currentTarget;
                setBusy(button, true); status.replaceChildren();
                try {
                  const blob = await api.downloadDocument(document.public_id);
                  const url = URL.createObjectURL(blob);
                  const anchor = h("a", { href: url, target: download ? undefined : "_blank", rel: download ? undefined : "noopener", download: download ? (document.file_name || "referto") : undefined });
                  anchor.click();
                  setTimeout(() => URL.revokeObjectURL(url), 60_000);
                } catch (error) {
                  status.replaceChildren(alertBox(documentErrorText(error), "danger"));
                } finally {
                  setBusy(button, false);
                }
              };
              documents.append(h("div", { className: "patient-document-row" },
                h("span", { className: "patient-document-icon", "aria-hidden": "true" }, icon("file-text")),
                h("div", { className: "patient-document-row__copy" },
                  h("strong", { text: document.file_name || "Documento allegato" }),
                  h("span", { className: "muted", text: [document.mime_type?.includes("pdf") ? "PDF" : "Documento clinico", formatFileSize(document.size_bytes)].filter(Boolean).join(" · ") || "Documento clinico protetto" })
                ),
                h("div", { className: "patient-document-row__actions" },
                  h("button", { className: "button button--secondary", type: "button", onClick: (event) => openDocument(event, false) }, h("span", { text: "Apri" })),
                  h("button", { className: "button", type: "button", onClick: (event) => openDocument(event, true) }, h("span", { text: "Scarica" }), icon("download"))
                ),
                status
              ));
            }
            content.append(documents);
          }
        }
        content.append(h("div", { className: "patient-report-final-note" }, icon("circle-check-big"), h("div", {}, h("strong", { text: "Questo referto è finalizzato ed è parte del tuo fascicolo sanitario Salus." }), h("span", { text: "Puoi consultarlo in qualsiasi momento dalla tua area personale." }))));
      }
      body.replaceChildren(header, meta, content);
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load();
  return node;
}

// C04.1 F61: the first-availability search horizon, in days (SchedulingService.FIRST_SEARCH_HORIZON_DAYS)
const FIRST_SEARCH_DAYS = 60;

export function patientBook({ api, scheduling, signal, navigate }) {
  const node = h("main", { className: "patient-main patient-book-page", id: "main-content", tabindex: "-1", dataset: { bookingStep: "1" } });
  const body = h("div", { className: "patient-booking-content" }, loadingState("Caricamento opzioni…")); node.append(body);
  const compact = window.matchMedia("(max-width: 47.99rem)");
  const viewport = window.visualViewport;
  const syncKeyboard = () => {
    const editing = node.contains(document.activeElement) && document.activeElement.matches("input, select, textarea");
    node.classList.toggle("is-editing-with-keyboard", Boolean(editing && viewport?.scale === 1 && innerHeight - viewport.height > 120));
  };
  viewport?.addEventListener("resize", syncKeyboard, { signal });
  node.addEventListener("focusin", syncKeyboard);
  node.addEventListener("focusout", () => queueMicrotask(syncKeyboard));
  const load = async () => {
    body.replaceChildren(loadingState("Caricamento opzioni…"));
    try {
      const catalog = await patientCatalog(api);
      if (signal?.aborted) return;
      const hero = pageHeader("Prenota una visita", "Cerca la prestazione e scegli l’orario.");
      const heroTitle = hero.querySelector("h1");
      const heroIntro = hero.querySelector(".page-intro") || hero.querySelector("p");
      const stepper = h("ol", { className: "patient-booking-steps", "aria-label": "Passaggi prenotazione" },
        h("li", { "aria-current": "step" }, h("span", { text: "1" }), h("strong", { text: "Prestazione" })),
        h("li", {}, h("span", { text: "2" }), h("strong", { text: "Disponibilità" })),
        h("li", {}, h("span", { text: "3" }), h("strong", { text: "Conferma" }))
      );
      const option = (value, label) => h("option", { value, text: label });
      const romeDate = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: ROME_TZ });
      const addCalendarDays = (day, offset) => {
        const date = new Date(`${day}T12:00:00Z`);
        date.setUTCDate(date.getUTCDate() + offset);
        return date;
      };
      const bookingDate = h("input", { id: "booking-date", name: "date_from", type: "date",
        value: romeDate.format(addCalendarDays(romeDate.format(new Date()), 1)), required: true });
      const refreshDateBounds = () => {
        const now = Date.now();
        bookingDate.min = romeDate.format(now);
        bookingDate.max = romeDate.format(now + 180 * 86_400_000);
      };
      refreshDateBounds();
      const serviceValue = h("input", { id: "booking-service", type: "hidden", name: "service_public_id", value: "" });
      const serviceSearch = h("input", { id: "booking-service-search", className: "patient-service-search__input", type: "search", autocomplete: "off", placeholder: "Cerca una prestazione", "aria-describedby": "booking-service-help" });
      const serviceSearchBox = h("div", { className: "patient-service-search" }, icon("search"), serviceSearch, h("button", {
        className: "patient-service-search__clear", type: "button", "aria-label": "Cancella ricerca",
        onClick: () => { serviceSearch.value = ""; allServices = false; renderServiceChoices(); serviceSearch.focus(); }
      }, icon("x")), serviceValue);
      const serviceChoices = h("div", { className: "patient-service-choices", id: "booking-service-list", role: "group", "aria-label": "Prestazioni disponibili" });
      const serviceStatus = h("p", { className: "patient-service-status field__hint", role: "status" });
      const services = [...catalog.serviceById.values()];
      const searchTerm = (value) => value.trim().toLocaleLowerCase("it-IT");
      let allServices = false;
      let editingService = true;
      const serviceToggle = h("button", {
        className: "button button--quiet patient-service-more", type: "button", "aria-controls": serviceChoices.id,
        onClick: () => { allServices = !allServices; renderServiceChoices(); },
      });
      const renderServiceChoices = (query = "") => {
        const selected = catalog.serviceById.get(serviceValue.value);
        // An expanded mobile catalogue and an actual query both use all authorized rows.
        const limited = !query && !allServices;
        const rows = query ? services.filter((row) => searchTerm(row.name).includes(query)) : limited ? services.slice(0, 8) : services;
        if (limited && selected && !rows.includes(selected)) rows.splice(7, 1, selected);
        const showSelected = selected && serviceSearch.value === selected.name;
        serviceChoices.hidden = !rows.length;
        serviceChoices.classList.toggle("patient-service-choices--preview", limited);
        serviceToggle.hidden = Boolean(query || services.length < 2 || (services.length === 2 && !showSelected));
        serviceToggle.textContent = allServices ? "Mostra meno prestazioni" : "Mostra tutte le prestazioni";
        serviceToggle.setAttribute("aria-expanded", String(allServices));
        serviceChoices.replaceChildren(...rows.map((row, index) => {
          const active = row === selected;
          return h("button", {
            className: `patient-service-choice${active ? " is-selected" : ""}`, type: "button", "aria-pressed": String(active),
            dataset: { preview: String(active || (!showSelected && index < 2)) },
            onClick: (event) => {
              const hadFocus = document.activeElement === event.currentTarget;
              const changed = serviceValue.value !== row.public_id;
              serviceValue.value = row.public_id;
              serviceSearch.value = row.name;
              allServices = false;
              serviceSearch.setCustomValidity("");
              serviceSearch.removeAttribute("aria-invalid");
              serviceSearch.setAttribute("aria-describedby", "booking-service-help");
              form.querySelector("#booking-service-search-error")?.remove();
              const summary = form.querySelector(".error-summary");
              summary?.querySelector('a[href="#booking-service-search"]')?.closest("li")?.remove();
              if (summary && !summary.querySelector("li")) summary.remove();
              editingService = false;
              renderServiceChoices();
              syncServiceEditor();
              if (hadFocus) {
                if (compact.matches) changeService.focus({ preventScroll: true });
                else serviceChoices.querySelector('[aria-pressed="true"]')?.focus();
              }
              if (changed) serviceValue.dispatchEvent(new Event("change", { bubbles: true }));
            }
          }, icon(bookingServiceIcon(row)), h("span", {}, h("strong", { text: row.name })));
        }));
        const feedback = [];
        if (!rows.length) feedback.push(query ? "Nessuna prestazione trovata." : "Nessuna prestazione disponibile.");
        if (selected && serviceSearch.value !== selected.name) feedback.push(`Prestazione selezionata: ${selected.name}.`);
        serviceStatus.textContent = feedback.join(" ");
      };
      serviceSearch.addEventListener("input", () => { allServices = false; renderServiceChoices(searchTerm(serviceSearch.value)); });
      const practitionerSelect = h("select", { id: "booking-practitioner", name: "practitioner_public_id" },
        option("", "Qualsiasi professionista"), ...catalog.practitioners.map((row) => option(row.public_id, `${row.first_name} ${row.last_name}`)));
      const serviceEditor = h("div", { className: "patient-service-editor", id: "booking-service-editor" },
        h("div", { className: "field patient-booking-service-field" },
          h("label", { className: "sr-only patient-service-label", for: "booking-service-search", text: "Cerca una prestazione" }),
          h("span", { className: "sr-only", id: "booking-service-help", text: "Cerca per nome e scegli una prestazione dall’elenco." }),
          serviceSearchBox, serviceStatus),
        serviceChoices, serviceToggle);
      const chosenService = h("strong");
      const changeService = h("button", {
        className: "button button--secondary", type: "button", text: "Cambia prestazione",
        "aria-controls": serviceEditor.id,
        onClick: () => { editingService = true; syncServiceEditor(); serviceSearch.focus(); serviceSearch.select(); },
      });
      const selection = h("div", { className: "patient-service-selection", hidden: true },
        h("div", {}, h("span", { className: "muted", text: "Prestazione selezionata" }), chosenService), changeService);
      const syncServiceEditor = () => {
        const collapse = compact.matches && Boolean(serviceValue.value) && !editingService;
        serviceEditor.hidden = collapse;
        selection.hidden = !collapse;
        chosenService.textContent = catalog.serviceById.get(serviceValue.value)?.name || "";
      };
      // C04.1 F61: once a service is chosen, only the sites that offer it (GET /availability/locations)
      const allSites = () => [option("", "Seleziona una sede"), ...catalog.locations.map((row) => option(row.public_id, row.name))];
      const locationSelect = h("select", { id: "booking-location", name: "location_public_id", required: true, "aria-describedby": "booking-location-hint" }, ...allSites());
      const locationHint = h("p", { id: "booking-location-hint", className: "field__hint", text: "Scegli prima la prestazione: vedrai le sedi che la offrono." });
      let sitesGeneration = 0;
      const refreshSites = async () => {
        const service = serviceValue.value;
        const generation = ++sitesGeneration;
        if (!service) return;
        locationSelect.setAttribute("aria-busy", "true");
        try {
          const { payload } = await api.availabilityLocations(service);
          if (generation !== sitesGeneration || signal?.aborted) return;
          const sites = payload.items || [];
          const previous = locationSelect.value;
          locationSelect.replaceChildren(option("", sites.length ? "Seleziona una sede" : "Nessuna sede disponibile"), ...sites.map((row) => option(row.public_id, row.name)));
          locationSelect.value = sites.some((row) => row.public_id === previous) ? previous : sites.length === 1 ? sites[0].public_id : "";
          locationHint.textContent = !sites.length ? "Al momento nessuna sede offre questa prestazione online. Contatta la struttura."
            : sites.length === 1 ? "Questa prestazione è disponibile in una sola sede." : `Questa prestazione è disponibile in ${sites.length} sedi.`;
        } catch (error) {
          if (generation !== sitesGeneration || error?.name === "AbortError") return;
          locationSelect.replaceChildren(...allSites());  // the full list: the search itself still checks the site
          locationHint.textContent = "Non è stato possibile filtrare le sedi per questa prestazione: puoi sceglierne una dall’elenco completo.";
        } finally { if (generation === sitesGeneration) locationSelect.removeAttribute("aria-busy"); }
      };
      serviceValue.addEventListener("change", refreshSites);
      const firstButton = h("button", { className: "button button--secondary patient-first-button", type: "button", onClick: () => findFirst() },
        icon("calendar-days"), h("span", { text: "Trova la prima disponibilità" }));
      const form = h("form", { className: "card patient-booking-form", novalidate: true },
        h("h2", { text: "Che visita vuoi prenotare?" }), serviceEditor, selection,
        h("label", { className: "field patient-booking-location-field", for: "booking-location" }, h("span", { text: "Sede" }), locationSelect, locationHint),
        h("div", { className: "field" }, h("label", { for: "booking-date", text: "Data" }), bookingDate),
        h("details", { className: "patient-booking-advanced" },
          h("summary", { text: "Preferenza professionista" }),
          h("label", { className: "field", for: "booking-practitioner" }, "Professionista (facoltativo)", practitionerSelect)
        ),
        // C04.1 review F-2: the first-availability action stays in the form flow, outside the sticky actions bar (a second
        // bar row covered the practitioner summary on phones at the initial scroll position).
        firstButton,
        h("div", { className: "form-actions patient-booking-form__actions", "data-mobile-actions": true }, h("button", { className: "button button--secondary", type: "button", text: "Annulla", onClick: () => navigate("/app/patient/home") }), h("button",{ className: "button", type: "submit" }, h("span", { text: "Mostra disponibilità" }), icon("arrow-right")))
      );
      const help = h("aside", { className: "card patient-booking-help" },
        h("div", { className: "patient-booking-help__contact" }, icon("info"), h("div", {}, h("strong", { text: "Hai bisogno di aiuto?" }), h("p", { text: "Per qualsiasi dubbio puoi consultare i recapiti del centro." }), h("a", { className: "patient-inline-link", href: "/app/patient/profile", "data-route": true }, h("span", { text: "Vai ai contatti" }), icon("arrow-right"))))
      );
      const bookingLayout = h("div", { className: "patient-booking-layout" }, form, help);
      const results = h("section", { className: "patient-booking-results", "aria-live": "polite" });
      const review = h("section", { className: "patient-booking-review", hidden: true, "aria-live": "polite" });
      const values = () => Object.fromEntries(new FormData(form));
      const filters = () => { const v = values(); return { service_public_id: v.service_public_id, location_public_id: v.location_public_id, date_from: v.date_from, date_to: v.date_from, practitioner_public_id: v.practitioner_public_id || undefined }; };
      let activeStep = 1;
      const showStep = (step) => {
        activeStep = step;
        node.dataset.bookingStep = String(step);
        const displayedStep = !compact.matches && step === 2 ? 1 : step;
        const active = displayedStep === 3;
        stepper.classList.toggle("patient-booking-steps--confirmation", active);
        stepper.querySelectorAll("li").forEach((item, index) => {
          item.removeAttribute("aria-current");
          item.classList.toggle("is-complete", index < displayedStep - 1);
          if (index === displayedStep - 1) item.setAttribute("aria-current", "step");
          const marker = item.querySelector("span");
          if (marker) {
            if (active && index < 2) marker.replaceChildren(icon("check"));
            else marker.textContent = String(index + 1);
          }
        });
        if (heroTitle) heroTitle.textContent = active ? "Conferma la prenotazione" : "Prenota una visita";
        if (heroIntro) heroIntro.textContent = active ? "Controlla i dettagli e completa la prenotazione." : "Scegli la prestazione e trova l’orario più adatto a te.";
      };
      const syncBreakpoint = () => {
        syncServiceEditor();
        if (allServices && !compact.matches) { allServices = false; renderServiceChoices(); }
        showStep(activeStep);
      };
      compact.addEventListener("change", syncBreakpoint, { signal });
      syncBreakpoint();
      const focusStage = (element) => {
        if (!compact.matches || !element) return;
        if (element.matches("h1, h2")) element.tabIndex = -1;
        element.focus({ preventScroll: true });
        element.scrollIntoView({ block: "start" });
      };
      // C04.1 F61 / QA: an outcome that opens below the visible area also on a wide screen (first availability, confirmed
      // booking) takes the focus at every width (announced by its heading); the ordinary slot search keeps focusStage.
      const showOutcome = (element) => {
        if (!element) return;
        element.tabIndex = -1;
        element.focus({ preventScroll: true });
        element.scrollIntoView({ block: compact.matches ? "start" : "nearest" });
      };
      const returnToSlots = () => {
        review.hidden = true;
        bookingLayout.hidden = false;
        results.hidden = false;
        form.hidden = false;
        showStep(2);
        if (compact.matches) focusStage(results.querySelector("h2"));
        else bookingLayout.scrollIntoView({ block: "start" });
      };
      // C04.1 QA: the times of the slot's day at the slot's site (a first-availability proposal leaves the site empty).
      const searchAround = (slot) => {
        locationSelect.value = slot.location_public_id;
        bookingDate.value = romeDate.format(new Date(slot.starts_at));
        form.requestSubmit();
      };
      const renderReview = (slot) => {
        const service = catalog.serviceById.get(slot.healthcare_service_public_id || form.elements.service_public_id.value);
        const location = catalog.locationById.get(slot.location_public_id || form.elements.location_public_id.value);
        const practitioner = catalog.practitionerById.get(slot.practitioner_public_id);
        const reviewCard = h("article", { className: "card patient-confirmation-card" },
          h("div", { className: "patient-confirmation-card__heading" }, h("h2", { text: "Controlla i dettagli" }), h("p", { className: "muted", text: "Verifica che le informazioni siano corrette prima di confermare." })),
          h("div", { className: "patient-confirmation-list" },
            ...[
              ["heart-pulse", "Prestazione", service?.name, null],
              ["calendar-days", "Data e ora", appointmentDatePartsWithYear(slot.starts_at).date, appointmentDatePartsWithYear(slot.starts_at).time],
              ["user-round", "Professionista", practitioner ? `Dr. ${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile", null],
              ["map-pin", "Sede", location?.name || "Sede selezionata", null],
              ["euro", "Tariffa", money(service?.price_amount, service?.price_currency), null],
            ].map(([iconName, label, value, secondary]) => h("div", { className: "patient-confirmation-row" },
              h("span", { className: "patient-confirmation-row__icon", "aria-hidden": "true" }, icon(iconName)),
              h("span", { className: "patient-confirmation-row__label", text: label }),
              h("span", { className: "patient-confirmation-row__value" }, h("strong", { text: value }), secondary ? h("small", { text: secondary }) : null)
            ))
          ),
          h("div", { className: "patient-confirmation-note" }, icon("info"), h("p", { text: "Potrai modificare o annullare l’appuntamento dalla sezione Appuntamenti, quando previsto." })),
          h("div", { className: "form-actions patient-confirmation-card__actions", "data-mobile-actions": true }, h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: returnToSlots }), h("button", { className: "button", type: "button", id: "confirm-patient-booking", text: "Conferma prenotazione" }))
        );
        review.classList.remove("is-complete");
        review.replaceChildren(reviewCard);
        review.hidden = false; bookingLayout.hidden = true; results.hidden = true; showStep(3);
        if (compact.matches) focusStage(heroTitle);
        else review.scrollIntoView({ block: "nearest" });
        review.querySelector("#confirm-patient-booking").onclick = async (event) => {
          const button = event.currentTarget; setBusy(button, true);
          try {
            const appointment = await scheduling.book();
            button.disabled = true;
            button.textContent = "Conferma prenotazione";
            delete button.dataset.previousLabel;
            review.append(h("article", { className: "patient-booking-success" },
              h("div", { className: "patient-booking-success__summary" },
                h("span", { className: "patient-success-icon", "aria-hidden": "true" }, icon("check")),
                h("div", {}, h("h2", { text: "Prenotazione confermata" }), h("p", { text: "La tua prenotazione è stata registrata con successo." }), iconFacts([["heart-pulse", service?.name || "Visita"], ["calendar-days", `${appointmentDatePartsWithYear(appointment.starts_at).date} · ${appointmentDatePartsWithYear(appointment.starts_at).time}`], ["map-pin", location?.name || "Centro Salus"]], "patient-facts"))
              ),
              h("div", { className: "patient-booking-success__actions" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("calendar-check")), h("p", { text: "Troverai l’appuntamento nella sezione I miei appuntamenti." }), h("div", { className: "form-actions" }, routeLink(`/app/patient/appointments/${appointment.public_id}`, "Vedi appuntamento", "button"), routeLink("/app/patient/home", "Torna alla Home", "button button--secondary")))
            ));
            review.classList.add("is-complete");
            review.querySelector(".patient-confirmation-card").hidden = true;  // C04.1 QA: no stale confirm/back at any width
            showOutcome(review.querySelector(".patient-booking-success h2"));
          } catch (error) {
            setBusy(button, false);
            // C04 D4 (C04-F18): a taken time goes back to refreshed slots; an unknown outcome is retried with the same key.
            const outcome = patientBookingOutcome(error);
            if (outcome.kind === "slot-taken") { slotNotice = outcome.text; returnToSlots(); searchAround(slot); return; }
            review.querySelector(".alert--danger")?.remove();
            const failure = alertBox(outcome.text, "danger"); failure.tabIndex = -1;
            review.prepend(failure); failure.focus();
          }
        };
      };
      const searchButton = form.querySelector("button[type=submit]");
      const fullDate = new Intl.DateTimeFormat("it-IT", { dateStyle: "full", timeZone: ROME_TZ });
      let searchGeneration = 0;
      let slotNotice = null;
      form.onsubmit = async (event) => {
        event.preventDefault();
        refreshDateBounds();
        results.replaceChildren();
        serviceSearch.setCustomValidity(serviceValue.value ? "" : "Seleziona una prestazione dall’elenco.");
        if (activeStep === 2 && compact.matches) showStep(1);
        if (validationSummary(form)) return;
        const query = filters();
        const generation = ++searchGeneration;
        setBusy(searchButton, true, "Ricerca…");
        try {
          const items = uniquePatientSlots(await scheduling.search(query));
          if (generation !== searchGeneration) return;
          const notice = slotNotice; slotNotice = null;
          if (!items.length) { results.replaceChildren(...(notice ? [alertBox(notice, "warning")] : []), emptyState("Nessuna disponibilità", "Prova un’altra data, sede o prestazione.")); if (notice) showOutcome(results.querySelector(".alert")); return; }
          const selectedService = catalog.serviceById.get(query.service_public_id);
          const selectedLocation = catalog.locationById.get(query.location_public_id);
          const editSearch = () => {
            showStep(1);
            results.replaceChildren();
            scheduling.invalidateSlot();
            focusStage(bookingDate);
          };
          const dateTabs = h("div", { className: "patient-slot-date-tabs", role: "group", "aria-label": "Date disponibilità" });
          for (let index = 0; index < 3; index += 1) {
            const date = addCalendarDays(query.date_from, index);
            const value = romeDate.format(date);
            if (value > bookingDate.max) break;
            const dayMonth = new Intl.DateTimeFormat("it-IT", { day: "2-digit", month: "short", timeZone: ROME_TZ }).format(date).replace(".", "");
            const weekday = new Intl.DateTimeFormat("it-IT", { weekday: "short", timeZone: ROME_TZ }).format(date).replace(".", "");
            dateTabs.append(h("button", {
              className: `patient-slot-date-tab${index === 0 ? " is-active" : ""}`, type: "button",
              "aria-pressed": String(index === 0),
              onClick: () => { bookingDate.value = value; if (!compact.matches) bookingDate.focus(); form.requestSubmit(); }
            }, h("strong", { text: dayMonth }), h("small", { text: weekday }), h("span", { className: "sr-only", text: `, ${fullDate.format(date)}` })));
          }
          const list = h("div", { className: "card patient-slot-card" },
            h("div", { className: "card__header patient-slot-card__header" }, h("div", {}, h("h2", { text: "Prime disponibilità" }), h("p", { className: "muted", text: "Ecco un’anteprima delle prossime disponibilità per la prestazione selezionata." })), h("p", { className: "muted patient-slot-card__hint", text: "Queste sono solo alcune disponibilità: cambia giorno per vederne altre." })),
            h("div", { className: "patient-booking-query" },
              h("div", {}, h("strong", { text: selectedService?.name }), h("p", { text: selectedLocation?.name })),
              h("button", { className: "button button--secondary", type: "button", text: "Modifica ricerca", onClick: editSearch })
            ),
            notice ? alertBox(notice, "warning") : null,
            dateTabs,
            h("div", { className: "patient-slot-list" })
          );
          for (const slot of items) {
            const practitioner = catalog.practitionerById.get(slot.practitioner_public_id); const location = catalog.locationById.get(slot.location_public_id);
            list.querySelector(".patient-slot-list").append(h("button", { className: "patient-slot-row", type: "button", onClick: () => { scheduling.selectSlot(slot); renderReview(slot); } },
              h("span", { className: "patient-slot-row__time" }, icon("clock"), h("strong", { text: formatDate(slot.starts_at, { timeStyle: "short", timeZone: ROME_TZ }) })),
              h("span", { className: "patient-slot-row__detail" }, icon("user-round"), h("span", {}, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile" }))),
              h("span", { className: "patient-slot-row__detail" }, icon("map-pin"), h("span", {}, h("strong", { text: location?.name || "Sede selezionata" }))),
              h("span", { className: "patient-slot-row__price" }, icon("euro"), h("span", {}, h("strong", { text: money(selectedService?.price_amount, selectedService?.price_currency) }), h("small", { text: "Tariffa" }))),
              h("span", { className: "button", text: "Seleziona" })
            ));
          }
          results.replaceChildren(list);
          showStep(2);
          if (notice) showOutcome(list.querySelector(".alert"));
          else if (compact.matches) focusStage(list.querySelector("h2"));
          else if (event.submitter === null && document.activeElement === bookingDate) dateTabs.firstElementChild?.focus();
        } catch (error) {
          if (generation === searchGeneration && error.name !== "AbortError") results.replaceChildren(serviceError(error));
        } finally {
          if (generation === searchGeneration) setBusy(searchButton, false);
        }
      };
      // C04.1 F61: the first free time across the offering sites within the documented horizon; a proposal that goes
      // through the normal review and booking (server-side room, idempotency, double-booking protection)
      const findFirst = async () => {
        refreshDateBounds();
        if (!serviceValue.value) {
          results.replaceChildren(alertBox("Scegli prima una prestazione dall’elenco.", "warning"));
          serviceSearch.focus();
          return;
        }
        const generation = ++searchGeneration;
        scheduling.invalidateSlot();
        results.replaceChildren();
        setBusy(firstButton, true, "Ricerca…");
        try {
          const range = firstSearchRange(romeDate.format(new Date()), FIRST_SEARCH_DAYS);
          const practitioner = practitionerSelect.value || undefined;
          const { payload } = await api.firstAvailableAcross({ service_public_id: serviceValue.value, ...range, practitioner_public_id: practitioner });
          if (generation !== searchGeneration || signal?.aborted) return;
          const slot = payload?.data;
          const horizon = payload?.search?.horizon_days ?? FIRST_SEARCH_DAYS;
          if (!slot) {
            const empty = emptyState("Nessuna disponibilità", `Nessun orario libero nei prossimi ${horizon} giorni${practitioner ? " con il professionista scelto" : ""}. Prova un’altra prestazione o contatta la struttura.`);
            results.replaceChildren(empty);
            showStep(2); showOutcome(empty.querySelector("h2, h3"));
            return;
          }
          const view = firstAvailabilityView(slot, catalog);
          const fact = (label, value) => [h("dt", { text: label }), h("dd", { text: value })];
          const card = h("article", { className: "card patient-first-card", "aria-labelledby": "patient-first-title" },
            h("h2", { id: "patient-first-title", tabindex: "-1", text: "Prima disponibilità" }),
            h("p", { className: "muted", text: `Il primo orario libero per ${view.service} nelle sedi che la offrono, entro ${horizon} giorni.` }),
            h("dl", { className: "summary-list patient-first-card__facts" }, ...fact("Quando", view.when), ...fact("Sede", view.site), ...fact("Professionista", view.practitioner), ...fact("Tariffa", view.tariff)),
            h("div", { className: "patient-confirmation-note patient-first-card__note" }, icon("info"), h("p", { text: "L’orario è confermato solo al termine della prenotazione." })),
            h("div", { className: "form-actions patient-first-card__actions" },
              h("button", { className: "button button--secondary", type: "button", text: "Altri orari di quel giorno", onClick: () => searchAround(slot) }),
              h("button", { className: "button", type: "button", onClick: () => { scheduling.selectSlot(slot); renderReview(slot); } }, h("span", { text: "Scegli questo orario" }), icon("arrow-right"))));
          results.replaceChildren(card);
          showStep(2);
          showOutcome(card.querySelector("h2"));
        } catch (error) {
          if (generation === searchGeneration && error?.name !== "AbortError") results.replaceChildren(serviceError(error));
        } finally {
          if (generation === searchGeneration) setBusy(firstButton, false);
        }
      };
      form.addEventListener("change", (event) => {
        if (event.target === serviceSearch) return;
        ++searchGeneration; scheduling.invalidateSlot(); setBusy(searchButton, false); results.replaceChildren(); review.hidden = true; bookingLayout.hidden = false; results.hidden = false; form.hidden = false; showStep(1);
      });
      renderServiceChoices();
      body.replaceChildren(hero, stepper, bookingLayout, results, review);
      if (compact.matches && document.activeElement === node) serviceSearch.focus({ preventScroll: true });
    } catch (error) {
      if (!signal?.aborted) body.replaceChildren(serviceError(error, load));
    }
  };
  load();
  return node;
}

export { reportTitle, reportServiceLabel, patientCatalog, iconFacts, appointmentFacts };
