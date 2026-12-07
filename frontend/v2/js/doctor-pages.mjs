import { formatClinicalDecimal } from "./clinical-values.mjs";
import { icon } from "./icons.mjs";
import { alertBox, backLink, emptyState, formatDate, h, loadingState, pagination, serviceError, setBusy, statusBadge, validationSummary } from "./components.mjs";
import { collectAllPages, normalizePage } from "./pagination-state.mjs";
import { reportEditState } from "./report-edit-state.mjs";
import { nurseAssignmentPanel } from "./doctor-nurse-assignments.mjs";
import { clinicalPatientContext } from "./clinical-patient-context.mjs";
import { allergyAlerts, allergyOverview, allergyStatementText, assertionStatusCode, currentObservations, isSourceInvalidated, missingCurrentValues, observationStatusCode, preferredReport, reportLabel, reportViewKind } from "./clinical-projections.mjs";
const missingValueNotices = (rows) => missingCurrentValues(rows).map((row) =>
  alertBox(`Nessun valore definitivo corrente per ${row.display || row.code || "il parametro"}: l'ultimo valore definitivo registrato è stato invalidato e un valore preliminare non lo sostituisce. Registrare un nuovo valore definitivo.`, "warning"));
const hasConfirmedAllergy = (dossier) => allergyAlerts(dossier?.allergies).confirmed.length > 0;

const main = (className) => h("main", { className: `page-main doctor-main ${className}`, id: "main-content", tabindex: "-1" });
const link = (href, label, iconName = null, className = "button button--secondary") => h("a", { className, href, "data-route": true }, iconName ? icon(iconName) : null, h("span", { text: label }));
const doctorDate = (value, options = { dateStyle: "medium" }) => formatDate(value, { timeZone: "Europe/Rome", ...options });
const timeOf = (value) => doctorDate(value, { timeStyle: "short" });
const valueOf = (row) => formatClinicalDecimal(row.value_numeric) ?? row.value_text ?? (row.value_boolean === null || row.value_boolean === undefined ? "Non disponibile" : row.value_boolean ? "Sì" : "No");
const ageOf = (dob) => {
  if (!dob) return null;
  const born = new Date(dob); if (Number.isNaN(born.valueOf())) return null;
  const now = new Date(); let age = now.getFullYear() - born.getFullYear();
  const m = now.getMonth() - born.getMonth(); if (m < 0 || (m === 0 && now.getDate() < born.getDate())) age -= 1;
  return age;
};
const initials = (name = "") => name.split(/\s+/).filter(Boolean).map((part) => part[0]).slice(0, 2).join("").toUpperCase();
const statusCopy = (status) => ({ PLANNED: "Pianificato", IN_PROGRESS: "In corso", COMPLETED: "Accesso completato", ENTERED_IN_ERROR: "Invalidato" }[status] || String(status || ""));

function doctorSafetyBanner(encounter, { reportFinalized = false } = {}) {
  const age = ageOf(encounter.patient.date_of_birth);
  const state = statusCopy(encounter.status).toUpperCase();
  return h("section", { className: "doctor-safety", "aria-label": "Contesto clinico del paziente" },
    h("div", { className: "doctor-safety__patient" }, h("span", { className: "doctor-avatar doctor-avatar--large", text: initials(encounter.patient.display_name) }), h("div", {}, h("strong", { text: encounter.patient.display_name.toUpperCase() }), h("span", { text: `Nato il ${doctorDate(encounter.patient.date_of_birth, { dateStyle: "short" })}${age !== null ? `  ·  ${age} anni` : ""}` }))),
    h("div", { className: "doctor-safety__visit" }, icon("heart-pulse"), h("div", {}, h("strong", { text: encounter.appointment.service_name }), h("span", { text: `${doctorDate(encounter.appointment.starts_at, { dateStyle: "medium" })} · ${timeOf(encounter.appointment.starts_at)}` }), h("span", { text: encounter.location?.name || "Sede non disponibile" }))),
    h("div", { className: "doctor-safety__state" }, h("span", { className: `doctor-state-dot${encounter.status === "ENTERED_IN_ERROR" ? " doctor-state-dot--danger" : ""}` }), h("strong", { text: state }), reportFinalized ? h("span", { text: "Referto finalizzato" }) : null)
  );
}

function doctorTabs(encounter, active) {
  const base = `/app/doctor/encounters/${encounter.public_id}`;
  const items = [[base, "Riepilogo", "summary"], [`${base}/observations`, "Parametri", "observations"], [`${base}/conditions`, "Problemi e allergie", "conditions"], [`${base}/report`, "Referto", "report"]];
  const nav = h("nav", {
    className: "doctor-tabs", "aria-label": "Sezioni accesso", tabindex: "0", "aria-describedby": "doctor-tabs-hint",
  }, ...items.map(([href, label, key]) => h("a", { className: key === active ? "doctor-tab doctor-tab--active" : "doctor-tab", href, "data-route": true, "aria-current": key === active ? "page" : undefined, text: label })));
  nav.addEventListener("keydown", (event) => {
    const vertical = nav.classList.contains("doctor-tabs--compact");
    const distance = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: vertical ? 2 : 0, ArrowUp: vertical ? -2 : 0 }[event.key];
    if (!distance) return;
    const links = [...nav.querySelectorAll("a")];
    const focused = links.indexOf(document.activeElement);
    const currentIndex = focused >= 0 ? focused : links.indexOf(nav.querySelector('[aria-current="page"]'));
    const next = Math.max(0, Math.min(links.length - 1, currentIndex + distance));
    event.preventDefault(); links[next]?.focus();
    links[next]?.scrollIntoView({ behavior: "instant", block: "nearest", inline: "nearest" });
  });
  const wrap = h("div", { className: "doctor-tabs-wrap" }, nav,
    h("p", { className: "doctor-tabs-hint", id: "doctor-tabs-hint" }, icon("arrow-left-right"), "Scorri per vedere tutte le sezioni · usa ← → da tastiera"));
  // Preserve the active section's visibility on narrow screens without scrolling the page itself.
  requestAnimationFrame(() => {
    if (!nav.isConnected || nav.scrollWidth <= nav.clientWidth + 1) return;
    const selected = nav.querySelector('.doctor-tab--active');
    if (!selected) return;
    const tab = selected.getBoundingClientRect();
    const strip = nav.getBoundingClientRect();
    nav.scrollLeft += (tab.left + tab.right - strip.left - strip.right) / 2;
  });
  return wrap;
}

function doctorWorklistRow(row) {
  const age = ageOf(row.patient.date_of_birth);
  const person = row.patient.display_name;
  const open = link(`/app/doctor/encounters/${row.public_id}`, "Apri", null, "button button--secondary");
  open.setAttribute("aria-label", `Apri accesso di ${person}`);
  return h("tr", { role: "row" },
    h("td", { role: "cell", dataset: { label: "Orario" } }, h("strong", { text: timeOf(row.appointment.starts_at) })),
    h("td", { role: "cell", dataset: { label: "Paziente" } }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", "aria-hidden": "true", text: initials(person) }), h("div", {}, h("strong", { text: person }), h("span", { text: `${doctorDate(row.patient.date_of_birth, { dateStyle: "short" })}${age !== null ? ` · ${age} anni` : ""}` })))),
    h("td", { role: "cell", dataset: { label: "Prestazione e sede" } }, h("div", { className: "doctor-service-cell" }, icon("activity"), h("div", {}, h("strong", { text: row.appointment.service_name }), h("span", { text: row.location?.name || "Sede non disponibile" })))),
    h("td", { role: "cell", dataset: { label: "Stato" } }, statusBadge(row.status)),
    h("td", { role: "cell", dataset: { label: "Azione" } }, open)
  );
}

function doctorWorklistTable(rows) {
  return h("div", { className: "doctor-table-wrap" }, h("table", { className: "doctor-table doctor-worklist-table", role: "table" },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, ...["Orario", "Paziente", "Prestazione e sede", "Stato", "Azione"].map((label) => h("th", { scope: "col", role: "columnheader", text: label })))),
    h("tbody", { role: "rowgroup" }, ...rows.map(doctorWorklistRow))
  ));
}

export function doctorTodayPage({ api, todayOnly = true }) {
  const node = main("doctor-today-page");
  // Keep the page heading in all request states, including 503 and retry.
  const heading = h("header", { className: "doctor-page-heading" }, h("div", {}, h("h1", { text: todayOnly ? "Oggi" : "Accessi" }), h("p")));
  const body = h("div", { className: "doctor-today__body" }, loadingState("Caricamento attività di oggi…"));
  node.append(heading, body);
  const load = async () => {
    const now = new Date();
    heading.querySelector("p").textContent = doctorDate(now, { dateStyle: "full" });
    body.replaceChildren(loadingState("Caricamento attività di oggi…"));
    try {
      // Encounters are the primary worklist. An unavailable reports service must not hide it.
      const [encountersOutcome, reportsOutcome] = await Promise.allSettled([collectAllPages((page, size) => api.listEncounters(page, size)), api.listReports(1, 3, null, "DRAFT")]);
      if (encountersOutcome.status === "rejected") throw encountersOutcome.reason;
      const rows = encountersOutcome.value.items
        .filter((row) => Number.isFinite(Date.parse(row.appointment?.starts_at)))
        .sort((a, b) => Date.parse(a.appointment.starts_at) - Date.parse(b.appointment.starts_at) || a.public_id.localeCompare(b.public_id));
      const dayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome", year: "numeric", month: "2-digit", day: "2-digit" });
      const today = dayFormat.format(now);
      const todayRows = rows.filter((row) => ["PLANNED", "IN_PROGRESS"].includes(row.status)
        && dayFormat.format(new Date(row.appointment.starts_at)) === today);
      const worklistRows = todayOnly ? todayRows : rows;
      const drafts = reportsOutcome.status === "fulfilled"
        ? (reportsOutcome.value.payload.items || []).filter((row) => row.status === "DRAFT") : [];
      const worklist = h("section", { className: "card doctor-card doctor-today__worklist" }, h("h2", { text: todayOnly ? "Prossimi accessi" : "Accessi assegnati" }), worklistRows.length ? doctorWorklistTable(worklistRows) : emptyState("Nessun accesso", todayOnly ? "Non risultano accessi clinici aperti per oggi." : "Non risultano accessi clinici assegnati."));
      const draftsCard = h("section", { className: "card doctor-card doctor-drafts" }, h("h2", { text: "Referti in bozza" }));
      if (reportsOutcome.status === "rejected") draftsCard.append(serviceError(reportsOutcome.reason, load));
      else if (drafts.length) for (const row of drafts.slice(0, 3)) draftsCard.append(h("div", { className: "doctor-draft-row" }, icon("file-text"), h("div", {}, h("strong", { text: "Paziente assegnato" }), h("span", { text: reportLabel(row.report_type) }), h("small", { text: `Creato ${doctorDate(row.created_at, { dateStyle: "short", timeStyle: "short" })}` })), link(`/app/doctor/reports/${row.public_id}`, "Apri")));
      else draftsCard.append(h("p", { className: "muted", text: "Nessuna bozza aperta." }));
      if (drafts.length) draftsCard.append(link("/app/doctor/reports?status=DRAFT", "Vedi tutte le bozze"));
      const next = todayRows.find((row) => row.status === "PLANNED" && Date.parse(row.appointment.starts_at) >= now.getTime());
      const nextCard = h("section", { className: "card doctor-card doctor-next" }, h("h2", { text: "Prossimo accesso" }));
      if (next) nextCard.append(h("div", { className: "doctor-next__panel" }, h("strong", { className: "doctor-next__time", text: timeOf(next.appointment.starts_at) }), h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(next.patient.display_name) }), h("div", {}, h("strong", { text: next.patient.display_name }), h("span", { text: doctorDate(next.patient.date_of_birth, { dateStyle: "short" }) }))), h("span", {}, icon("heart-pulse"), next.appointment.service_name), h("span", {}, icon("map-pin"), next.location?.name || "Sede"), link(`/app/doctor/encounters/${next.public_id}`, "Apri", null, "button")));
      else nextCard.append(h("p", { className: "muted", text: "Nessun prossimo accesso per oggi." }));
      body.replaceChildren(h("div", { className: "doctor-today-layout" }, worklist, h("aside", { className: "doctor-side-stack" }, nextCard, draftsCard)));
    } catch (error) {
      body.replaceChildren(serviceError(error, load, {
        title: "Non è stato possibile caricare gli accessi assegnati.",
        message: "Riprova tra qualche istante.",
        icon: "triangle-alert",
        className: "doctor-assigned-access-error",
      }));
    }
  };
  load(); return node;
}

export function doctorAccessesPage(args) { return doctorTodayPage({ ...args, todayOnly: false }); }

export function doctorPatientsPage({ api }) {
  const node = main("doctor-patients-page");
  const body = loadingState("Caricamento pazienti assegnati…"); node.append(body);
  const load = async () => {
    try {
      const result = await collectAllPages((page, size) => api.listEncounters(page, size));
      const map = new Map();
      for (const encounter of result.items) if (!map.has(encounter.patient.public_id)) map.set(encounter.patient.public_id, encounter);
      const rows = [...map.values()];
      body.replaceChildren(h("header", { className: "doctor-page-heading" }, h("div", {}, h("h1", { text: "Pazienti assegnati" }), h("p", { text: "Pazienti presenti negli accessi clinici autorizzati." }))), h("section", { className: "card doctor-card" }, rows.length ? h("div", { className: "doctor-patient-list" }, ...rows.map((row) => h("article", { className: "doctor-patient-row" }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(row.patient.display_name) }), h("div", {}, h("strong", { text: row.patient.display_name }), h("span", { text: `Nato il ${doctorDate(row.patient.date_of_birth, { dateStyle: "short" })}` }))), h("span", { text: row.appointment.service_name }), link(`/app/doctor/encounters/${row.public_id}`, "Apri accesso")))) : emptyState("Nessun paziente", "Non risultano pazienti negli accessi assegnati.")));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

function doctorAllergyWarning(dossier) {
  const { confirmed, verification } = allergyAlerts(dossier.allergies);
  const allergy = confirmed[0];
  const pending = verification.length
    ? alertBox(`Dichiarazione allergica da verificare: ${verification.map(allergyStatementText).join(", ")}. Registrata in un accesso clinico invalidato: richiede verifica clinica autorizzata prima di essere considerata confermata.`, "warning")
    : null;
  if (!allergy && !pending) {
    const { state } = allergyOverview(dossier.allergies);
    return alertBox(state === "NONE_KNOWN" ? "Nessuna allergia nota." : "Informazione sulle allergie non disponibile.", "info");
  }
  if (!allergy) return pending;
  const banner = h("section", { className: "doctor-allergy-alert" },
    icon("triangle-alert"),
    h("div", {},
      h("strong", { text: "Allergia documentata" }),
      h("b", { text: confirmed.map((row) => row.display || "Allergia presente").join(", ") })
    ),
    h("p", { text: "Prestare attenzione nella prescrizione di farmaci e nella scelta dei trattamenti." })
  );
  return pending ? h("div", { className: "stack" }, banner, pending) : banner;
}

function doctorSummary({ encounter, dossier, report }) {
  const latest = currentObservations(dossier.observations, 2);
  const problems = (dossier.problems || []).filter((row) => row.status === "ACTIVE");

  const left = h("div", { className: "doctor-content-stack" });

  left.append(h("section", { className: "card doctor-card doctor-reason" },
    h("div", { className: "doctor-card__header" },
      h("h2", {}, icon("calendar-days"), "Motivo della visita")
    ),
    h("p", { text: encounter.appointment.service_name })
  ));

  const vitalsContent = latest.length
    ? h("div", { className: "doctor-vital-list" }, ...latest.map((row) =>
        h("div", { className: "doctor-vital-row" },
          icon(row.display?.toLowerCase().includes("frequenza") ? "activity" : "heart-pulse"),
          h("span", {}, row.display, row.status === "PRELIMINARY" ? statusBadge("PRELIMINARY") : null),
          h("strong", { text: `${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}` }),
          h("time", { text: doctorDate(row.effective_at, { dateStyle: "medium", timeStyle: "short" }) })
        )
      ))
    : h("p", { className: "muted", text: "Nessun parametro disponibile." });
  const missing = missingValueNotices(dossier.observations);

  left.append(h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" },
      h("h2", {}, icon("activity"), "Ultimi parametri"),
      link(`/app/doctor/encounters/${encounter.public_id}/observations`, "Vedi tutti", "arrow-right", "doctor-inline-link")
    ),
    vitalsContent,
    ...missing
  ));

  const problemsContent = problems.length
    ? h("div", { className: "doctor-problem-list" }, ...problems.map((row) =>
        h("div", { className: "doctor-problem-row" },
          h("strong", { text: row.display || "Problema" }),
          statusBadge(assertionStatusCode(row))
        )
      ))
    : h("p", { className: "muted", text: "Nessun problema attivo." });

  left.append(h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" },
      h("h2", {}, icon("menu"), "Problemi attivi"),
      link(`/app/doctor/encounters/${encounter.public_id}/conditions`, "Gestisci", "arrow-right", "doctor-inline-link")
    ),
    problemsContent
  ));

  const details = h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("calendar-days"), "Dettagli accesso")),
    h("dl", { className: "doctor-details-list" },
      h("dt", { text: "Data e ora" }), h("dd", { text: `${doctorDate(encounter.appointment.starts_at, { dateStyle: "medium" })} · ${timeOf(encounter.appointment.starts_at)}` }),
      h("dt", { text: "Prestazione" }), h("dd", { text: encounter.appointment.service_name }),
      h("dt", { text: "Sede" }), h("dd", { text: encounter.location?.name || "Non disponibile" }),
      h("dt", { text: "Stato" }), h("dd", {}, statusBadge(encounter.status)),
      h("dt", { text: "Paziente" }), h("dd", { text: encounter.patient.display_name }),
      h("dt", { text: "Nato il" }), h("dd", { text: doctorDate(encounter.patient.date_of_birth, { dateStyle: "short" }) })
    )
  );

  const reportCard = h("section", { className: "card doctor-card doctor-report-summary" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("file-text"), "Referto"))
  );
  if (report) {
    reportCard.append(
      h("div", { className: "doctor-report-summary__state" },
        icon("file-text"),
        h("div", {},
          h("strong", { text: { draft: "Bozza presente", invalidated: "Referto invalidato" }[reportViewKind(report)] || "Referto disponibile" }),
          h("span", { text: reportLabel(report.report_type) })
        )
      ),
      link(`/app/doctor/reports/${report.public_id}`, "Apri referto", null, "button")
    );
  } else {
    reportCard.append(
      h("div", { className: "doctor-report-summary__state" },
        icon("file-text"),
        h("div", {},
          h("strong", { text: "Nessuna bozza presente" }),
          h("span", { text: "Crea una nuova bozza per redigere il referto di questa visita." })
        )
      ),
      link(`/app/doctor/encounters/${encounter.public_id}/report`, "Crea referto", "plus", "button")
    );
  }

  return h("div", { className: "doctor-encounter-layout" },
    left,
    h("aside", { className: "doctor-side-stack" }, details, reportCard)
  );
}
function mountClinicalCatalog({ form, loadCodes, categories, id }) {
  const select = form.elements.clinical_code_public_id;
  const submit = form.querySelector('[type="submit"]');
  const feedback = h("div", { id, className: "stack", tabindex: "-1", "aria-live": "polite" });
  select.setAttribute("aria-describedby", id);
  select.closest("label").after(feedback);
  const load = async () => {
    select.disabled = true;
    submit.disabled = true;
    feedback.replaceChildren(h("p", { className: "muted", text: "Caricamento catalogo clinico…" }));
    try {
      const result = await loadCodes();
      const choices = result.items.filter(item => categories.includes(item.category));
      select.replaceChildren(h("option", { value: "", text: "Seleziona" }),
        ...choices.map(item => h("option", { value: item.public_id, text: item.display })));
      if (!choices.length) {
        feedback.replaceChildren(alertBox("Il catalogo non contiene voci per questo modulo.", "warning"));
        return;
      }
      select.disabled = false;
      submit.disabled = false;
      feedback.replaceChildren();
    } catch {
      const retry = h("button", { type: "button", className: "button button--secondary", text: "Riprova catalogo",
        onClick: async () => {
          feedback.focus();
          await load();
          if (document.activeElement === feedback && !select.disabled) select.focus();
        },
      });
      feedback.replaceChildren(alertBox("Catalogo clinico non disponibile.", "danger"), retry);
    }
  };
  load();
  return () => (select.disabled ? feedback : select).focus();
}

function doctorObservationForm(api, encounter, reload) {
  const form = h("form", { className: "card doctor-card doctor-observation-form", id: "doctor-observation-form" }, h("h2", { text: "Registra parametro" }), h("label", { className: "field" }, "Parametro", h("select", { name: "clinical_code_public_id", required: true }, h("option", { value: "", text: "Seleziona un parametro" }))), h("label", { className: "field" }, "Valore", h("input", { name: "value_numeric", type: "number", step: "any", required: true })), h("label", { className: "field" }, "Unità di misura", h("input", { name: "unit_code", maxlength: "64", placeholder: "mmHg, bpm, %…" })), h("div", { className: "doctor-form-actions" }, h("button", { className: "button", type: "submit", text: "Registra" }), h("button", { className: "button button--secondary", type: "reset", text: "Annulla" })), h("p", { className: "doctor-form-note" }, icon("info"), "Il parametro verrà associato all’accesso clinico corrente."));
  const select = form.elements.clinical_code_public_id;
  mountClinicalCatalog({ form, loadCodes: () => collectAllPages((page, size) => api.listClinicalCodes(page, size)),
    categories: ["OBSERVATION", "VITAL"], id: "doctor-observation-catalog" });
  form.onsubmit = async (event) => { event.preventDefault(); if (select.disabled || validationSummary(form)) return; const button = form.querySelector('[type="submit"]'); setBusy(button, true); try { await api.createObservation(encounter.public_id, { clinical_code_public_id: select.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null, status: "FINAL" }); form.reset(); await reload(); } catch { form.prepend(alertBox("Registrazione non completata. Verifica lo stato dell’accesso.", "danger")); } finally { setBusy(button, false); } };
  return form;
}

function doctorObservations({ api, encounter, dossier, reload }) {
  const rows = dossier.observations || [];
  let table;
  if (rows.length) {
    const head = h("thead", {},
      h("tr", {}, ...["Data e ora", "Parametro", "Valore", "Stato"].map((label) =>
        h("th", { scope: "col", text: label })
      ))
    );
    const body = h("tbody", {}, ...rows.map((row) =>
      h("tr", {},
        h("td", { text: doctorDate(row.effective_at, { dateStyle: "medium", timeStyle: "short" }) }),
        h("td", { text: row.display }),
        h("td", {}, h("strong", { text: `${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}` })),
        h("td", {}, statusBadge(observationStatusCode(row)))
      )
    ));
    table = h("div", { className: "doctor-table-wrap" }, h("table", { className: "doctor-table" }, head, body));
  } else {
    table = emptyState("Nessun parametro", "Non risultano osservazioni visibili.");
  }

  const heading = h("header", { className: "doctor-section-heading" },
    h("div", {},
      h("h1", { text: "Parametri e osservazioni" }),
      h("p", { text: "Consulta i parametri rilevati e registra nuove misurazioni." }),
      ...missingValueNotices(rows)
    ),
    encounter.status === "IN_PROGRESS"
      ? h("a", { className: "button", href: "#doctor-observation-form" }, icon("plus"), h("span", { text: "Registra parametro" }))
      : null
  );

  const history = h("section", { className: "card doctor-card" }, h("h2", { text: "Storico parametri" }), table);
  const editor = encounter.status === "IN_PROGRESS"
    ? doctorObservationForm(api, encounter, reload)
    : h("section", { className: "card doctor-card" }, alertBox("L’accesso non è in corso: non è possibile registrare nuovi parametri.", "info"));

  return h("div", { className: "doctor-section-page" },
    heading,
    h("div", { className: "doctor-two-column" }, history, editor)
  );
}
function doctorAssertionForm(api, encounter, kind, reload, loadCodes) {
  const cfg = { allergies:["Aggiungi allergia","ALLERGY"], problems:["Aggiungi problema","PROBLEM"], medications:["Aggiungi farmaco","MEDICATION"] }[kind];
  const form = h("form", { className: "doctor-inline-form", hidden: true }, h("label", { className: "field" }, "Voce clinica", h("select", { name: "clinical_code_public_id", required: true }, h("option", { value: "", text: "Seleziona" }))), kind === "allergies" ? h("label", { className: "field" }, "Dichiarazione", h("select", { name: "assertion" }, h("option", { value: "PRESENT", text: "Presente" }), h("option", { value: "KNOWN_ABSENT", text: "Assenza nota" }), h("option", { value: "UNKNOWN", text: "Non noto" }))) : null, h("label", { className: "field" }, kind === "medications" ? "Dosaggio dichiarato" : "Nota", h("textarea", { name: "note", maxlength: "4000" })), h("div", { className: "doctor-form-actions" }, h("button", { className: "button", type: "submit", text: "Registra" }), h("button", { className: "button button--secondary", type: "button", text: "Annulla", onClick: () => { form.hidden = true; } })));
  const select = form.elements.clinical_code_public_id;
  const focusCatalog = mountClinicalCatalog({ form, loadCodes, categories: [cfg[1]], id: "doctor-" + kind + "-catalog" });
  form.onsubmit = async (event) => { event.preventDefault(); if (select.disabled || validationSummary(form)) return; const button = form.querySelector('[type="submit"]'); setBusy(button, true); try { let payload; if (kind === "allergies") payload = { clinical_code_public_id: select.value || null, assertion: form.elements.assertion.value, clinical_status: "ACTIVE", note: form.elements.note.value || null }; else if (kind === "medications") payload = { clinical_code_public_id: select.value, status: "ACTIVE", dosage_text: form.elements.note.value || null }; else payload = { clinical_code_public_id: select.value, status: "ACTIVE", note: form.elements.note.value || null }; await api.createClinicalAssertion(encounter.public_id, kind, payload); await reload(); } catch { form.prepend(alertBox("Registrazione non completata.", "danger")); } finally { setBusy(button, false); } };
  return { form, focusCatalog, label: cfg[0] };
}

function conditionSection({ api, encounter, title, kind, rows, columns, reload, loadCodes, iconName, danger = false }) {
  const { form, focusCatalog, label } = doctorAssertionForm(api, encounter, kind, reload, loadCodes);
  const action = encounter.status === "IN_PROGRESS" ? h("button", { className: "button button--secondary", type: "button", onClick: () => { form.hidden = !form.hidden; if (!form.hidden) focusCatalog(); } }, icon("plus"), h("span", { text: label })) : null;
  const table = h("div", { className: "doctor-table-wrap" }, h("table", { className: "doctor-table" }, h("thead", {}, h("tr", {}, ...columns.map((col) => h("th", { scope: "col", text: col.label })))), h("tbody", {}, ...rows.map((row) => h("tr", {}, ...columns.map((col) => h("td", {}, col.render(row))))))));
  return h("section", { className: "card doctor-card doctor-condition-card" }, h("div", { className: "doctor-card__header" }, h("h2", { className: danger ? "doctor-heading--danger" : "" }, icon(iconName), title), action), rows.length ? table : h("p", { className: "muted", text: "Nessuna informazione registrata." }), form);
}

function doctorConditions({ api, encounter, dossier, reload }) {
  let catalog;
  const loadCodes = () => catalog ??= collectAllPages((page, size) => api.listClinicalCodes(page, size))
    .catch(error => { catalog = null; throw error; });
  const colsBase = [{ label:"Voce", render:(row)=>h("strong", { text: row.assertion ? allergyStatementText(row) : row.display || "Informazione non disponibile" }) }, { label:"Stato", render:(row)=>statusBadge(assertionStatusCode(row)) }, { label:"Data di documentazione", render:(row)=>h("span", { text: doctorDate(row.recorded_at, { dateStyle:"medium" }) }) }];
  return h("div", { className: "doctor-section-page doctor-conditions-page" }, h("header", { className: "doctor-section-heading" }, h("div", {}, h("h1", { text: "Problemi e allergie" }), h("p", { text: "Consulta le informazioni cliniche rilevanti per la gestione della visita." }))), conditionSection({ api, encounter, title:"Allergie", kind:"allergies", rows:dossier.allergies || [], reload, loadCodes, iconName:"triangle-alert", danger:true, columns:[{label:"Allergene",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di documentazione",render:colsBase[2].render}] }), conditionSection({ api, encounter, title:"Problemi attivi", kind:"problems", rows:dossier.problems || [], reload, loadCodes, iconName:"heart-pulse", columns:[{label:"Problema",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di insorgenza",render:colsBase[2].render}] }), conditionSection({ api, encounter, title:"Farmaci dichiarati", kind:"medications", rows:dossier.medications || [], reload, loadCodes, iconName:"file-text", columns:[{label:"Farmaco",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di dichiarazione",render:colsBase[2].render}] }), alertBox("Alcune informazioni sono in sola lettura in base al contesto assistenziale corrente.", "info"));
}

function doctorNewReportDraft({ api, encounter, setLeaveGuard = () => {}, navigate = (path) => location.assign(path) }) {
  const form = h("form", { className: "card doctor-card doctor-new-report" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("file-text"), "Nuovo referto")),
    h("label", { className: "field" }, "Tipo", h("input", { name: "report_type", required: true, value: "VISIT_REPORT" })),
    h("label", { className: "field doctor-report-editor__label" }, "Testo del referto", h("textarea", { name: "body", required: true, placeholder: "Inserisci anamnesi, esame obiettivo, conclusioni e indicazioni…" })),
    h("p", { className: "doctor-form-note" }, icon("info"), "La creazione salva una bozza. Il referto potrà essere finalizzato solo dopo un salvataggio coerente.")
  );
  const state = reportEditState(() => form.elements.body.value, setLeaveGuard);
  const submit = h("button", { className: "button", type: "submit", text: "Crea bozza" });
  form.append(submit);
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (state.busy() || validationSummary(form)) return;
    setBusy(submit, true);
    try {
      let result;
      await state.run(async () => {
        result = await api.createReport(encounter.public_id, {
          report_type: form.elements.report_type.value,
          body: form.elements.body.value,
        });
        state.saved();
      });
      const id = result?.payload?.data?.public_id;
      if (id) navigate(`/app/doctor/reports/${id}`);
    } catch {
      form.prepend(alertBox("Bozza non creata. Il testo resta nell’editor.", "danger"));
    } finally {
      setBusy(submit, false);
    }
  };
  return h("div", { className: "doctor-report-page" },
    h("div", { className: "doctor-report-title" }, h("h1", { text: "Referto" }), h("span", { className: "badge badge--warning" }, icon("pencil"), "Bozza")),
    h("section", { className: "doctor-report-context" },
      h("div", {}, h("strong", { text: encounter.appointment.service_name }), h("span", { text: "Nuova bozza" })),
      h("div", {}, icon("file-text"), h("span", { text: "Stai creando il referto di questa visita." }))
    ),
    form
  );
}

/** C03.1 R9 / ADR-044 D5: failure of Start or Complete. A 404 means the access is no longer available to this Doctor
 * (check-in rectified by Reception, relationship revoked): the page drops the patient context ("gone"). */
export function encounterCommandFailure(error, { completing = false } = {}) {
  const status = Number(error?.status);
  if (status === 412) return { kind: "stale", message: "L’accesso è stato aggiornato in un’altra sessione.", detail: "Ricarica la pagina per vedere lo stato corrente." };
  if (status === 404) return { kind: "gone", message: "Questo accesso non è più disponibile.", detail: "Il check-in potrebbe essere stato rettificato dalla segreteria oppure l’autorizzazione è stata revocata. I dati del paziente non sono più mostrati." };
  return { kind: "failed", message: completing ? "Completamento non riuscito." : "Avvio non riuscito.", detail: null };
}

export function doctorEncounterPage({ api, id, section = "summary", setLeaveGuard = () => {}, navigate = (path) => location.assign(path), signal }) {
  const node = main("doctor-encounter-page"); const body = h("div", {}, loadingState("Caricamento contesto clinico…")); node.append(body);
  const mobileQuery = window.matchMedia("(max-width:63.99rem)");
  let placeCompactContent = () => {};
  mobileQuery.addEventListener("change", () => placeCompactContent(), { signal });
  const load = async () => {
    try {
      const encounterResult = await api.getEncounter(id); const encounter = encounterResult.payload.data; const etag = encounterResult.headers.get("ETag");
      const dossier = await api.getDossier(encounter.patient.public_id);
      const reportsResult = await api.listReports(1, 25, encounter.public_id); const report = preferredReport(reportsResult.payload.items);
      const tabs = doctorTabs(encounter, section);
      const isCompletable = encounter.status === "IN_PROGRESS";
      const actionFeedback = h("div", { className: "doctor-encounter-action-feedback" });
      // Keep encounter mutations outside report editors and their unsaved drafts.
      const canChangeEncounter = section === "summary" && (isCompletable || encounter.status === "PLANNED");
      const action = canChangeEncounter ? h("button", {
        className: `button${isCompletable ? " button--secondary doctor-complete-action" : ""}`, type: "button",
        onClick: async ({ currentTarget }) => {
          setBusy(currentTarget, true);
          actionFeedback.replaceChildren();
          let stale = false;
          try {
            if (isCompletable) await api.completeEncounter(encounter.public_id, etag);
            else await api.startEncounter(encounter.public_id, etag);
            await load();
            const safety = node.querySelector(".doctor-safety");
            if (safety) {
              safety.tabIndex = -1;
              safety.focus();
            }
          } catch (error) {
            const failure = encounterCommandFailure(error, { completing: isCompletable });
            stale = failure.kind !== "failed";
            const notice = alertBox(failure.message, "danger");
            if (failure.detail) notice.lastElementChild.append(h("p", { text: failure.detail }));
            notice.tabIndex = -1;
            if (failure.kind === "gone") {
              // R9: the patient context loaded before the rectification must not stay on screen.
              body.replaceChildren(notice, h("a", { className: "button button--secondary", href: "/app/doctor/today", "data-route": true, text: "Torna agli accessi di oggi" }));
            } else actionFeedback.append(notice);
            notice.focus();
          } finally {
            if (currentTarget.isConnected) { setBusy(currentTarget, false); currentTarget.disabled = stale; }
          }
        },
      }, isCompletable ? icon("circle-check-big") : null,
      h("span", { text: isCompletable ? "Completa accesso" : "Avvia accesso" })) : null;
      const allergy = doctorAllergyWarning(dossier);
      const toolbar = h("div", { className: "doctor-encounter-toolbar" }, backLink("/app/doctor/today", "Oggi"), action);
      const top = h("div", { className: "doctor-encounter-top" }, doctorSafetyBanner(encounter), allergy, toolbar, tabs);
      let content;
      if (section === "observations") content = doctorObservations({ api, encounter, dossier, reload: load });
      else if (section === "conditions") content = doctorConditions({ api, encounter, dossier, reload: load });
      else if (section === "report") {
        if (report) {
          const detail = await api.getReport(report.public_id);
          const fullReport = detail.payload.data;
          const reportEtag = detail.headers.get("ETag");
          const kind = reportViewKind(fullReport);
          content = kind === "draft"
            ? doctorDraftReport({ api, report: fullReport, encounter, etag: reportEtag, setLeaveGuard, reload: load })
            : kind === "invalidated"
              ? doctorInvalidatedReportWithNew({ api, report: fullReport, encounter, setLeaveGuard, navigate })
              : doctorFinalReport({ api, report: fullReport, encounter, reload: load });
        } else {
          content = doctorNewReportDraft({ api, encounter, setLeaveGuard, navigate });
        }
      }
        else {
          content = doctorSummary({ api, encounter, dossier, report, encounterEtag: etag, reload: load });
          if (["PLANNED", "IN_PROGRESS"].includes(encounter.status)) {
            const assignments = nurseAssignmentPanel(api, encounter.public_id);
            const title = assignments.querySelector("h2");
            content.querySelector(".doctor-content-stack").append(assignments);
            top.append(h("a", { className: "button button--secondary doctor-assignment-jump", href: "#nurse-assignments-title",
              onClick: (event) => {
                event.preventDefault();
                title.focus({ preventScroll: true });
                title.scrollIntoView({ block: "start" });
              } }, icon("activity"), "Attività infermieristiche", icon("arrow-right")));
          }
        }
      const mobileCompletion = h("div", { className: "doctor-mobile-completion" });
      const nav = tabs.querySelector("nav");
      body.replaceChildren(top, clinicalPatientContext(encounter.patient, hasConfirmedAllergy(dossier)), content, mobileCompletion);
      placeCompactContent = () => {
        const mobile = mobileQuery.matches;
        nav.classList.toggle("doctor-tabs--compact", mobile);
        if (mobile) {
          nav.removeAttribute("tabindex");
          nav.removeAttribute("aria-describedby");
        } else {
          nav.tabIndex = 0;
          nav.setAttribute("aria-describedby", "doctor-tabs-hint");
        }
        // V-02: only the confirmed red banner has a mobile placement; pending alerts and wrappers must stay visible.
        const allergyBanner = allergy?.classList?.contains("doctor-allergy-alert") ? allergy : allergy?.querySelector?.(".doctor-allergy-alert");
        allergyBanner?.classList.toggle("doctor-mobile-allergy", mobile);
        if (action) {
          if (mobile && isCompletable) mobileCompletion.append(action, actionFeedback);
          else toolbar.append(action, actionFeedback);
        }
      };
      placeCompactContent();
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  }; load(); return node;
}

function splitReportBody(body = "") {
  const sections = []; let current = { title:"Referto", lines:[] };
  const headings = /^(Anamnesi|Esame obiettivo|Conclusioni|Indicazioni)\s*$/i;
  for (const raw of String(body).split(/\r?\n/)) { const line = raw.trim(); const match = line.match(headings); if (match) { if (current.lines.join(" ").trim()) sections.push(current); current = { title: match[1], lines:[] }; } else if (line) current.lines.push(line); }
  if (current.lines.join(" ").trim() || !sections.length) sections.push(current);
  return sections;
}

// Lotto 2 / MB-15: only the invalidated report view asks for the historical consultation; any other view that meets a
// server refusal (the report was invalidated after the page loaded) reloads so the invalidated view and its warning appear.
function reportDocumentRows(api, report, { acknowledgeInvalidated = false, onSourceInvalidated = null } = {}) {
  const documents = (report.versions || []).flatMap((version) =>
    (version.documents || []).map((document) => ({ ...document, version_no: version.version_no }))
  );
  const list = h("div", { className: "doctor-document-list" });

  for (const row of documents) {
    const open = h("button", { className: "button button--secondary", type: "button", text: "Apri" });
    open.addEventListener("click", async () => {
      setBusy(open, true);
      try {
        const blob = await api.downloadDocument(row.public_id, { acknowledgeInvalidated });
        const url = URL.createObjectURL(blob);
        window.open(url, "_blank", "noopener");
        setTimeout(() => URL.revokeObjectURL(url), 1500);
      } catch (error) {
        if (isSourceInvalidated(error) && onSourceInvalidated) {
          list.prepend(alertBox("Il referto è stato invalidato: la pagina viene aggiornata con l'avvertenza prima di qualsiasi consultazione.", "warning"));
          await onSourceInvalidated();
        } else list.prepend(alertBox(isSourceInvalidated(error) ? "Documento di un referto invalidato: ricarica la pagina." : "Documento non disponibile.", "danger"));
      } finally {
        if (open.isConnected) setBusy(open, false);
      }
    });

    list.append(h("div", { className: "doctor-document-row" },
      h("span", { className: "doctor-document-icon" }, icon("file-text")),
      h("div", {},
        h("strong", { text: row.display_filename || row.category || "Documento clinico" }),
        h("span", { text: row.byte_size ? String(row.byte_size) : `Versione ${row.version_no}` })
      ),
      open
    ));
  }
  return { list, documents };
}
function doctorUploadForm(api, current, reload) {
  if (!current) return null;
  const form = h("form", { className:"doctor-upload-form" }, h("label", { className:"button button--secondary doctor-file-button" }, icon("plus"), h("span", { text:"Aggiungi documento" }), h("input", { name:"file", type:"file", accept:"application/pdf,image/jpeg,image/png", required:true })), h("input", { name:"category", type:"hidden", value:"REPORT" }));
  const input = form.elements.file;
  let uploading = false;
  input.addEventListener("change", async () => {
    if (uploading || !input.files?.length) return;
    // Capture the file before setBusy temporarily detaches the label's children.
    const data = new FormData(form);
    data.set("kind", "CLINICAL");
    data.set("target_type", "ReportVersion");
    data.set("target_public_id", current.public_id);
    const button = form.querySelector(".doctor-file-button");
    uploading = true;
    setBusy(button, true, "Caricamento…");
    try {
      await api.uploadDocument(data);
      await reload();
    } catch {
      form.prepend(alertBox("Caricamento non completato.", "danger"));
    } finally {
      setBusy(button, false);
      uploading = false;
    }
  });
  return form;
}

function doctorVersionTimeline(report, { invalidated = false } = {}) {
  const versions = [...(report.versions || [])].reverse();
  return h("div", { className:"doctor-version-timeline" }, ...versions.map((version, index) => h("article", { className:index===0?"doctor-version doctor-version--current":"doctor-version" }, h("span", { className:"doctor-version__number", text:`v${version.version_no}` }), h("span", { className:"doctor-version__dot" }), h("div", {}, h("strong", { text:version.status === "AMENDED" ? "Correzione" : version.status === "FINAL" ? "Finale" : "Bozza" }), index===0 ? (invalidated ? statusBadge("ENTERED_IN_ERROR") : h("span", { className:"badge badge--success", text:"Corrente" })) : null, h("span", { text:doctorDate(version.provenance?.recorded_at, { dateStyle:"medium", timeStyle:"short" }) }), version.provenance?.reason_code ? h("small", { text:`Motivo: ${version.provenance.reason_code.replaceAll("_"," ")}` }) : null))));
}

function doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload }) {
  const current = report.versions?.at(-1);
  const form = h("form", { className:"doctor-report-editor" }, h("label", { className:"doctor-report-editor__label" }, "Testo del referto", h("textarea", { name:"body", required:true, text:current?.body || "" })), h("div", { className:"doctor-report-editor__meta" }, h("span", { text:`Caratteri: ${(current?.body || "").length}` }), h("span", { text:`Ultimo salvataggio: ${doctorDate(current?.provenance?.recorded_at, { timeStyle:"short" })}` })));
  const state = reportEditState(()=>form.elements.body.value,setLeaveGuard);
  const save = h("button", { className:"button button--secondary", type:"button", text:"Salva bozza" }); const finalize=h("button", { className:"button", type:"button" }, icon("circle-check-big"), h("span", { text:"Finalizza referto" }));
  form.elements.body.addEventListener("input",()=>{finalize.disabled=state.dirty();form.querySelector('.doctor-report-editor__meta span').textContent=`Caratteri: ${form.elements.body.value.length}`;});
  const mutate=async(action,payload)=>{const controls=[save,finalize,form.elements.body];controls.forEach(c=>c.disabled=true);try{await state.run(async()=>{await api.changeReport(report.public_id,action,payload,etag);state.saved();});await reload();}catch{form.prepend(alertBox(action==="draft"?"Bozza non salvata.":"Finalizzazione non completata.","danger"));}finally{controls.forEach(c=>c.disabled=false);finalize.disabled=state.dirty();}};
  save.onclick=()=>mutate("draft",{body:form.elements.body.value}); finalize.onclick=()=>state.canFinalize()&&mutate("finalize",{});
  const docs=reportDocumentRows(api,report,{ onSourceInvalidated: reload }); const versions=h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")), report.versions?.some(v=>["FINAL","AMENDED"].includes(v.status)) ? doctorVersionTimeline(report) : emptyState("Nessuna versione finalizzata", "Le versioni del referto appariranno qui dopo la finalizzazione."));
  return h("div", { className:"doctor-report-page doctor-report-page--draft" }, h("div", { className:"doctor-report-title-row" }, h("div", {}, backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), h("div", { className:"doctor-report-title" }, h("h1", { text:"Referto" }), h("span", { className:"badge badge--warning" }, icon("pencil"), "Bozza"))), h("div")), h("section", { className:"doctor-report-context" }, h("div", {}, h("strong", { text:reportLabel(report.report_type) }), h("span", { text:`Ultimo salvataggio ${doctorDate(current?.provenance?.recorded_at, { timeStyle:"short" })}` })), h("div", {}, icon("file-text"), h("span", { text:"Stai modificando il referto di questa visita. Completa le informazioni e finalizza il referto." }))), h("div", { className:"doctor-report-layout" }, h("section", { className:"card doctor-card" }, form), h("aside", { className:"doctor-side-stack" }, h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("external-link"), "Allegati")), docs.documents.length ? docs.list : h("p", { className:"muted", text:"Nessun allegato." }), doctorUploadForm(api,current,reload)), versions)), h("div", { className:"doctor-sticky-actions" }, save, finalize, h("small", { text:"Dopo la finalizzazione il contenuto non potrà essere modificato direttamente." })));
}

// FE-40 / ADR-037: an invalidated report stays in the history for authorized staff, clearly marked as invalid,
// with no amendment or upload actions.
function doctorInvalidatedReport({ api, report, encounter }) {
  const current = report.versions?.at(-1); const sections = splitReportBody(current?.body); const docs = reportDocumentRows(api, report, { acknowledgeInvalidated: true });
  return h("div", { className:"doctor-report-page doctor-report-page--final" },
    backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"),
    h("div", { className:"doctor-report-final-layout" },
      h("div", { className:"doctor-content-stack" },
        h("div", { className:"doctor-report-title doctor-report-title--final" },
          h("div", {}, h("h1", { text:reportLabel(report.report_type) }), h("p", { text:"Invalidato: referto inserito per errore" })),
          statusBadge("ENTERED_IN_ERROR")),
        alertBox("Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche.", "danger"),
        h("article", { className:"card doctor-card doctor-report-paper", "aria-label":"Contenuto del referto invalidato" },
          ...sections.map((section) => h("section", { className:"doctor-report-section" }, h("h2", { text:section.title }), h("p", { text:section.lines.join(" ") }))))),
      h("aside", { className:"doctor-side-stack" },
        h("section", { className:"card doctor-card" },
          h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")),
          doctorVersionTimeline(report, { invalidated: true }),
          alertBox("Nessuna correzione o caricamento di documenti è possibile su un referto invalidato.", "info")),
        h("section", { className: "card doctor-card" },
          h("div", { className: "doctor-card__header" }, h("h2", {}, icon("external-link"), "Allegati storici di un documento invalidato")),
          docs.documents.length ? alertBox("Allegati conservati nello storico: appartengono a un documento invalidato e non devono essere utilizzati per assumere decisioni cliniche.", "warning") : null,
          docs.documents.length ? docs.list : h("p", { className: "muted", text: "Nessun documento." })))));
}

// ADR-037 (C01.2 final): an invalidated report stays in history; when the encounter still allows reporting, the
// responsible doctor can write a new report with its own identity (same encounter, next sequence).
function doctorInvalidatedReportWithNew({ api, report, encounter, setLeaveGuard, navigate }) {
  const writable = ["IN_PROGRESS", "COMPLETED"].includes(encounter.status);
  return h("div", { className: "doctor-content-stack" },
    doctorInvalidatedReport({ api, report, encounter }),
    writable ? doctorNewReportDraft({ api, encounter, setLeaveGuard, navigate }) : alertBox("L'accesso clinico non consente nuovi referti.", "info"));
}

function doctorFinalReport({ api, report, encounter, reload }) {
  const current=report.versions?.at(-1); const sections=splitReportBody(current?.body); const docs=reportDocumentRows(api,report,{ onSourceInvalidated: reload });
  return h("div", { className:"doctor-report-page doctor-report-page--final" }, backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), h("div", { className:"doctor-report-final-layout" }, h("div", { className:"doctor-content-stack" }, h("div", { className:"doctor-report-title doctor-report-title--final" }, h("div", {}, h("h1", { text:reportLabel(report.report_type) }), h("p", { text:`Finalizzato ${doctorDate(current?.provenance?.recorded_at, { dateStyle:"medium", timeStyle:"short" })}` })), h("span", { className:"badge badge--success" }, icon("circle-check-big"), "Finalizzato")), report.versions?.length>1 ? alertBox(`Stai visualizzando la versione più recente del referto (v${current.version_no}).`,"info") : null, h("article", { className:"card doctor-card doctor-report-paper" }, ...sections.map(section=>h("section", { className:"doctor-report-section" }, h("h2", { text:section.title }), h("p", { text:section.lines.join(" ") }))))), h("aside", { className:"doctor-side-stack" }, h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")), doctorVersionTimeline(report), link(`/app/doctor/reports/${report.public_id}/amend`, "Crea correzione", "file-text", "button button--block"), alertBox("Le versioni precedenti restano conservate. La correzione creerà una nuova versione del referto.","info")), h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("external-link"), "Documenti")), docs.documents.length?docs.list:h("p",{className:"muted",text:"Nessun documento."}),doctorUploadForm(api,current,reload)))));
}

function doctorAmendReport({ api, report, encounter, etag, setLeaveGuard, navigate }) {
  const current = report.versions?.at(-1);
  const form = h("form", { id: `doctor-amend-${report.public_id}`, className: "card doctor-card doctor-amend-form" });
  form.append(
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("file-text"), "Versione di partenza")),
    h("div", { className: "doctor-base-version" },
      h("span", { className: "doctor-version__number", text: `v${current.version_no}` }),
      h("div", {},
        h("strong", { text: current.status === "AMENDED" ? "Correzione corrente" : "Versione finale" }),
        h("span", { text: doctorDate(current.provenance?.recorded_at, { dateStyle: "medium", timeStyle: "short" }) })
      )
    ),
    h("label", { className: "field" },
      "Motivo della correzione",
      h("input", { name: "reason_code", required: true, pattern: "[A-Z0-9_]+", placeholder: "Esempio: THERAPY_CLARIFICATION" })
    ),
    h("label", { className: "field doctor-amend-body" },
      "Testo della nuova versione",
      h("textarea", { name: "body", required: true, text: current.body })
    )
  );

  const state = reportEditState(
    () => JSON.stringify([form.elements.reason_code.value, form.elements.body.value]),
    setLeaveGuard
  );
  const submit = h("button", { className: "button", type: "submit", form: form.id, text: "Crea correzione" });
  form.addEventListener("input", () => state.dirty());
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (state.busy() || validationSummary(form)) return;
    setBusy(submit, true);
    try {
      await state.run(async () => {
        await api.changeReport(report.public_id, "amendments", {
          reason_code: form.elements.reason_code.value,
          body: form.elements.body.value,
          base_version: current.version_no,
        }, etag);
        state.saved();
      });
      navigate(`/app/doctor/reports/${report.public_id}`);
    } catch {
      form.prepend(alertBox("Correzione non completata. Le modifiche restano nell’editor.", "danger"));
    } finally {
      setBusy(submit, false);
    }
  };

  const history = h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("clock"), "Storico versioni")),
    doctorVersionTimeline(report)
  );

  const next = h("section", { className: "card doctor-card doctor-what-next" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("info"), "Cosa succederà")),
    h("ol", {},
      h("li", { text: "Verrà creata una nuova versione del referto." }),
      h("li", { text: "Le versioni precedenti resteranno consultabili." }),
      h("li", { text: "La nuova versione diventerà quella corrente." })
    ),
    h("div", { className: "doctor-integrity-note" },
      icon("file-text"),
      h("div", {},
        h("strong", { text: "Integrità della documentazione" }),
        h("p", { text: "Tutte le versioni del referto sono conservate e tracciate. Nessuna versione viene modificata o cancellata." })
      )
    )
  );

  return h("div", { className: "doctor-report-page doctor-report-page--amend" },
    backLink(`/app/doctor/reports/${report.public_id}`, reportLabel(report.report_type)),
    h("header", { className: "doctor-section-heading" },
      h("div", {},
        h("h1", { text: "Crea correzione" }),
        h("p", { text: "Il referto originale resterà conservato." })
      )
    ),
    alertBox("Stai creando una nuova versione del referto. La versione precedente non verrà modificata o cancellata.", "info"),
    h("div", { className: "doctor-report-layout" },
      form,
      h("aside", { className: "doctor-side-stack" }, history, next)
    ),
    h("div", { className: "doctor-sticky-actions" },
      link(`/app/doctor/reports/${report.public_id}`, "Annulla"),
      submit
    )
  );
}
export function doctorReportDetailPage({ api, id, amendment = false, setLeaveGuard = () => {}, navigate = (path) => location.assign(path) }) {
  const node = main("doctor-report-detail-page");
  const body = h("div", {}, loadingState("Caricamento referto…"));
  node.append(body);
  const load = async () => {
    try {
      const result = await api.getReport(id);
      const report = result.payload.data;
      const encounter = (await api.getEncounter(report.encounter_public_id)).payload.data;
      const etag = result.headers.get("ETag");
      const kind = reportViewKind(report);
      const editing = kind !== "invalidated" && (amendment || kind === "draft");
      const warningDossier = editing ? await api.getDossier(encounter.patient.public_id) : null;
      const warning = warningDossier ? doctorAllergyWarning(warningDossier) : null;
      const view = kind === "invalidated"
        ? doctorInvalidatedReport({ api, report, encounter })
        : amendment
        ? doctorAmendReport({ api, report, encounter, etag, setLeaveGuard, navigate })
        : kind === "draft"
          ? doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload: load })
          : doctorFinalReport({ api, report, encounter, reload: load });
      body.replaceChildren(
        doctorSafetyBanner(encounter, { reportFinalized: ["FINAL", "AMENDED"].includes(report.status) }),
        ...(warning ? [warning] : []),
        clinicalPatientContext(encounter.patient, hasConfirmedAllergy(warningDossier)),
        view
      );
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
    }
  };
  load(); return node;
}

export function doctorReportsPage({ api }) {
  const node = main("doctor-reports-page");
  const body = loadingState("Caricamento referti…");
  node.append(body);

  const status = h("select", { id: "doctor-report-status" },
    h("option", { value: "", text: "Tutti i referti" }),
    h("option", { value: "DRAFT", text: "Bozze" }));
  status.value = new URLSearchParams(location.search).get("status") === "DRAFT" ? "DRAFT" : "";
  const filters = h("label", { className: "field", for: "doctor-report-status" }, "Stato", status);
  node.prepend(h("header", { className: "doctor-page-heading" },
    h("div", {}, h("h1", { text: "Referti" }), h("p", { text: "Bozze e versioni finalizzate degli accessi autorizzati." })), filters));
  let generation = 0;
  const load = async (page = 1) => {
    const current = ++generation;
    body.replaceChildren(loadingState());
    try {
      const result = await api.listReports(page, 25, null, status.value || null);
      if (current !== generation) return;
      const data = normalizePage(result.payload, page);
      const section = h("section", { className: "card doctor-card" });
      section.append(h("p", { text: data.total === 1 ? "1 referto" : data.total + " referti" }));
      if (data.items.length) {
        section.append(h("div", { className: "doctor-report-list" }, ...data.items.map((row) =>
          h("article", { className: "doctor-report-list-row" },
            h("div", {}, h("strong", { text: reportLabel(row.report_type) }),
              h("span", { text: doctorDate(row.created_at, { dateStyle: "medium", timeStyle: "short" }) })),
            statusBadge(row.status),
            link("/app/doctor/reports/" + row.public_id, "Apri")
          )
        )));
      } else {
        section.append(emptyState(status.value ? "Nessuna bozza" : "Nessun referto", "Nessun risultato per questo filtro."));
      }
      section.append(pagination({ page: data.page, hasNext: data.hasNext,
        onPrevious: () => load(data.page - 1), onNext: () => load(data.page + 1) }));
      body.replaceChildren(section);
    } catch (error) {
      if (current === generation) body.replaceChildren(serviceError(error, () => load(page)));
    }
  };
  status.onchange = () => load();
  load();
  return node;
}
