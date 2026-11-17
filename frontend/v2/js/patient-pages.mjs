import { icon } from "./icons.mjs";
import {
  alertBox, confirmationDialog, emptyState, formatDate, h, loadingState, pageHeader, serviceError,
  setBusy, statusBadge, summaryList, validationSummary, staleDataAlert,
} from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";
import { patientAppointmentError } from "./scheduling-appointments.mjs";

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
const formatBytes = (value) => {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return null;
  if (bytes >= 1_048_576) return `${new Intl.NumberFormat("it-IT", { maximumFractionDigits: 1 }).format(bytes / 1_048_576)} MB`;
  return `${Math.round(bytes / 1024)} KB`;
};
const reportServiceLabel = (row) => ({
  CARDIOLOGY: "Visita cardiologica",
  DERMATOLOGY: "Visita dermatologica",
  RADIOLOGY: "Prestazione radiologica",
  LABORATORY: "Esame di laboratorio",
  CLINICAL: "Visita specialistica",
  V1_LEGACY: "Prestazione clinica",
}[row?.report_type] || "Prestazione clinica");
const parseReportBody = (body = "") => {
  const headings = new Set(["Anamnesi", "Esame obiettivo", "Conclusioni", "Indicazioni"]);
  const sections = [];
  let current = null;
  for (const raw of String(body).split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    if (headings.has(line)) {
      current = { title: line, text: "" };
      sections.push(current);
    } else if (current) current.text += `${current.text ? " " : ""}${line}`;
    else {
      current = { title: "Esito", text: line };
      sections.push(current);
    }
  }
  return sections.length ? sections : [{ title: "Esito", text: "Contenuto non disponibile." }];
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

function patientAppointmentPreview(row, catalog, { compact = false, onCancel } = {}) {
  if (!row) return emptyState("Nessun prossimo appuntamento", "Puoi prenotare una nuova visita.", routeLink("/app/patient/book", "Prenota una visita", "button"));
  const practitioner = catalog?.practitionerById?.get(row.practitioner_public_id);
  const location = catalog?.locationById?.get(row.location_public_id);
  const when = appointmentDateParts(row.starts_at);
  const fact = (iconName, primary, secondary = null) => h("span", { className: "patient-rich-fact" },
    icon(iconName),
    h("span", {}, h("strong", { text: primary }), secondary ? h("small", { text: secondary }) : null)
  );
  const article = h("article", { className: `card patient-visit-card${compact ? " patient-visit-card--compact" : ""}` },
    h("div", { className: "patient-visit-card__top" },
      h("div", { className: "patient-visit-card__heading" },
        h("span", { className: "patient-visit-card__kicker" }, icon("calendar-days"), h("span", { className: "eyebrow", text: "Prossimo appuntamento" })),
        h("h2", { text: row.service_name })
      ),
      statusBadge(row.status)
    ),
    h("div", { className: "patient-facts patient-facts--hero" },
      fact("calendar-days", `${when.date}  ·  ${when.time}`),
      location ? fact("map-pin", location.name, location.address || null) : null,
      practitioner ? fact("user-round", `Dr. ${practitioner.first_name} ${practitioner.last_name}`, practitioner.specialty || null) : null
    ),
    h("div", { className: "patient-visit-card__actions" },
      h("a", { className: "button patient-visit-card__primary", href: `/app/patient/appointments/${row.public_id}`, "data-route": true }, icon("file-text"), h("span", { text: "Dettagli" })),
      h("a", { className: "button button--secondary", href: `/app/patient/appointments/${row.public_id}`, "data-route": true }, icon("calendar-plus"), h("span", { text: "Sposta" })),
      onCancel
        ? h("button", { className: "button button--quiet patient-danger-link", type: "button", onClick: onCancel }, icon("trash"), h("span", { text: "Annulla" }))
        : h("button", { className: "button button--quiet patient-danger-link patient-danger-link--disabled", type: "button", disabled: true, title: "Annullamento non disponibile per questo appuntamento" }, icon("trash"), h("span", { text: "Annulla" }))
    )
  );
  return article;
}

export function patientHome({ scheduling, portal, api, store }) {
  const node = h("main", { className: "patient-main patient-home patient-home-page", id: "main-content", tabindex: "-1" });
  const body = h("div", { className: "patient-home-content" }, loadingState("Preparazione della tua home…"));
  node.append(body);
  const load = async () => {
    try {
      const [profile, appointments, reportsResult, notificationsResult] = await Promise.all([
        portal.loadProfile(), scheduling.listAll(), api.listReports(1), api.listNotifications({ page: 1, page_size: 3 }),
      ]);
      const nextSummary = appointments
        .filter((row) => row.status === "BOOKED" && new Date(row.starts_at) >= new Date())
        .sort((a, b) => new Date(a.starts_at) - new Date(b.starts_at))[0];
      let next = nextSummary;
      let catalog = null;
      if (nextSummary) {
        const [detail, catalogResult] = await Promise.allSettled([scheduling.load(nextSummary.public_id), patientCatalog(api)]);
        if (detail.status === "fulfilled") next = detail.value;
        if (catalogResult.status === "fulfilled") catalog = catalogResult.value;
      }
      const reports = (reportsResult.payload.items || []).filter((row) => ["FINAL", "AMENDED", "ENTERED_IN_ERROR"].includes(row.status));
      const notifications = notificationsResult.payload.items || [];
      const hero = h("header", { className: "patient-hero patient-hero--dashboard" },
        h("h1", { text: `Buongiorno${profile.first_name ? `, ${profile.first_name}` : ""}` }),
        h("p", { text: "Ecco cosa c’è di importante per te." }));

      const profileCard = h("article", { className: "card patient-profile-summary" },
        h("div", { className: "patient-profile-summary__header" },
          h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("user-round")),
          h("div", {}, h("h2", { text: "Il tuo profilo" }), h("p", { className: "muted", text: "I tuoi dati sono aggiornati." })),
          h("span", { className: "badge badge--success" }, icon("circle-check-big"), h("span", { text: "Completo" }))
        ),
        h("div", { className: "patient-profile-summary__details" },
          iconFacts([
            ["user-round", `${profile.first_name} ${profile.last_name}`],
            ["calendar-days", formatDate(profile.date_of_birth, { dateStyle: "long", timeZone: ROME_TZ })],
            ["mail", profile.email],
            ["phone", profile.phone],
          ].filter(([, value]) => value), "patient-facts patient-facts--profile")
        ),
        h("a", { className: "patient-inline-link patient-profile-summary__link", href: "/app/patient/profile", "data-route": true }, h("span", { text: "Vai al profilo" }), icon("arrow-right"))
      );

      const canManageNext = next?.status === "BOOKED" && store?.hasCapability?.("appointment.create");
      const visitCard = patientAppointmentPreview(next, catalog, {
        compact: true,
        onCancel: canManageNext ? () => confirmationDialog({
          title: "Annullare l’appuntamento?",
          message: "L’operazione è definitiva. Potrai effettuare una nuova prenotazione.",
          confirmLabel: "Annulla appuntamento",
          danger: true,
          errorMessage: patientAppointmentError,
          onConfirm: async () => { await scheduling.cancel("PATIENT_REQUEST"); await load(); },
        }) : null,
      });
      if (next) {
        visitCard.classList.add("patient-visit-card--hero");
        visitCard.querySelector(".patient-visit-card__top")?.after(
          h("div", { className: "patient-visit-card__wellbeing", "aria-hidden": "true" },
            h("span", { className: "patient-wellbeing-icon" }, icon("heart-pulse")),
            h("span", { text: "Prendersi cura di te, sempre." })
          )
        );
      }

      // The booking action belongs to the appointment card on narrow screens.
      // Desktop retains the original full-size booking card. Account operations
      // remain available in a native, keyboard-operable disclosure on mobile.
      if (next) {
        const originalActions = visitCard.querySelector(".patient-visit-card__actions");
        if (originalActions) {
          const manage = h("details", { className: "patient-mobile-visit-manage" },
            h("summary", { text: "Gestisci appuntamento" })
          );
          const mobileQuery = window.matchMedia("(max-width:47.99rem)");
          const syncDisclosure = () => { manage.open = !mobileQuery.matches; };
          manage.append(originalActions);
          visitCard.append(
            h("a", { className: "button patient-mobile-book-visit", href: "/app/patient/book", "data-route": true },
              icon("plus"), h("span", { text: "Prenota una visita" })
            ),
            manage
          );
          syncDisclosure();
          mobileQuery.addEventListener("change", () => {
            if (!node.isConnected) return;
            syncDisclosure();
          });
        }
      }

      const quick = h("a", { className: "card patient-book-cta", href: "/app/patient/book", "data-route": true },
        h("span", { className: "patient-round-icon patient-round-icon--large", "aria-hidden": "true" }, icon("calendar-plus")),
        h("span", { className: "patient-book-cta__copy" }, h("strong", { text: "+ Prenota una visita" }), h("span", { text: "Scegli la prestazione, la sede e l’orario più adatto a te." })),
        icon("arrow-right")
      );

      const reportCard = h("section", { className: "card patient-home-list" },
        h("div", { className: "card__header patient-home-list__heading" },
          h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("file-text")), h("h2", { text: "Nuovi referti" })),
          h("a", { className: "patient-inline-link", href: "/app/patient/reports", "data-route": true }, h("span", { text: "Vedi tutti" }), icon("arrow-right"))
        )
      );
      if (reports.length) {
        const row = reports[0];
        reportCard.append(h("a", { className: "patient-home-row", href: `/app/patient/reports/${row.public_id}`, "data-route": true },
          h("span", { className: "patient-round-icon patient-round-icon--document", "aria-hidden": "true" }, icon("file-text")),
          h("span", { className: "patient-home-row__copy" }, h("strong", { text: reportTitle(row) }), h("span", { text: `Disponibile dal ${formatDate(row.created_at)}` })),
          h("span", { className: "button button--secondary patient-home-row__action", text: "Apri" })
        ));
      } else reportCard.append(h("p", { className: "muted", text: "Nessun nuovo referto." }));

      const notificationCard = h("section", { className: "card patient-home-list" },
        h("div", { className: "card__header patient-home-list__heading" },
          h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("bell")), h("h2", { text: "Notifiche" })),
          notifications.length ? h("span", { className: "patient-home-list__more", "aria-hidden": "true" }, h("span", { text: "Vedi tutte" }), icon("arrow-right")) : null
        )
      );
      if (!notifications.length) notificationCard.append(h("p", { className: "muted", text: "Nessuna nuova comunicazione." }));
      for (const row of notifications.slice(0, 2)) notificationCard.append(h("div", { className: `patient-notification-row${row.state === "UNREAD" ? " patient-notification-row--unread" : ""}` },
        h("span", { className: "patient-notification-row__dot", "aria-hidden": "true" }),
        h("span", { className: "patient-round-icon patient-round-icon--small", "aria-hidden": "true" }, icon("file-text")),
        h("div", {}, h("strong", { text: row.title }), row.message ? h("span", { text: row.message }) : null),
        icon("arrow-right")
      ));
      const privacyNote = h("aside", { className: "patient-mobile-privacy-note" },
        h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("info")),
        h("p", {}, h("strong", { text: "I tuoi dati sono protetti." }),
          h("span", { text: " Le informazioni su privacy e accessi sono disponibili nel tuo profilo." }))
      );
      body.replaceChildren(hero, h("div", { className: "patient-home-grid" }, visitCard, profileCard), quick,
        h("div", { className: "patient-home-grid patient-home-grid--secondary" }, reportCard, notificationCard), privacyNote);
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load();
  return node;
}

export function patientProfile({ portal }) {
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
            h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon", "aria-hidden": "true" }, icon("phone")), h("div", {}, h("h2", { text: "Contatti" }), h("p", { className: "muted", text: "Mantieni aggiornati i tuoi recapiti." }))),
            h("span", { className: "badge badge--success patient-contact-status" }, icon("circle-check-big"), h("span", { text: "Dati di contatto aggiornati" }))
          ),
          h("div", { className: "patient-profile-fields" },
            h("label", { className: "field patient-profile-field-row", for: "profile-email" }, h("span", { text: "E-mail" }), h("input", { id: "profile-email", name: "email", type: "email", value: row.email || "" })),
            h("label", { className: "field patient-profile-field-row", for: "profile-phone" }, h("span", { text: "Telefono" }), h("input", { id: "profile-phone", name: "phone", type: "tel", inputmode: "tel", maxlength: "64", value: row.phone || "" })),
            h("label", { className: "field patient-profile-field-row patient-profile-fields__wide", for: "profile-address" }, h("span", { text: "Indirizzo" }), h("input", { id: "profile-address", name: "address", value: row.address || "" }))
          ),
          h("div", { className: "form-actions" }, h("button", { className: "button", type: "submit" }, icon("save"), h("span", { text: "Salva modifiche" })))
        )
      );
      form.onsubmit = async (event) => {
        event.preventDefault(); form.querySelector(".error-summary")?.remove(); if (validationSummary(form)) { form.querySelector('[aria-invalid="true"]')?.focus(); return; }
        const button = form.querySelector("button[type=submit]"); setBusy(button, true);
        try { await portal.updateProfile(Object.fromEntries(new FormData(form))); form.querySelector(".alert")?.remove(); form.prepend(alertBox("Recapiti aggiornati.", "success")); }
        catch (error) { form.querySelector(".alert")?.remove(); form.prepend(error.status === 412 || error.status === 409 ? staleDataAlert(load) : alertBox("Salvataggio non riuscito.", "danger")); }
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
      const profilePromise = typeof api.getOwnPatient === "function" ? api.getOwnPatient().catch(() => null) : Promise.resolve(null);
      const [result, profileResult] = await Promise.all([api.getReport(id), profilePromise]);
      const row = result.payload.data;
      const profile = profileResult?.payload?.data || null;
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
        for (const version of versions) {
          if (row.status === "AMENDED" || version.status === "AMENDED") {
            content.append(h("div", { className: "patient-report-update" },
              icon("info"),
              h("span", { text: "Questo referto contiene una versione aggiornata." }),
              h("span", { className: "patient-inline-link", text: "Visualizza versione corrente" }),
              icon("arrow-right")
            ));
          }
          const sections = parseReportBody(version.body);
          const leftColumn = h("div", { className: "patient-report-paper__identity" });
          if (profile) leftColumn.append(
            h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Paziente" }), h("span", { text: `${profile.first_name || ""} ${profile.last_name || ""}`.trim() }), profile.date_of_birth ? h("small", { text: `Nato il ${formatDate(profile.date_of_birth, { dateStyle: "long", timeZone: ROME_TZ })}` }) : null)
          );
          leftColumn.append(
            h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Prestazione" }), h("span", { text: reportServiceLabel(row) })),
            h("div", { className: "patient-report-paper__identity-block" }, h("strong", { text: "Stato" }), h("span", { text: version.status === "AMENDED" ? "Versione aggiornata" : "Referto finale" }))
          );
          const clinical = h("div", { className: "patient-report-paper__clinical" },
            ...sections.map((section) => h("section", { className: "patient-report-paper__section" }, h("h2", { text: section.title }), h("p", { text: section.text || "Non disponibile." })))
          );
          const section = h("section", { className: "patient-report-paper" },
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
          content.append(section);
          if (version.documents?.length) {
            const documents = h("section", { className: "patient-report-documents" }, h("h2", { text: "Documenti allegati" }));
            for (const document of version.documents) {
              const openDocument = async (download = false) => {
                const blob = await api.downloadDocument(document.public_id);
                const url = URL.createObjectURL(blob);
                const anchor = h("a", { href: url, target: download ? undefined : "_blank", rel: download ? undefined : "noopener", download: download ? (document.file_name || "referto") : undefined });
                anchor.click();
                setTimeout(() => URL.revokeObjectURL(url), 1000);
              };
              documents.append(h("div", { className: "patient-document-row" },
                h("span", { className: "patient-document-icon", "aria-hidden": "true" }, icon("file-text")),
                h("div", { className: "patient-document-row__copy" },
                  h("strong", { text: document.file_name || "Documento allegato" }),
                  h("span", { className: "muted", text: [document.mime_type?.includes("pdf") ? "PDF" : "Documento clinico", formatBytes(document.size_bytes)].filter(Boolean).join(" · ") || "Documento clinico protetto" })
                ),
                h("div", { className: "patient-document-row__actions" },
                  h("button", { className: "button button--secondary", type: "button", onClick: () => openDocument(false) }, h("span", { text: "Apri" })),
                  h("button", { className: "button", type: "button", onClick: () => openDocument(true) }, h("span", { text: "Scarica" }), icon("download"))
                )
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

export function patientBook({ api, scheduling, signal }) {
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
  (async () => {
    try {
      const catalog = await patientCatalog(api);
      const hero = pageHeader("Prenota una visita", "Scegli la prestazione e trova l’orario più adatto a te.");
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
              renderServiceChoices();
              if (hadFocus) serviceChoices.querySelector('[aria-pressed="true"]')?.focus({ preventScroll: compact.matches });
              if (changed) serviceValue.dispatchEvent(new Event("change", { bubbles: true }));
            }
          }, icon(bookingServiceIcon(row)), h("span", {}, h("strong", { text: row.name }), row.description ? h("small", { text: row.description }) : null));
        }));
        const feedback = [];
        if (!rows.length) feedback.push(query ? "Nessuna prestazione trovata." : "Nessuna prestazione disponibile.");
        if (selected && serviceSearch.value !== selected.name) feedback.push(`Prestazione selezionata: ${selected.name}.`);
        serviceStatus.textContent = feedback.join(" ");
      };
      serviceSearch.addEventListener("input", () => { allServices = false; renderServiceChoices(searchTerm(serviceSearch.value)); });
      const practitionerSelect = h("select", { id: "booking-practitioner", name: "practitioner_public_id", tabindex: "-1" },
        option("", "Prima disponibilità"), ...catalog.practitioners.map((row) => option(row.public_id, `${row.first_name} ${row.last_name}`)));
      const form = h("form", { className: "card patient-booking-form", novalidate: true },
        h("h2", { text: "Che visita vuoi prenotare?" }),
        h("div", { className: "field patient-booking-service-field" },
          h("label", { className: "sr-only patient-service-label", for: "booking-service-search", text: "Cerca una prestazione" }),
          h("span", { className: "sr-only", id: "booking-service-help", text: "Cerca per nome e scegli una prestazione dall’elenco." }),
          serviceSearchBox, serviceStatus),
        serviceChoices, serviceToggle,
        h("label", { className: "field patient-booking-location-field", for: "booking-location" }, h("span", { text: "Dove?" }), h("select", { id: "booking-location", name: "location_public_id", required: true }, option("", "Seleziona una sede"), ...catalog.locations.map((row) => option(row.public_id, row.name))), h("small", { className: "muted", text: "Se preferisci, puoi scegliere un’altra sede disponibile." })),
        h("div", { className: "field" }, h("label", { for: "booking-date", text: "Data" }), bookingDate),
        h("details", { className: "patient-booking-advanced" },
          h("summary", { text: "Preferenza professionista" }),
          h("label", { className: "field", for: "booking-practitioner" }, "Professionista (facoltativo)", practitionerSelect)
        ),
        h("div", { className: "form-actions patient-booking-form__actions", "data-mobile-actions": true }, h("button", { className: "button button--secondary", type: "button", text: "Annulla", onClick: () => history.back() }), h("button", { className: "button", type: "submit" }, h("span", { text: "Mostra disponibilità" }), icon("arrow-right")))
      );
      const help = h("aside", { className: "card patient-booking-help" },
        h("div", { className: "patient-section-title" }, h("span", { className: "patient-round-icon patient-round-icon--large", "aria-hidden": "true" }, icon("calendar-check")), h("div", {}, h("h2", { text: "Prenotazione online" }), h("p", { className: "muted", text: "In pochi passaggi, quando vuoi." }))),
        h("ol", { className: "patient-booking-guide" },
          h("li", {}, h("span", { text: "1" }), h("div", {}, h("strong", { text: "Scegli la prestazione" }), h("p", { text: "Cerca e seleziona la visita che ti serve." }))),
          h("li", {}, h("span", { text: "2" }), h("div", {}, h("strong", { text: "Seleziona data e orario" }), h("p", { text: "Trova le prime disponibilità e scegli l’appuntamento più adatto a te." }))),
          h("li", {}, h("span", { text: "3" }), h("div", {}, h("strong", { text: "Controlla e conferma" }), h("p", { text: "Verifica i dettagli e completa la prenotazione." })))
        ),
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
        practitionerSelect.tabIndex = compact.matches ? 0 : -1;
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
      const returnToSlots = () => {
        review.hidden = true;
        bookingLayout.hidden = false;
        results.hidden = false;
        form.hidden = false;
        showStep(2);
        if (compact.matches) focusStage(results.querySelector("h2"));
        else bookingLayout.scrollIntoView({ block: "start" });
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
              ["user-round", "Professionista", practitioner ? `Dr. ${practitioner.first_name} ${practitioner.last_name}` : "Prima disponibilità", practitioner?.specialty || null],
              ["map-pin", "Sede", location?.name || "Sede selezionata", location?.address || null],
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
            focusStage(review.querySelector(".patient-booking-success h2"));
          } catch (error) {
            setBusy(button, false);
            review.querySelector(".alert--danger")?.remove();
            review.prepend(alertBox(error.status === 409 ? "L’orario non è più disponibile. Cerca un nuovo orario." : "Prenotazione non riuscita. Puoi riprovare senza creare duplicati.", "danger"));
          }
        };
      };
      const searchButton = form.querySelector("button[type=submit]");
      const fullDate = new Intl.DateTimeFormat("it-IT", { dateStyle: "full", timeZone: ROME_TZ });
      let searchGeneration = 0;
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
          const items = await scheduling.search(query);
          if (generation !== searchGeneration) return;
          if (!items.length) { results.replaceChildren(emptyState("Nessuna disponibilità", "Prova un’altra data, sede o prestazione.")); return; }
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
              "aria-label": fullDate.format(date), "aria-pressed": String(index === 0),
              onClick: () => { bookingDate.value = value; if (!compact.matches) bookingDate.focus(); form.requestSubmit(); }
            }, h("strong", { text: dayMonth }), h("small", { text: weekday })));
          }
          const list = h("div", { className: "card patient-slot-card" },
            h("div", { className: "card__header patient-slot-card__header" }, h("div", {}, h("h2", { text: "Prime disponibilità" }), h("p", { className: "muted", text: "Ecco un’anteprima delle prossime disponibilità per la prestazione selezionata." })), h("span", { className: "patient-inline-link" }, h("span", { text: "Queste sono solo alcune disponibilità" }), icon("arrow-right"))),
            h("div", { className: "patient-booking-query" },
              h("div", {}, h("strong", { text: selectedService?.name }), h("p", { text: selectedLocation?.name })),
              h("button", { className: "button button--secondary", type: "button", text: "Modifica ricerca", onClick: editSearch })
            ),
            dateTabs,
            h("div", { className: "patient-slot-list" })
          );
          for (const slot of items) {
            const practitioner = catalog.practitionerById.get(slot.practitioner_public_id); const location = catalog.locationById.get(slot.location_public_id);
            list.querySelector(".patient-slot-list").append(h("button", { className: "patient-slot-row", type: "button", onClick: () => { scheduling.selectSlot(slot); renderReview(slot); } },
              h("span", { className: "patient-slot-row__time" }, icon("clock"), h("strong", { text: formatDate(slot.starts_at, { timeStyle: "short", timeZone: ROME_TZ }) })),
              h("span", { className: "patient-slot-row__detail" }, icon("user-round"), h("span", {}, h("strong", { text: practitioner ? `${practitioner.first_name} ${practitioner.last_name}` : "Professionista disponibile" }), practitioner?.specialty ? h("small", { text: practitioner.specialty }) : null)),
              h("span", { className: "patient-slot-row__detail" }, icon("map-pin"), h("span", {}, h("strong", { text: location?.name || "Sede selezionata" }), location?.address ? h("small", { text: location.address }) : null)),
              h("span", { className: "patient-slot-row__price" }, icon("euro"), h("span", {}, h("strong", { text: money(selectedService?.price_amount, selectedService?.price_currency) }), h("small", { text: "Tariffa" }))),
              h("span", { className: "button", text: "Seleziona" })
            ));
          }
          results.replaceChildren(list);
          showStep(2);
          if (compact.matches) focusStage(list.querySelector("h2"));
          else if (event.submitter === null && document.activeElement === bookingDate) dateTabs.firstElementChild?.focus();
        } catch (error) {
          if (generation === searchGeneration && error.name !== "AbortError") results.replaceChildren(serviceError(error));
        } finally {
          if (generation === searchGeneration) setBusy(searchButton, false);
        }
      };
      form.addEventListener("change", (event) => {
        if (event.target === serviceSearch) return;
        ++searchGeneration; scheduling.invalidateSlot(); setBusy(searchButton, false); results.replaceChildren(); review.hidden = true; bookingLayout.hidden = false; results.hidden = false; form.hidden = false; showStep(1);
      });
      renderServiceChoices();
      body.replaceChildren(hero, stepper, bookingLayout, results, review);
    } catch (error) { body.replaceChildren(serviceError(error)); }
  })();
  return node;
}

export { reportTitle, reportServiceLabel, patientCatalog, iconFacts, appointmentFacts };
