import { icon } from "./icons.mjs";
import {
  alertBox, confirmationDialog, emptyState, formatDate, h, loadingState,
  pageHeader, serviceError, setBusy, statusBadge, validationSummary,
} from "./components.mjs";
import { appointmentStatusCode } from "./clinical-projections.mjs";

const ROME_TZ = "Europe/Rome";
const todayLocal = () => new Intl.DateTimeFormat("en-CA", { timeZone: ROME_TZ }).format(new Date());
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
async function enrichAppointments(api, rows) {
  return Promise.all(rows.map(async (summary) => {
    try {
      const result = await api.getAppointment(summary.public_id);
      const detail = result.payload.data;
      const patientResult = await api.getPatient(detail.patient_public_id);
      return { ...summary, ...detail, patient: patientResult.payload.data };
    } catch {
      return { ...summary, patient: null };
    }
  }));
}
function practitionerName(catalog, id) {
  const row = catalog?.practitioners?.find((item) => item.public_id === id);
  return row ? `${row.first_name} ${row.last_name}` : "Professionista assegnato";
}
function practitionerDiscipline(catalog, id) {
  const row = catalog?.practitioners?.find((item) => item.public_id === id);
  return row?.registration_scheme || "";
}
async function loadCatalog(api) {
  try {
    const [services, locations, practitioners] = await Promise.all([api.listServices(1, 100), api.listLocations(1, 100), api.listPractitioners(1, 100)]);
    return { services: services.payload.items || [], locations: locations.payload.items || [], practitioners: practitioners.payload.items || [] };
  } catch { return { services: [], locations: [], practitioners: [] }; }
}
function receptionAppointmentTable(rows, catalog, { showPatient = true } = {}) {
  const wrap = h("div", { className: "reception-table-wrap" });
  const table = h("table", { className: "reception-table" },
    h("thead", {}, h("tr", {},
      h("th", { scope: "col", text: "Ora" }),
      showPatient ? h("th", { scope: "col", text: "Paziente" }) : null,
      h("th", { scope: "col", text: "Prestazione" }),
      h("th", { scope: "col", text: "Professionista" }),
      h("th", { scope: "col", text: "Stato" }),
      h("th", { scope: "col", text: "Azioni" })
    )), h("tbody"));
  for (const row of rows) {
    const patient = row.patient;
    table.tBodies[0].append(h("tr", { className: row.late ? "reception-table__late" : "" },
      h("td", { "data-label": "Ora" }, h("strong", { text: appointmentTime(row.starts_at) })),
      showPatient ? h("td", { "data-label": "Paziente" }, patient ? personChip(patient, { compact: true }) : h("span", { text: "Paziente" })) : null,
      h("td", { "data-label": "Prestazione" }, h("strong", { text: row.service_name || "Prestazione" })),
      h("td", { "data-label": "Professionista" }, h("span", { className: "reception-cell-stack" }, h("strong", { text: practitionerName(catalog, row.practitioner_public_id) }), practitionerDiscipline(catalog, row.practitioner_public_id) ? h("small", { text: practitionerDiscipline(catalog, row.practitioner_public_id) }) : null)),
      h("td", { "data-label": "Stato" }, statusBadge(appointmentStatusCode(row)), row.late ? h("small", { className: "reception-late", text: "In ritardo" }) : null),
      h("td", { "data-label": "Azioni" }, h("div", { className: "reception-row-actions" }, h("a", { className: "button button--secondary button--compact", href: `/app/reception/appointments/${row.public_id}`, "data-route": true, text: "Apri" }), h("span", { className: "reception-kebab", "aria-hidden": "true", text: "⋮" })))
    ));
  }
  wrap.append(table); return wrap;
}

export function receptionToday({ reception, api, session }) {
  const dateLabel = new Intl.DateTimeFormat("it-IT", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: ROME_TZ }).format(new Date());
  const titleIntro = `${dateLabel[0]?.toUpperCase() || ""}${dateLabel.slice(1)} · ${session?.organization?.name || "Centro Salus"}`;
  const node = main("Agenda di oggi", titleIntro, [routeButton("/app/reception/patients", "Cerca paziente", true, "search"), routeButton("/app/reception/book", "Nuova prenotazione", false, "plus")], "reception-dashboard");
  node.querySelector(".page-header")?.prepend(h("p", { className: "reception-greeting", text: `Buongiorno, ${(session?.principal?.display_name || "").split(" ")[0] || ""}` }));
  const body = h("div", { className: "reception-dashboard__body" }, loadingState("Caricamento agenda…")); node.append(body);
  const load = async () => {
    try {
      const rows = await reception.todayAppointments(todayLocal());
      const [detailed, catalog] = await Promise.all([enrichAppointments(api, rows.slice(0, 12)), loadCatalog(api)]);
      const waiting = detailed.filter((row) => row.status === "BOOKED").length;
      const noShow = detailed.filter((row) => row.status === "NO_SHOW").length;
      const metrics = h("section", { className: "reception-metrics", "aria-label": "Riepilogo agenda" },
        h("article", { className: "reception-metric" }, h("span", { className: "reception-metric__icon reception-metric__icon--success" }, icon("calendar-days")), h("div", {}, h("strong", { text: String(rows.length) }), h("span", { text: "visite oggi" }), h("small", { text: `${rows.filter((row) => ["CHECKED_IN", "FULFILLED"].includes(row.status)).length} già gestite` }))),
        h("article", { className: "reception-metric" }, h("span", { className: "reception-metric__icon reception-metric__icon--warning" }, icon("clock")), h("div", {}, h("strong", { text: String(waiting) }), h("span", { text: "da accogliere" }), h("small", { text: "Pazienti con visita prenotata" }))),
        h("article", { className: "reception-metric" }, h("span", { className: "reception-metric__icon reception-metric__icon--danger" }, icon("users")), h("div", {}, h("strong", { text: String(noShow) }), h("span", { text: "no-show" }), h("small", { text: noShow ? "Assenze registrate oggi" : "Nessuna assenza registrata" })))
      );
      const upcoming = h("section", { className: "card reception-dashboard__appointments" }, sectionTitle("Prossime visite", h("a", { href: "/app/reception/agenda", "data-route": true }, h("span", { text: "Vedi agenda completa" }), icon("arrow-right"))), detailed.length ? receptionAppointmentTable(detailed.slice(0, 8), catalog) : emptyState("Nessuna visita", "Non risultano appuntamenti per oggi.", routeButton("/app/reception/book", "Nuova prenotazione")));
      const recentPatients = [...new Map(detailed.filter((row) => row.patient).map((row) => [row.patient.public_id, row.patient])).values()].slice(0, 3);
      const recent = h("section", { className: "card reception-rail-card" }, sectionTitle("Pazienti recenti", h("a", { href: "/app/reception/patients", "data-route": true }, h("span", { text: "Vedi tutti" }), icon("arrow-right"))), h("div", { className: "reception-recent-list" }, ...recentPatients.map((patient) => h("a", { className: "reception-recent-patient", href: `/app/reception/patients/${patient.public_id}`, "data-route": true }, personChip(patient, { compact: true }), icon("arrow-right")))));
      const quick = h("section", { className: "card reception-rail-card" }, h("h2", { text: "Azioni rapide" }), h("div", { className: "reception-quick-list" },
        h("a", { href: "/app/reception/book", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("plus")), h("span", {}, h("strong", { text: "Nuova prenotazione" }), h("small", { text: "Crea un nuovo appuntamento" }))),
        h("a", { href: "/app/reception/patients/new", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("users")), h("span", {}, h("strong", { text: "Nuovo paziente" }), h("small", { text: "Registra un nuovo paziente" }))),
        h("a", { href: "/app/reception/book", "data-route": true }, h("span", { className: "reception-quick-list__icon" }, icon("calendar-days")), h("span", {}, h("strong", { text: "Cerca disponibilità" }), h("small", { text: "Verifica slot e orari" })))
      ));
      const notices = h("div", { className: "reception-note-grid" }, h("section", { className: "reception-info-box" }, icon("info"), h("div", {}, h("strong", { text: "Note operative" }), h("p", { text: "Controlla gli appuntamenti in ritardo e le eventuali assenze prima di contattare i pazienti." }))), h("section", { className: "reception-success-box" }, icon("circle-check-big"), h("div", {}, h("strong", { text: "Tutto operativo" }), h("p", { text: "La segreteria può procedere con agenda, check-in e prenotazioni." }))));
      body.replaceChildren(metrics, h("div", { className: "reception-dashboard__grid" }, h("div", { className: "reception-dashboard__main" }, upcoming, notices), h("aside", { className: "reception-dashboard__rail" }, recent, quick)));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

function patientForm(patient = {}, { creation = false } = {}) {
  return h("form", { className: "reception-patient-form", novalidate: true },
    h("section", { className: "card reception-form-section" }, h("h2", { text: "Dati anagrafici" }), h("div", { className: "grid grid--2" },
      h("label", { className: "field", for: "first-name" }, "Nome", h("input", { id: "first-name", name: "first_name", required: true, value: patient.first_name || "", readonly: patient.public_id ? true : undefined })),
      h("label", { className: "field", for: "last-name" }, "Cognome", h("input", { id: "last-name", name: "last_name", required: true, value: patient.last_name || "", readonly: patient.public_id ? true : undefined })),
      h("label", { className: "field", for: "dob" }, "Data di nascita", h("input", { id: "dob", name: "date_of_birth", type: "date", required: true, value: patient.date_of_birth || "", readonly: patient.public_id ? true : undefined })),
      creation ? h("label", { className: "field", for: "fiscal-code" }, "Codice fiscale", h("input", { id: "fiscal-code", name: "fiscal_code", maxlength: "32", value: patient.fiscal_code || "" })) : null
    )),
    h("section", { className: "card reception-form-section" }, h("h2", { text: "Contatti" }), h("div", { className: "grid grid--2" },
      h("label", { className: "field", for: "email" }, "E-mail", h("input", { id: "email", name: "email", type: "email", value: patient.email || "" })),
      h("label", { className: "field", for: "phone" }, "Telefono", h("input", { id: "phone", name: "phone", type: "tel", value: patient.phone || "" })),
      h("label", { className: "field reception-field--wide", for: "address" }, "Indirizzo", h("input", { id: "address", name: "address", value: patient.address || "" }))
    ))
  );
}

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
  form.onsubmit = async (event) => {
    event.preventDefault(); clearServerValidation(); form.querySelector(".error-summary")?.remove(); if (validationSummary(form)) return;
    setBusy(submit, true); const values = Object.fromEntries(new FormData(form)); Object.keys(values).forEach((key) => { if (values[key] === "") values[key] = null; });
    try { const row = await reception.createPatient(values); navigate(`/app/reception/patients/${row.public_id}`, { replace: true }); }
    catch (error) {
      if (error.status === 409) showFiscalCodeError();
      else form.prepend(alertBox("Non è stato possibile creare il paziente.", "danger"));
    }
    finally { setBusy(submit, false); }
  };
  node.append(h("div", { className: "reception-two-column reception-two-column--form" }, form, aside)); return node;
}

export function receptionPatientDetail({ id, reception, portal, api }) {
  const node = main("Dettaglio paziente", "Dati amministrativi e accesso al Portale Paziente.", [], "reception-patient-detail");
  node.querySelector(".page-header")?.remove();
  node.prepend(h("a", { className: "reception-back-link", href: "/app/reception/patients", "data-route": true }, icon("arrow-left"), h("span", { text: "Pazienti" })));
  const body = h("div", {}, loadingState()); node.append(body);
  const load = async () => {
    try {
      const patient = await reception.loadPatient(id); let appointments = []; let catalog = { practitioners: [] };
      try { const [result, cat] = await Promise.all([api.listAppointments({ patient_public_id: id, page: 1, page_size: 25 }), loadCatalog(api)]); appointments = result.payload.items || []; catalog = cat; } catch { /* optional enrichment */ }
      const form = patientForm(patient); const save = h("button", { className: "button", type: "submit", text: "Salva contatti" }); form.append(h("div", { className: "reception-form-actions" }, save)); form.hidden = true;
      const editButton = h("button", { className: "button button--secondary reception-patient-edit", type: "button" }, icon("pencil"), h("span", { text: "Modifica" }));
      const header = h("section", { className: "reception-patient-hero reception-patient-hero--detail" }, h("span", { className: "reception-avatar reception-avatar--xl", text: initials(patient) }), h("div", {}, h("h1", { text: fullName(patient) }), h("p", { text: [formatDate(patient.date_of_birth), age(patient.date_of_birth), patient.fiscal_code ? `${patient.fiscal_code.slice(0,10)}••••${patient.fiscal_code.slice(-1)}` : null].filter(Boolean).join(" · ") })), statusBadge(patient.status || "ACTIVE"), editButton);
      const contactCard = h("section", { className: "card reception-patient-card" }, sectionTitle("Contatti"), h("dl", { className: "reception-contact-list" }, h("div", {}, icon("mail"), h("dt", { text: "E-mail" }), h("dd", { text: patient.email || "Non disponibile" })), h("div", {}, icon("phone"), h("dt", { text: "Telefono" }), h("dd", { text: patient.phone || "Non disponibile" })), h("div", {}, icon("map-pin"), h("dt", { text: "Indirizzo" }), h("dd", { text: patient.address || "Non disponibile" }))));
      editButton.onclick = () => { form.hidden = !form.hidden; if (!form.hidden) { contactCard.hidden = true; form.querySelector("input:not([readonly])")?.focus(); } else contactCard.hidden = false; };
      form.onsubmit = async (event) => { event.preventDefault(); if (validationSummary(form)) return; setBusy(save, true); try { await reception.updatePatient(Object.fromEntries([...new FormData(form)].filter(([key]) => ["email", "phone", "address"].includes(key)))); form.prepend(alertBox("Contatti aggiornati.", "success")); } catch (error) { form.prepend(alertBox(error.status === 412 ? "I dati sono cambiati. Ricarica la pagina prima di salvare." : "Salvataggio non riuscito.", "danger")); } finally { setBusy(save, false); } };
      const portalCard = h("section", { className: "card reception-portal-card" }, h("div", { className: "reception-section-title" }, h("h2", { text: "Accesso portale" })), h("p", { className: "muted", text: "Il paziente può accedere al Portale Salus quando il collegamento account è attivo." }), h("div", { className: "reception-form-actions" }, h("button", { className: "button button--secondary", type: "button", onClick: async (event) => { const button = event.currentTarget; setBusy(button, true); try { const result = await portal.invite(id, "PATIENT_REQUESTED"); portalCard.prepend(alertBox(result.payload.data.delivery_succeeded ? "Invito inviato." : "Invito registrato, ma consegna non riuscita. Contatta l’assistenza.", result.payload.data.delivery_succeeded ? "success" : "warning")); } catch { portalCard.prepend(alertBox("Invito non completato.", "danger")); } finally { setBusy(button, false); } } }, icon("mail"), h("span", { text: "Reinvia invito" })), h("button", { className: "button button--danger", type: "button", onClick: () => confirmationDialog({ title: "Revocare l’accesso al portale?", message: "Il paziente non potrà più accedere finché non riceverà un nuovo invito.", confirmLabel: "Revoca accesso", danger: true, onConfirm: async () => { await portal.revoke(id, "PATIENT_REQUESTED"); portalCard.prepend(alertBox("Accesso revocato.", "success")); } }) }, icon("trash"), h("span", { text: "Revoca accesso" }))));
      const upcoming = appointments.filter((row) => row.status === "BOOKED").slice(0, 2); const recent = appointments.filter((row) => row.status !== "BOOKED").slice(0, 2);
      const appointmentList = (title, rows) => h("section", { className: "card reception-patient-visits" }, sectionTitle(title, h("a", { href: title === "Prossime visite" ? "/app/reception/book" : "/app/reception/agenda", "data-route": true }, h("span", { text: title === "Prossime visite" ? "Nuova prenotazione" : "Vedi tutte" }), icon("arrow-right"))), rows.length ? h("div", { className: "reception-mini-visits" }, ...rows.map((row) => { const practitioner = catalog.practitioners?.find((item) => item.public_id === row.practitioner_public_id); return h("a", { href: `/app/reception/appointments/${row.public_id}`, "data-route": true }, h("span", { className: "reception-mini-visits__date" }, icon("calendar-days"), h("span", {}, h("strong", { text: appointmentDate(row.starts_at) }), h("small", { text: appointmentTime(row.starts_at) }))), h("span", { className: "reception-mini-visits__service" }, h("span", {}, h("strong", { text: row.service_name }), practitioner ? h("small", { text: `${practitioner.first_name} ${practitioner.last_name}` }) : null), statusBadge(appointmentStatusCode(row))), h("span", { className: "button button--secondary button--compact", text: "Apri" })); })) : h("p", { className: "muted", text: "Nessuna visita disponibile." }));
      const consentCard = h("section", { className: "card reception-consent-card" }, sectionTitle("Consensi"), h("div", { className: "reception-consent-placeholder" }, icon("file-text"), h("div", {}, h("strong", { text: "Storico consensi" }), h("p", { text: "Il dettaglio dei consensi non è esposto nel contratto Reception corrente." }))));
      const limit = h("section", { className: "reception-inline-info reception-inline-info--strong" }, icon("info"), h("div", {}, h("strong", { text: "Accesso limitato" }), h("p", { text: "Come addetto alla reception puoi gestire solo le informazioni amministrative del paziente. I contenuti clinici non sono disponibili in questa area." })));
      body.replaceChildren(header, h("div", { className: "reception-two-column reception-patient-detail-grid" }, h("div", { className: "stack" }, contactCard, form, appointmentList("Prossime visite", upcoming), appointmentList("Visite recenti", recent)), h("aside", { className: "stack" }, portalCard, consentCard, limit)));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}
