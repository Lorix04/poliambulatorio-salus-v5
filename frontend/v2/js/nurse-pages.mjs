import { formatClinicalDecimal } from "./clinical-values.mjs";
// F42 — Nurse. Clinical actions use only encounter-scoped, authorized API projections.
// No client-side activity-completion state is invented: completion refers to the encounter.
import { icon } from "./icons.mjs";
import { alertBox, backLink, confirmationDialog, emptyState, formatDate, h, loadingState, mountDialog, serviceError, setBusy, statusBadge, summaryList, validationSummary } from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";
import { createServerOperation, serverOperationNotice } from "./doctor-logic.mjs";
import { clinicalPatientContext } from "./clinical-patient-context.mjs";
import { allergyChainReviewItemText, allergyTier, allergyOverview, pendingAllergyItemText, isSourceInvalidated, mayOpenWithoutRefresh, missingCurrentValues, missingValueNotice, reportDocumentGroupView, reportDocumentGroups, reportLabel, reportStatusText, summaryObservations } from "./clinical-projections.mjs";

const root = (extra = "") => h("main", { className: `page-main nurse-main ${extra}`, id: "main-content", tabindex: "-1" });
const dayKey = (value) => value ? new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(value)) : "";
const dateLabel = (date, options = { day: "2-digit", month: "2-digit", year: "numeric" }) => formatDate(date, options);
const timeLabel = (date) => dateLabel(date, { hour: "2-digit", minute: "2-digit" });
const letters = (value = "") => value.split(/\s+/).filter(Boolean).slice(0, 2).map((piece) => piece[0].toUpperCase()).join("");
const scopeLabel = (scope) => ({ VITAL_SIGNS: "Rilevazione parametri", CLINICAL_RECORD: "Supporto accesso" })[scope] || "Attività assegnata";
const areaLabel = (encounter) => encounter.location?.name || "Sede non disponibile";
const ageLabel = (dob) => {
  if (!dob) return "";
  const born = new Date(`${String(dob).slice(0, 10)}T12:00:00`);
  if (Number.isNaN(born.getTime())) return "";
  const now = new Date();
  let years = now.getFullYear() - born.getFullYear();
  if (now.getMonth() < born.getMonth() || (now.getMonth() === born.getMonth() && now.getDate() < born.getDate())) years--;
  return `${years} anni`;
};
const destination = (row) => `/app/nurse/encounters/${row.public_id}`;
// C06.1 PD-12: one identity line everywhere (name, birth date, age) from the authorized projection only. No identifier is
// invented: the projection carries no record number and a truncated UUID is not a clinical identifier (see C06.1 report).
// C06.1 review CS-13/CS-15: the birth date is a calendar date (never shifted by the browser's time zone) in neutral wording.
const birthDate = (dob) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dob || "")); return m ? `${m[3]}/${m[2]}/${m[1]}` : null; };
export const birthLabel = (dob) => { const date = birthDate(dob); if (!date) return "Data di nascita non disponibile"; const age = ageLabel(dob); return `Data di nascita ${date}${age ? ` · ${age}` : ""}`; };
const identityKey = (patient) => `${normal(patient?.display_name).replace(/\s+/g, " ").trim()}|${String(patient?.date_of_birth || "").slice(0, 10)}`;
/** C06.1 PD-12: patients of the Nurse's OWN authorized list who share name and birth date with another patient of that list
 * (no search beyond it). Returns their public ids. */
export function homonymPatients(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (!row?.patient?.public_id) continue;
    const key = identityKey(row.patient);
    if (!groups.has(key)) groups.set(key, new Set());
    groups.get(key).add(row.patient.public_id);
  }
  return new Set([...groups.values()].filter((ids) => ids.size > 1).flatMap((ids) => [...ids]));
}
const HOMONYM_TEXT = "Omonimo tra le tue attività: un altro paziente ha lo stesso nome e la stessa data di nascita. Verifica l’identità del paziente con le procedure di identificazione prima di registrare.";
// A static warning (role note: part of the page, not a live announcement) for persistent facts.
const staticWarning = (text, className = "") => { const box = alertBox(text, "warning"); box.setAttribute("role", "note"); if (className) box.classList.add(className); return box; };
// Review CS-11/FE-8: the list used for the homonym check could not be read: stated, never shown as «no homonym».
const HOMONYM_UNKNOWN_TEXT = "Controllo omonimi non disponibile: verifica l’identità del paziente con le procedure di identificazione prima di registrare.";
/** The rows of the Nurse's own list that count for homonyms (the same filter on «Oggi» and on the access page). */
const homonymRows = (items) => (items || []).filter((row) => row?.patient?.public_id && row?.appointment?.starts_at && row.status !== "ENTERED_IN_ERROR");
const homonymBadge = () => h("span", { className: "badge badge--warning nurse-homonym", text: "Omonimo: verifica l’identità" });
const nursePerson = (row, large = false, homonym = false) => h("div", { className: `nurse-person${large ? " nurse-person--large" : ""}` },
  h("span", { className: "nurse-avatar", "aria-hidden": "true", text: letters(row.patient.display_name) }),
  h("div", {}, h("strong", { text: row.patient.display_name }), h("span", { text: birthLabel(row.patient.date_of_birth) }),
    homonym ? homonymBadge() : null));
const nurseStatus = (row) => {
  const status = row.status;
  const [label, glyph] = status === "COMPLETED" ? ["Completato", "circle-check-big"] : status === "IN_PROGRESS" ? ["In corso", "activity"] : status === "PLANNED" ? ["Da eseguire", "clock"] : ["Non disponibile", "circle"];
  return h("span", { className: `nurse-status nurse-status--${status.toLowerCase()}` }, icon(glyph), h("span", { text: label }));
};
const heading = (title, subtitle) => h("header", { className: "nurse-heading" }, h("h1", { text: title }), h("p", { text: subtitle }));
const card = (title, className, ...content) => h("section", { className: `nurse-card ${className}` }, h("h2", { text: title }), ...content);
// C06 review R05-A1: the notice is built complete (message, outcome list, actions) before it enters the live region.
let noticeCount = 0;
const notify = (target, message, tone = "info", ...extras) => {
  target.querySelector(".nurse-message")?.remove();
  const box = alertBox(message, tone);
  box.lastElementChild.id = `nurse-notice-${++noticeCount}`;
  box.lastElementChild.append(...extras.filter(Boolean));
  const node = h("div", { className: "nurse-message" }, box); target.prepend(node); return node;
};
// R05-A4 / R04-F2: an action of a notice is described by the notice, so focusing it still conveys what happened.
const describedAction = (notice, button) => { button.setAttribute("aria-describedby", notice.querySelector(".alert").lastElementChild.id); button.focus(); };

function nurseTable(rows, { actions = true, onOpen = null, completed = false, homonyms = new Set() } = {}) {
  const columns = ["Ora", "Paziente", "Attività", "Area", "Stato", ...(actions ? ["Azione"] : [])];
  const cell = (label, ...content) => h("td", { role: "cell", dataset: { label } }, ...content);
  return h("div", { className: "nurse-table-scroll" }, h("table", { className: "nurse-table", role: "table" },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, ...columns.map((name) => h("th", { scope: "col", role: "columnheader", text: name })))),
    h("tbody", { role: "rowgroup" }, ...rows.map((row) => {
      // C06.1 PD-12: the accessible name tells two patients with the same name apart (birth date and time of the activity)
      // and, like the visible badge, states a homonym (review A11Y-3).
      const homonym = homonyms.has(row.patient.public_id);
      const open = { className: "nurse-button nurse-button--small", text: "Apri attività",
        "aria-label": `Apri attività di ${row.patient.display_name}, data di nascita ${birthDate(row.patient.date_of_birth) || "non disponibile"}, ore ${timeLabel(row.appointment.starts_at)}, ${row.appointment.service_name || scopeLabel(row.task_scope)}${homonym ? ", omonimo" : ""}` };
      return h("tr", { role: "row" },
        cell("Ora", h("strong", { text: timeLabel(completed ? (row.completed_at || row.appointment.starts_at) : row.appointment.starts_at) })),
        cell("Paziente", nursePerson(row, false, homonym)),
        cell("Attività", scopeLabel(row.task_scope)),
        cell("Area", areaLabel(row)),
        cell("Stato", nurseStatus(row)),
        actions ? cell("Azione", onOpen
          ? h("button", { ...open, type: "button", onClick: () => onOpen(row) })
          : h("a", { ...open, href: destination(row), "data-route": true })) : null);
    }))));
}

function nextActivity(row, onOpen, homonyms = new Set()) {
  const panel = card("Prossima attività", "nurse-next");
  if (!row) { panel.append(h("p", { className: "nurse-muted", text: "Nessuna attività da svolgere." })); return panel; }
  panel.append(nursePerson(row, true, homonyms.has(row.patient.public_id)),
    h("div", { className: "nurse-next__details" },
      h("div", {}, icon("calendar-days"), h("strong", { text: timeLabel(row.appointment.starts_at) })),
      h("div", {}, icon("file-text"), h("span", { text: scopeLabel(row.task_scope) })),
      h("div", {}, icon("map-pin"), h("span", { text: areaLabel(row) }))
    ), h("button", { type: "button", className: "nurse-button nurse-button--block", text: "Apri attività", onClick: () => onOpen(row) }));
  return panel;
}

const readonlyNotice = () => h("div", { className: "nurse-scope-notice", role: "note" }, icon("info"), h("div", {},
  h("strong", { text: "Solo le tue attività assegnate" }),
  h("p", { text: "Qui vedi esclusivamente gli accessi autorizzati per il tuo ruolo. I dati non pertinenti non sono disponibili." })));

// A nurse's clinical work may not be completed simply because a vital observation was saved.
// This label must not be confused with a separate task-completion endpoint (which doesn't exist).
function completedExplanation() {
  return h("p", { className: "nurse-caption", text: "Gli elementi in questa sezione sono accessi clinici completati, non conferme di completamento delle singole attività." });
}

export function nurseTodayPage({ api, session = null, mode = "today", setLeaveGuard, holdLeave, confirmLeave = (action) => action() }) {
  const node = root("nurse-today-page"); protectTypedValues(setLeaveGuard, node);
  const body = h("div", { className: "nurse-dashboard-body" }, loadingState("Caricamento attività assegnate…")); node.append(body);
  // R01-BL-20: the activity on screen belongs to the page, not to one reading of the lists: refreshing the lists never
  // rebuilds it, and the late answer about an activity no longer on screen does not bring that activity back.
  const summaryHost = h("div", { className: "nurse-dashboard-summary" });
  const selection = h("section", { className: "nurse-selection", id: "nurse-activity-detail", "aria-label": "Dettaglio attività selezionata" });
  let homonyms = new Set();
  let generation = 0;
  let reading = 0;
  let opening = null;   // the reading that will open an activity
  const load = async (preferredId = null, { listsOnly = false } = {}) => {
    // RV8-5: refreshing the lists waits for an activity being opened, it never cancels it.
    while (listsOnly && opening) await opening;
    const current = read(preferredId, listsOnly);
    if (preferredId) opening = current;
    try { await current; } finally { if (opening === current) opening = null; }
  };
  const read = async (preferredId, listsOnly) => {
    const run = ++reading, opened = generation;
    // RV5-1: another activity chosen while these lists were being read stays on screen; only the lists change.
    const chosenMeanwhile = () => generation !== opened;
    try {
      const fetched = await collectAllPages((page, size) => api.listEncounters(page, size));
      if (run !== reading) return;
      const all = homonymRows(fetched.items);
      const today = dayKey(new Date());
      const matches = mode === "today" ? all.filter((row) => dayKey(row.appointment.starts_at) === today || (row.status === "COMPLETED" && dayKey(row.completed_at) === today)) : all;
      const sorted = matches.sort((a, b) => new Date(a.appointment.starts_at) - new Date(b.appointment.starts_at));
      const pending = sorted.filter((row) => (row.status === "PLANNED" || row.status === "IN_PROGRESS") && (mode !== "today" || dayKey(row.appointment.starts_at) === today));
      const done = sorted.filter((row) => row.status === "COMPLETED" && (mode !== "today" || dayKey(row.completed_at) === today));
      const label = mode === "today" ? "Attività di oggi" : mode === "accesses" ? "Accessi assegnati" : "Attività assegnate";
      const intro = mode === "today" ? dateLabel(new Date(), { dateStyle: "full" }) : mode === "accesses" ? "Accessi clinici autorizzati, anche dei giorni precedenti." : "Attività da svolgere negli accessi autorizzati.";
      homonyms = homonymPatients(all);
      const open = async (row, scroll = true, retainOnError = false) => {
        const ticket = ++generation;
        if (!retainOnError) selection.replaceChildren(loadingState("Caricamento attività…"));
        try {
          // Always check the encounter again: list rows are never an authorization token.
          const response = await api.getEncounter(row.public_id);
          if (ticket !== generation || !selection.isConnected) return;
          const encounter = response.payload.data;
          const dossier = await api.getDossier(encounter.patient.public_id);
          if (ticket !== generation || !selection.isConnected) return;
          checkSamePatient(encounter, dossier);
          const detail = nurseActivityDetail({ api, session, encounter, dossier, etag: response.headers?.get("ETag"),
            homonym: homonyms.has(encounter.patient.public_id), holdLeave,
            // the detail still on screen is opened again, now editable; otherwise only the lists say what happened to it
            onStarted: () => (detail.isConnected ? load(row.public_id) : load(null, { listsOnly: true })), onRefresh: () => open(row, false, true) });
          selection.replaceChildren(detail);
          if (scroll || retainOnError) {
            detail.focus({ preventScroll: true });
            detail.scrollIntoView({ block: "start" });
          }
        } catch (error) {
          if (retainOnError) throw error;
          if (ticket !== generation || !selection.isConnected) return;
          const failure = error?.patientMismatch ? mismatchNotice() : serviceError(error, () => open(row));
          selection.replaceChildren(failure);
          if (scroll) {
            failure.tabIndex = -1;
            failure.focus({ preventScroll: true });
            failure.scrollIntoView({ block: "start" });
          }
        }
      };
      const choose = (row) => confirmLeave(() => open(row));
      const worklist = card(mode === "activities" ? "Attività da svolgere" : "Attività da svolgere", "nurse-pending", pending.length ? nurseTable(pending, { onOpen: choose, homonyms }) : emptyState("Nessuna attività da svolgere", "Non risultano attività da svolgere negli accessi assegnati."));
      const completed = card(mode === "today" ? "Completate oggi" : "Accessi completati", "nurse-completed", done.length ? nurseTable(done, { actions: false, completed: true, homonyms }) : emptyState("Nessun accesso completato", "Non risultano accessi completati nella selezione."), completedExplanation());
      const summary = h("div", { className: "nurse-summary-layout" },
        h("div", { className: "nurse-worklists" }, worklist, mode === "activities" ? null : completed),
        h("aside", { className: "nurse-sidebar" }, nextActivity(pending[0], choose, homonyms), readonlyNotice()));
      summaryHost.replaceChildren(heading(label, intro), summary);
      if (listsOnly || chosenMeanwhile()) return;
      body.replaceChildren(summaryHost, selection);
      // C06.1 PD-07 (FE-64): no activity is opened until the Nurse chooses one, so no patient's dossier is read (and no
      // DOSSIER_READ is audited) without a selection. Only the activity just started by the Nurse is opened again.
      const chosen = preferredId && pending.find((item) => item.public_id === preferredId);
      if (chosen) open(chosen, true);   // review FE-12: the Nurse just started it, focus moves to it
      else selection.replaceChildren(h("div", { className: "nurse-empty-detail", text: "Seleziona un’attività per visualizzare i dati clinici autorizzati." }));
    } catch (error) {
      if (run !== reading || listsOnly || chosenMeanwhile()) return;   // the lists stay as they were: the activity on screen is never replaced
      body.replaceChildren(serviceError(error, () => load()));
    }
  };
  load(); return node;
}

const normal = (value) => String(value || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
export function mapVitalCodes(codes) {
  const valid = codes.filter((item) => ["OBSERVATION", "VITAL"].includes(item.category));
  const by = (loinc, labels) => valid.find((item) => item.code === loinc) || valid.find((item) => labels.some((r) => r.test(normal(item.display))));
  return {
    systolic: by("8480-6", [/sistolica/, /systolic/]),
    diastolic: by("8462-4", [/diastolica/, /diastolic/]),
    heart: by("8867-4", [/frequenza cardiaca/, /heart rate/, /frequenza del polso/]),
    saturation: by("59408-5", [/saturazione/, /spo2/, /ossimetr/]),
    notes: valid.find((item) => /note infermieristiche|nursing note|nota infermieristica/.test(normal(item.display))) || null,
  };
}

// C11-QA Q-19: send the unit the organization's catalog accepts (ADR-048 §6, exact code); the fixed label is only the default
// when the catalog declares no unit or accepts the label itself.
/** C11-QA Q-19 follow-up: a readable label for a UCUM unit code (display only; the payload keeps the exact code). */
// "/min" stays "/min": it is any per-minute value (heart or respiratory rate), never relabelled as beats (review F3).
const UNIT_LABELS = { "mm[Hg]": "mmHg" };
export function unitLabel(code) {
  return code ? UNIT_LABELS[code] || code : "";
}

const UNIT_SYNONYMS = { mmHg: ["mm[Hg]"], bpm: ["/min"] };
export function vitalUnit(code, fallback) {
  const units = code?.unit_codes || [];
  if (!units.length || units.includes(fallback)) return fallback;
  // Only a known UCUM synonym of the typed unit (review F4); anything else keeps the default and the server refuses it.
  return (UNIT_SYNONYMS[fallback] || []).find((unit) => units.includes(unit)) || fallback;
}

function vitalInput(label, name, suffix, { max, min = 1, disabled = false } = {}) {
  const id = `nurse-${name}`;
  const unitId = `${id}-unit`;
  return h("div", { className: "nurse-field" }, h("label", { for: id, text: label }), h("div", { className: "nurse-input-wrap" },
    h("input", { id, name, type: "number", inputmode: "decimal", step: "any", min, max, disabled, placeholder: "—",
      "aria-describedby": unitId }),
    h("span", { id: unitId, className: "nurse-unit", text: suffix })));
}

// C06.1 PD-07 (FE-67): the same review step on every viewport. Before any write it shows the patient (identity line and
// homonym warning), the access, and each parameter with value and unit; «Torna ai campi» is the safe default action.
let reviewSequence = 0;
function observationReview(encounter, readings, submit, onConfirm, { homonym = false, notes = [] } = {}) {
  const n = ++reviewSequence;
  const title = h("h2", { id: "nurse-review-title", text: "Controlla le rilevazioni" });
  // Review A11Y-3: the patient identity (and the homonym warning) is part of the dialog's description, so it is announced
  // when the dialog opens, before the safe default action.
  const patientId = `nurse-review-patient-${n}`, homonymId = `nurse-review-homonym-${n}`;
  const dialog = h("dialog", { className: "dialog nurse-review-dialog", "aria-labelledby": title.id,
    "aria-describedby": homonym || homonym === null ? `${patientId} ${homonymId}` : patientId },
    h("div", { className: "dialog__header" }, title),
    h("div", { className: "dialog__body" },
      h("div", { className: "nurse-review-patient", id: patientId },
        h("strong", { text: encounter.patient.display_name }),
        h("span", { text: birthLabel(encounter.patient.date_of_birth) }),
        homonym ? homonymBadge() : null
      ),
      homonym || homonym === null ? h("p", { className: "nurse-review-note", id: homonymId, text: homonym ? HOMONYM_TEXT : HOMONYM_UNKNOWN_TEXT }) : null,
      summaryList([
        ["Accesso", `${scopeLabel(encounter.task_scope)} · ${encounter.appointment.service_name}`],
        ["Data e ora", `${dateLabel(encounter.appointment.starts_at)} · ${timeLabel(encounter.appointment.starts_at)}`],
        ["Sede", areaLabel(encounter)],
      ]),
      h("h3", { className: "nurse-review-subtitle", text: "Da registrare" }),
      summaryList(readings.map(({ label, payload }) => [
        label, [payload.value_numeric != null ? formatClinicalDecimal(String(payload.value_numeric)) : payload.value_text, unitLabel(payload.unit_code)].filter(value => value != null && value !== "").join(" "),
      ])),
      ...notes.map((text) => h("p", { className: "nurse-review-note", text }))
    ),
    h("div", { className: "dialog__actions" },
      // Re-review R08 NEW-2: explicit initial focus on the safe action (a scrolling body could otherwise take it).
      h("button", { className: "button button--secondary", type: "button", text: "Torna ai campi", autofocus: true,
        onClick: () => dialog.close() }),
      h("button", { className: "button", type: "button", text: "Conferma registrazione",
        onClick: () => { if (dialog.open) dialog.close("record"); } })
    )
  );
  mountDialog(dialog, submit);
  dialog.addEventListener("close", () => {
    if (dialog.returnValue === "record" && submit.isConnected && !submit.disabled) onConfirm();
  }, { once: true });
  return dialog;
}

// C06.1 EXT-C06-01: what a stopped batch may state, built only from each reading's own outcome (saved, rejected by the
// server, not sent, uncertain). A pressure is «registrata solo in parte» only when the other half is CERTAINLY not saved
// (refused or never sent); an uncertain half is never stated as not saved. No clinical judgement.
const CERTAINLY_NOT_SAVED = new Set(["rejected", "expired", "not-sent"]);
/** C06.1 review C061-CS-1 / FE-9: outcome of one write. Aligned with the shared ADR-049 classifier (doctor-logic
 * settledOutcome) on what may have committed (no status, 408, 5xx, 409 IDEMPOTENCY_REQUEST_IN_PROGRESS: uncertain), and
 * deliberately more cautious on two points (review IR-15): a 2xx with an unreadable body is uncertain here (the re-read
 * reconciles), and a 401 is a certain non-save of this attempt (the session is checked before any write: expired). Any
 * other 4xx is a refusal (rejected). */
export function writeOutcome(error) {
  const status = Number(error?.status) || 0;
  if (!status || (status >= 200 && status < 300) || status === 408 || status >= 500) return "uncertain";
  if (status === 409 && error?.code === "IDEMPOTENCY_REQUEST_IN_PROGRESS") return "uncertain";
  if (status === 401) return "expired";
  return status >= 400 ? "rejected" : "uncertain";
}
function pressureFact(systolic, diastolic) {
  const halves = [["sistolica", systolic], ["diastolica", diastolic]];
  const other = (half) => halves.find((item) => item !== half);
  const saved = halves.find(([, value]) => value === "saved");
  const uncertain = halves.find(([, value]) => value === "uncertain");
  if (saved && other(saved)[1] === "saved") return null;
  if (saved && CERTAINLY_NOT_SAVED.has(other(saved)[1])) return `Pressione arteriosa registrata solo in parte: ${saved[0]} salvata, ${other(saved)[0]} non salvata.`;
  if (saved) return `Pressione arteriosa: ${saved[0]} salvata; esito della ${other(saved)[0]} incerto, potrebbe essere stata salvata. Rileggi le rilevazioni prima di inviare di nuovo la pressione.`;
  if (uncertain && CERTAINLY_NOT_SAVED.has(other(uncertain)[1])) return `Pressione arteriosa: esito della ${uncertain[0]} incerto, potrebbe essere stata salvata; ${other(uncertain)[0]} non salvata. Rileggi le rilevazioni prima di inviare di nuovo la pressione.`;
  return null;  // neither half saved nor uncertain: the outcome list already says that nothing of the pressure was saved
}
export function batchFactTexts(pending, outcome) {
  const of = (item) => outcome.get(item) || "not-sent";
  const present = new Set(pending.map(of));
  const texts = [];
  if (pending.length > 1) {
    if (present.has("saved")) texts.push("Le rilevazioni indicate come «salvata» sono registrate.");
    if (present.has("rejected")) texts.push("Le rilevazioni rifiutate dal server non sono state salvate.");
    if (present.has("expired")) texts.push("Le rilevazioni con sessione scaduta non sono state salvate.");
    if (present.has("not-sent")) texts.push("Le rilevazioni «non inviata» non sono state trasmesse al server.");
    if (present.has("uncertain")) texts.push("Per le rilevazioni con esito incerto non è possibile sapere se siano state salvate: rileggi le rilevazioni prima di inviarle di nuovo.");
  }
  const systolic = pending.find((item) => item.key === "systolic"), diastolic = pending.find((item) => item.key === "diastolic");
  const pressure = systolic && diastolic ? pressureFact(of(systolic), of(diastolic)) : null;
  if (pressure) texts.push(pressure);
  return texts;
}

// C06.1 closure (user decision, BQ-06 / EXT-C061-01..03, CS-7, IR-3 not approved): values not sent when the session expires
// are never kept, neither in memory nor in storage, and never offered back after the new sign-in. The session-expiry
// handler only asks whether a Nurse editor on screen holds values not yet recorded, to choose the login notice that asks
// to verify them and enter them again; it returns only whether such a field is non-empty and keeps nothing. Review R11 F1:
// only the enabled fields that can become a reading count (a unit or a code alone is not a reading). The future safe
// reactivation is in the C10/C11 backlog.
const READING_FIELDS = ["systolic", "diastolic", "heart", "saturation", "extra_value", "notes"];
const someReading = (root, matches) => [...(root?.querySelectorAll?.(".nurse-vitals-form") || [])].some((form) => form.isConnected
  && READING_FIELDS.some((name) => { const field = form.elements[name]; return Boolean(field && !field.disabled && (field.value.trim() !== "" || field.validity?.badInput) && matches(field)); }));
export function hasUnsentNurseValues(root = globalThis.document) { return someReading(root, () => true); }
// C08.1 (C08-Q11): what leaving by choice would lose, for the question of the router: the same fields, except the values of the
// batch being sent (control -> submitted value), which the question about a sending in progress already covers. Like above,
// the answer is only whether there is something: nothing is copied, kept or offered back.
const sending = new WeakMap();
const protectTypedValues = (setLeaveGuard, node) => setLeaveGuard?.(() => someReading(node, (field) => sending.get(field) !== field.value));

function checkSamePatient(encounter, dossier) {
  // C06.1 PD-12: the clinical data shown must belong to the patient of the selected access.
  // Review CS-12: fail closed, a dossier without the patient's id is not shown either.
  if (!dossier?.patient?.public_id || dossier.patient.public_id !== encounter.patient.public_id) throw Object.assign(new Error("patient mismatch"), { patientMismatch: true });
}
const mismatchNotice = () => alertBox("I dati clinici ricevuti non corrispondono al paziente dell’attività selezionata e non vengono mostrati. Ricarica la pagina.", "danger");

export function mergeConfirmedObservation(observations, confirmed) {
  return [confirmed, ...observations.filter((row) => row.public_id !== confirmed.public_id)]
    .sort((a, b) => Date.parse(b.effective_at) - Date.parse(a.effective_at));
}

function clinicalObservationEditor(api, encounter, onSaved, onRefresh, { session = null, homonym = false, getObservations = () => [], holdLeave = () => () => {} } = {}) {
  const outer = h("section", { className: "nurse-card nurse-vitals" }, h("h3", { text: "Parametri vitali" }));
  const catalogMessage = h("p", { className: "nurse-field-note", role: "status", text: "Verifica codici clinici disponibili…" });
  const systolic = vitalInput("Sistolica", "systolic", "mmHg", { max: 350, disabled: true });
  const diastolic = vitalInput("Diastolica", "diastolic", "mmHg", { max: 300, disabled: true });
  const heart = vitalInput("Frequenza cardiaca", "heart", "bpm", { max: 350, disabled: true });
  const saturation = vitalInput("Saturazione", "saturation", "%", { min: 0, max: 100, disabled: true });
  const notes = h("textarea", { name: "notes", id: "nurse-notes", rows: "3", maxlength: "4000", placeholder: "Aggiungi una nota sull’attività…", disabled: true });
  const extraSelect = h("select", { name: "extra_code", id: "nurse-extra-code" }, h("option", { value: "", text: "Seleziona un altro parametro…" }));
  const extraValue = h("input", { type: "number", inputmode: "decimal", id: "nurse-extra-value", name: "extra_value", step: "any", disabled: true, placeholder: "Valore" });
  const form = h("form", { className: "nurse-vitals-form", novalidate: true },
    h("div", { className: "nurse-vitals-fields" },
      h("fieldset", { className: "nurse-pressure" }, h("legend", { text: "Pressione arteriosa" }), h("div", {}, systolic, diastolic)),
      heart, saturation, h("label", { className: "nurse-field nurse-notes" }, h("span", { text: "Note (facoltative)" }), notes)),
    catalogMessage,
    h("div", { className: "nurse-pressure-check" }),
    h("details", { className: "nurse-more-vitals" }, h("summary", { text: "Altri parametri disponibili" }), h("div", {}, h("label", { className: "nurse-field" }, h("span", { text: "Parametro" }), extraSelect), h("label", { className: "nurse-field" }, h("span", { text: "Valore" }), extraValue), h("label", { className: "nurse-field" }, h("span", { text: "Unità" }), h("input", { id: "nurse-extra-unit", name: "extra_unit", maxlength: "64", placeholder: "Es. kg" })))),
    h("div", { className: "nurse-vitals-actions" }, h("span", { className: "nurse-last-update" }), h("button", { type: "reset", className: "nurse-button nurse-button--outline", text: "Annulla" }), h("button", { className: "nurse-button", type: "submit", text: "Salva rilevazioni" })));
  outer.append(form);
  let mapped = null;
  let codes = [];
  let ready = false;
  let uncertain = false;
  let review;
  const savedInPartialRequest = new Set();
  const savedPressureValue = new Map();   // R03 CS-N2: value of a pressure half saved alone, for the existing pair check
  const save = form.querySelector('button[type="submit"]'); save.disabled = true;
  const reset = form.querySelector('button[type="reset"]');
  const showValidation = () => {
    const summary = validationSummary(form);
    for (const error of form.querySelectorAll(".nurse-input-wrap > .field__error")) error.parentElement.after(error);
    for (const field of [form.elements.systolic, form.elements.diastolic]) {
      if (!field.validity.customError) continue;
      const link = summary?.querySelector(`a[href="#${field.id}"]`);
      if (link) link.textContent = `${field.labels[0].textContent}: controlla il valore`;
    }
    return summary;
  };
  // C06-BQ-01/02 (real Chrome, 1076x466): the notice is prepended above the fold and the busy Save button drops focus to
  // <body>, so the outcome is focused (and scrolled into view) on every viewport, not only on the compact layout.
  const showNotice = (notice) => { notice.tabIndex = -1; notice.focus(); };
  const feedback = (message, tone, ...extras) => {
    const notice = notify(form, message, tone, ...extras);
    showNotice(notice);
    return notice;
  };
  // C06.1 PD-09: no authorized data links the two halves of a pressure, so nothing is paired here (neither by time nor by
  // value). When the current values of this access hold a different number of systolic and diastolic readings, the
  // complete pairs cannot be told with certainty: a prudential, factual warning asks to verify with the responsible Doctor
  // (review CS-5: the Nurse module has no history view; PD-04 keeps the visibility unchanged). Accepting an
  // isolated half, the relation between halves, a shared effective time and a completion procedure stay with the
  // professional (D-15 OPEN).
  const pressureBox = form.querySelector(".nurse-pressure-check");
  const pressureCounts = () => {
    if (!mapped?.systolic || !mapped?.diastolic) return null;
    const rows = (getObservations() || []).filter((row) => row.encounter_public_id === encounter.public_id && row.is_current !== false && row.status !== "ENTERED_IN_ERROR");
    return { systolic: rows.filter((row) => row.code === mapped.systolic.code).length, diastolic: rows.filter((row) => row.code === mapped.diastolic.code).length };
  };
  const splitText = (counts) => `In questo accesso risultano ${counts.systolic} ${counts.systolic === 1 ? "valore" : "valori"} di pressione sistolica e ${counts.diastolic} di diastolica: non è possibile stabilire con certezza quali coppie siano complete. Prima di registrare di nuovo la pressione verifica con il medico responsabile; un nuovo invio registra entrambi i valori come nuove rilevazioni.`;
  // Review A11Y-1 (re-review R06/R08): the warning shown at load is a static note of the page; right after it the box
  // becomes a live region (see the catalog load), so a warning that appears or changes after a save is announced.
  const refreshPressure = () => {
    const counts = pressureCounts();
    if (!counts || counts.systolic === counts.diastolic) { pressureBox.replaceChildren(); return; }
    pressureBox.replaceChildren(staticWarning(splitText(counts)));
  };
  outer.refreshPressure = refreshPressure;
  const pressureReviewNotes = (pending) => {
    if (!pending.some((item) => item.key === "systolic" || item.key === "diastolic")) return [];
    const counts = pressureCounts();
    if (!counts) return [];
    if (counts.systolic !== counts.diastolic) return [splitText(counts)];
    return counts.systolic ? ["In questo accesso sono già registrati valori di pressione arteriosa: verifica con il medico responsabile che non si tratti dello stesso valore inviato di nuovo."] : [];
  };
  collectAllPages((page, size) => api.listClinicalCodes(page, size)).then((result) => {
    if (!outer.isConnected) return;
    codes = result.items.filter((r) => ["VITAL", "OBSERVATION"].includes(r.category));
    mapped = mapVitalCodes(codes);
    for (const name of ["systolic", "diastolic", "heart", "saturation"]) form.elements[name].disabled = !mapped[name];
    if (mapped.notes) notes.disabled = false;
    // Review CS-14: the mapped pressure codes are recorded only through the pressure fields (both values, existing pair
    // check); they are not offered as an «altro parametro», where a half could be sent alone without those checks.
    const pressureCodes = new Set([mapped.systolic?.public_id, mapped.diastolic?.public_id].filter(Boolean));
    for (const code of codes) if (!pressureCodes.has(code.public_id)) extraSelect.append(h("option", { value: code.public_id, text: code.display }));
    extraSelect.addEventListener("change", () => { extraValue.disabled = !extraSelect.value; if (!extraSelect.value) extraValue.value = ""; });
    ready = codes.length > 0;
    save.disabled = !ready;
    catalogMessage.textContent = !ready ? "Nessun parametro configurato nel catalogo clinico: impossibile registrare." :
      ["systolic", "diastolic", "heart", "saturation"].some((key) => !mapped[key]) ? "Alcuni parametri non sono configurati: usa ‘Altri parametri disponibili’ per selezionare il codice corretto, senza attribuzioni automatiche." :
      !mapped.notes ? "Le note sono disattivate: manca un codice per note infermieristiche nel catalogo." : "I valori vengono registrati sul singolo accesso clinico autorizzato.";
    refreshPressure();
    pressureBox.setAttribute("role", "status"); pressureBox.setAttribute("aria-live", "polite");
  }).catch(() => { if (outer.isConnected) catalogMessage.textContent = "Catalogo clinico non disponibile. La registrazione è disattivata."; });
  form.addEventListener("reset", () => {
    savedInPartialRequest.clear(); savedPressureValue.clear();
    form.elements.systolic.setCustomValidity("");
    form.elements.diastolic.setCustomValidity("");
    // Run after the native reset has cleared the extra parameter selection.
    setTimeout(() => {
      if (!form.isConnected) return;
      extraValue.disabled = !extraSelect.value;
      showValidation();
    }, 0);
  });
  // C06 ADR-049 Rev2 (user decision PD-01): one server operation token per recorded parameter. Readings are sent one at a
  // time (token → write → acknowledged) and each gets its own outcome: saved, refused, uncertain or not sent. A saved
  // reading is cleared from the form, so a resubmission can never send it again; nothing is ever resent automatically.
  const ops = createServerOperation({ api, operation: "clinical.observation.create", targetType: "Encounter", targetId: encounter.public_id });
  const OUTCOME_TEXT = { saved: "salvata", rejected: "non salvata, rifiutata dal server", expired: "non salvata, sessione scaduta", uncertain: "esito incerto, potrebbe essere stata salvata", "not-sent": "non inviata" };
  const OPERATION_REFUSALS = new Set(["OPERATION_EXPIRED", "OPERATION_CANCELLED", "OPERATION_UNKNOWN", "IDEMPOTENCY_CONFLICT"]);
  const refusalText = (error) => Number(error?.status) === 401 ? "Sessione scaduta: accedi di nuovo e controlla le rilevazioni prima di inviarle ancora."
    // Review CS-3: a refused attempt (token no longer valid) is not a problem of the value entered.
    : OPERATION_REFUSALS.has(error?.code) ? "Il tentativo di registrazione non è più valido. Rileggi le rilevazioni e riprova: i valori non salvati restano nel modulo."
    : Number(error?.status) === 404 ? "L’accesso non è più disponibile per la tua assegnazione. I valori non salvati restano nel modulo: verifica l’assegnazione con il medico responsabile."
    : Number(error?.status) === 403 ? "Registrazione non consentita con le autorizzazioni attuali. I valori non salvati restano nel modulo."
    // R01-BL-22: a given up wait is not a problem of the value.
    : error?.code === "LOCK_WAIT_TIMEOUT" ? "Un’altra operazione stava usando gli stessi dati: il valore non è stato registrato. Attendi qualche secondo e riprova: i valori non salvati restano nel modulo."
    : "Il server ha rifiutato il valore. Controlla i campi prima di riprovare.";
  // R03 CS-N3/N4: a notice issued after some readings were saved never says that nothing was sent, and a pressure recorded
  // in one half only is stated as such (fact only, no clinical judgement).
  const scopeDetail = (detail) => detail.replace(/:\s*nessun (nuovo )?dato è stato inviato\./i, ".").replace(/\s*Nessun (nuovo )?dato è stato inviato\.\s*/i, " ").trim();
  const batchFacts = (pending, outcome) => batchFactTexts(pending, outcome).map((text) => h("p", { text }));
  const outcomeList = (pending, outcome) => h("ul", { className: "nurse-outcomes" },
    ...pending.map((item) => h("li", {}, h("strong", { text: item.label }), `: ${OUTCOME_TEXT[outcome.get(item) || "not-sent"]}`)));
  let unblockChoice = null;   // set only by the explicit action of a blocked notice, consumed by the next submit
  const persist = async (pending, firstOptions = {}) => {
    setBusy(save, true, "Salvataggio…");
    reset.disabled = true;
    // R01-BL-19: leaving while the readings are being sent asks first, and says what happens to the others (RV5-8)
    const done = holdLeave(pending.length > 1 ? "I valori non ancora inviati andranno persi." : "");
    for (const item of pending) sending.set(item.control, item.submittedValue);
    const outcome = new Map();
    const savedHere = new Set();      // operation ids of readings this batch saved (safe to acknowledge if an ack was lost)
    let stop = null;
    try {
      for (const [index, item] of pending.entries()) {
        let ready = await ops.prepare(index === 0 ? firstOptions : {});
        if (ready.kind === "completed-before" && ready.rows.length && ready.rows.every((row) => savedHere.has(row.operation_id))) ready = await ops.prepare({ newValue: ready.rows });
        // Whoever leaves a group was told that the readings not yet sent are lost (RV5-8, RV8-2, RV9-1): none is sent from behind.
        if (pending.length > 1 && !form.isConnected) { ops.release(ready.key); return; }
        if (ready.kind !== "ready") { stop = { kind: "blocked", ready }; break; }
        try {
          let payload;
          try { ({ payload } = await api.createObservation(encounter.public_id, item.payload, ready.key)); }
          catch (error) {
            const result = writeOutcome(error);                 // review CS-1: as the shared ADR-049 classifier
            const rejected = result !== "uncertain";
            ops.settle(rejected ? "rejected" : "uncertain");
            outcome.set(item, result);
            stop = { kind: rejected ? "rejected" : "uncertain", error };
            break;
          }
          outcome.set(item, "saved"); savedHere.add(ready.operation_id);
          // Clear each confirmed value without discarding edits made while the request was pending.
          const sameExtra = item.control !== extraValue || (extraSelect.value === item.payload.clinical_code_public_id
            && (form.elements.extra_unit.value || null) === item.payload.unit_code);
          if (sameExtra && item.control.value === item.submittedValue) item.control.value = "";
          if (item.key === "systolic" || item.key === "diastolic") { savedInPartialRequest.add(item.key); savedPressureValue.set(item.key, item.submittedValue); }
          await ops.settle("done");
          // R04-F1: refreshing the visible list is UI only; its failure never aborts the batch (the reading is saved).
          try { onSaved(payload.data); } catch { /* the list is re-read on the next load */ }
        } finally { ops.release(ready.key); }
      }
      if (!stop) {
        savedInPartialRequest.clear(); savedPressureValue.clear();
        const success = pending.length;
        feedback(`${success} rilevazion${success === 1 ? "e salvata" : "i salvate"} correttamente.`, "success");
        return;
      }
      const list = outcomeList(pending, outcome);
      const facts = batchFacts(pending, outcome);
      const anySaved = [...outcome.values()].includes("saved");
      if (stop.kind === "blocked") {
        const notice = serverOperationNotice(stop.ready);
        let unblock = null;
        if (notice.action) {
          // The explicit choice goes through the normal submit: the form is read again (values edited after the notice),
          // validated and reviewed (every viewport); only the first token of that submission carries the choice.
          unblock = h("button", { className: "nurse-button nurse-button--outline", type: "button", text: notice.action });
          const { ready } = stop;
          unblock.onclick = () => {
            if (save.disabled) return;
            unblockChoice = ready.kind === "completed-before" ? { newValue: ready.rows } : { acknowledged: ready.rows };
            save.focus();                      // R05-A3: the notice (and this button) is removed by the submit
            form.requestSubmit(save);
          };
        }
        const detail = anySaved ? scopeDetail(notice.detail) : notice.detail;
        const box = notify(form, `${notice.message} ${detail}`, "warning", ...facts, list, unblock);
        if (unblock) describedAction(box, unblock); else showNotice(box);
      } else if (stop.kind === "rejected") {
        feedback(refusalText(stop.error), "danger", ...facts, list);
      } else {
        uncertain = true;
        const retryNotice = h("div", { role: "status" });
        const refresh = h("button", { className: "nurse-button nurse-button--outline", type: "button", text: "Rileggi le rilevazioni" });
        const unconfirmed = pending.find((item) => outcome.get(item) === "uncertain");
        const reread = async () => {
          if (refresh.disabled) return;
          setBusy(refresh, true, "Rilettura…");
          retryNotice.textContent = "";
          try { await onRefresh(); }
          catch (error) {
            // R03 CS-N5: the masked 404 (assignment or responsible Doctor's relationship ended) is not a connection problem.
            retryNotice.textContent = Number(error?.status) === 404 ? "L’attività non è più disponibile per la tua assegnazione: torna alle attività di oggi."
              : "Rilettura non riuscita. I campi sono ancora disponibili. Riprova quando la connessione è disponibile.";
          }
          finally { setBusy(refresh, false); }
        };
        // C08.1 (C08-Q11): the re-read is the way to know of the unconfirmed value; any other one it would clear is asked about.
        refresh.onclick = () => someReading(outer, (field) => field !== unconfirmed?.control || field.value !== unconfirmed.submittedValue)
          ? confirmationDialog({ title: "Azzerare i valori non salvati?", message: "La rilettura azzera il modulo: i valori non ancora inviati andranno persi.", confirmLabel: "Rileggi e azzera", onConfirm: () => { reread(); } })
          : reread();
        const warning = notify(form, "Esito non confermato per una rilevazione: potrebbe essere stata salvata. Rileggi le rilevazioni prima di inviare nuovi valori. La rilettura azzera i campi del modulo.", "danger", ...facts, list);
        warning.append(refresh, retryNotice);
        describedAction(warning, refresh);
      }
    } finally {
      for (const item of pending) sending.delete(item.control);
      done();
      reset.disabled = false;
      setBusy(save, false);
      if (uncertain) save.disabled = true;
    }
  };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const choice = unblockChoice; unblockChoice = null;
    if (uncertain || save.disabled || review?.isConnected) return;
    form.querySelector(".nurse-message")?.remove();
    const { systolic: systolicField, diastolic: diastolicField } = form.elements;
    systolicField.setCustomValidity("");
    diastolicField.setCustomValidity("");
    if (!ready || showValidation()) return;
    const systolicValue = systolicField.value;
    const diastolicValue = diastolicField.value;
    const canResumePartialPressure = systolicValue && !diastolicValue && savedInPartialRequest.has("diastolic") || diastolicValue && !systolicValue && savedInPartialRequest.has("systolic");
    if (Boolean(systolicValue) !== Boolean(diastolicValue) && !canResumePartialPressure) {
      const missingField = systolicValue ? diastolicField : systolicField;
      if (!missingField.willValidate) {
        feedback("Per registrare la pressione servono entrambi i valori. Un parametro non è disponibile nel catalogo.", "danger");
        return;
      }
      missingField.setCustomValidity("Per registrare la pressione inserisci entrambi i valori, sistolica e diastolica.");
      showValidation();
      return;
    }
    // R03 CS-N2: the same existing rule, also when one half was already saved alone in this form.
    const checkedSystolic = systolicValue || (diastolicValue && savedPressureValue.get("systolic"));
    const checkedDiastolic = diastolicValue || (systolicValue && savedPressureValue.get("diastolic"));
    if (checkedSystolic && checkedDiastolic && Number(checkedSystolic) <= Number(checkedDiastolic)) {
      (systolicValue ? systolicField : diastolicField).setCustomValidity("Il valore sistolico deve essere maggiore di quello diastolico.");
      showValidation();
      return;
    }
    const pending = [];
    for (const [key, label, unit] of [["systolic", "Sistolica", "mmHg"], ["diastolic", "Diastolica", "mmHg"],
      ["heart", "Frequenza cardiaca", "bpm"], ["saturation", "Saturazione", "%"]]) {
      const ctrl = form.elements[key]; if (ctrl.disabled || ctrl.value === "") continue;
      pending.push({ key, label, control: ctrl, payload: { clinical_code_public_id: mapped[key].public_id, value_type: "QUANTITY", value_numeric: Number(ctrl.value), unit_code: vitalUnit(mapped[key], unit), status: "FINAL" } });
    }
    if (extraSelect.value && extraValue.value !== "") pending.push({ label: extraSelect.selectedOptions[0].textContent, control: extraValue,
      payload: { clinical_code_public_id: extraSelect.value, value_type: "QUANTITY", value_numeric: Number(extraValue.value), unit_code: form.elements.extra_unit.value || null, status: "FINAL" } });
    if (!notes.disabled && notes.value.trim()) pending.push({ label: "Note", control: notes,
      payload: { clinical_code_public_id: mapped.notes.public_id, value_type: "TEXT", value_text: notes.value.trim(), status: "FINAL" } });
    if (!pending.length) { feedback("Inserisci almeno un parametro o una nota abilitata dal catalogo.", "warning"); return; }
    for (const item of pending) item.submittedValue = item.control.value;
    // R04-F1: an unexpected failure is reported; nothing is resent automatically.
    const run = () => persist(pending, choice || {}).catch(() => feedback("Errore imprevisto dell’interfaccia. Ricarica la pagina e controlla le rilevazioni prima di inviare di nuovo.", "danger"));
    review = observationReview(encounter, pending, save, run, { homonym, notes: pressureReviewNotes(pending) });
  });
  return outer;
}

// Decision 4 (C01.2 final): read-only allergies of the assigned patient (dossier already scoped to the active assignment).
function nurseAllergyPanel(dossier) {
  const { state, confirmed, verification, review } = allergyOverview(dossier.allergies);
  const badge = (text, tone) => h("span", { className: `badge badge--${tone}`, text });
  const items = [
    // C05.2 ADR-048 §4: «documentata» is not «confermata»: the badge states whether a doctor verified it (read-only).
    ...confirmed.map((row) => h("li", {}, h("strong", { text: row.display || "Allergia" }), badge(allergyTier(row) === "DOCUMENTED_VERIFIED" ? "Allergia documentata e verificata" : "Allergia documentata, non verificata", "danger"))),
    ...verification.map((row) => h("li", {}, h("strong", { text: pendingAllergyItemText(row) }), badge("Da verificare", "warning"))),
    // C05.2-final M3c/M3b: an inconsistent correction chain, listed with every member (read-only, no conclusion).
    ...review.map((entry) => h("li", {}, h("strong", { text: allergyChainReviewItemText(entry) }), badge("Da rivalutare", "warning"))),
  ];
  const summary = state === "NONE_KNOWN" ? "Nessuna allergia nota." : state === "UNAVAILABLE" ? "Informazione sulle allergie non disponibile." : null;
  return h("section", { className: "nurse-card nurse-allergies", "aria-label": "Allergie del paziente" },
    h("h3", { text: "Allergie" }),
    items.length ? h("ul", {}, ...items) : null,
    summary ? h("p", { className: "muted", text: summary }) : null,
    verification.length ? h("p", { className: "muted", text: "Le voci da verificare richiedono valutazione del medico: segnalarle al medico." }) : null,
    review.length ? h("p", { className: "muted", text: "Le voci da rivalutare hanno una catena di correzioni non coerente: segnalarle al medico." }) : null);
}

/** homonym: true (flagged), false (checked, none in the Nurse's list) or null (the check could not run). */
export function nurseActivityDetail({ api, session = null, encounter, dossier, etag, homonym = false, holdLeave = () => () => {}, onStarted, onRefresh }) {
  const section = h("section", { className: "nurse-detail", tabindex: "-1" },
    h("div", { className: "nurse-detail__top" },
      h("a", { href: "/app/nurse/today", "data-route": true, className: "nurse-back" }, icon("arrow-left"), h("span", { text: "Torna a oggi" })), nurseStatus(encounter)),
    h("h2", { text: scopeLabel(encounter.task_scope) }),
    h("div", { className: "nurse-patient-banner" },
      nursePerson(encounter, true, homonym),
      h("div", { className: "nurse-patient-banner__visit" }, icon("heart-pulse"), h("div", {}, h("strong", { text: encounter.appointment.service_name }), h("span", { text: `${dateLabel(encounter.appointment.starts_at)} · ${timeLabel(encounter.appointment.starts_at)}` }), h("span", { text: areaLabel(encounter) }))),
      h("div", { className: "nurse-patient-banner__status" }, nurseStatus(encounter))),
    clinicalPatientContext(encounter.patient),
    homonym ? staticWarning(HOMONYM_TEXT, "nurse-homonym-note") : homonym === null ? staticWarning(HOMONYM_UNKNOWN_TEXT, "nurse-homonym-note") : null,
    h("div", { className: "nurse-detail__content" },
      h("div", { className: "nurse-clinical-column" }),
      h("aside", { className: "nurse-instructions" }, icon("file-text"), h("div", {},
        h("h3", { text: "Indicazioni per l’attività" }),
        h("ul", {}, ...[
          "Rilevare soltanto i parametri previsti dall’accesso assegnato.",
          "Verificare eventuali sintomi riferiti dal paziente.",
          "Segnalare al medico valori anomali o sintomi urgenti secondo le procedure cliniche."
        ].map((text) => h("li", { text })))))));
  const clinical = section.querySelector(".nurse-clinical-column");
  clinical.append(nurseAllergyPanel(dossier));
  let observations = dossier.observations || [];
  const list = h("ul");
  const recent = h("section", { className: "nurse-card nurse-recent" },
    h("h3", { text: "Ultime rilevazioni visibili" }), list);
  const renderRecent = () => {
    // C06 C051-N-01 (Q-F05, ADR-037 §8): the same «current» projection as the Doctor. A parameter whose latest definitive
    // value was invalidated (record or access) shows no older value as current; a newer preliminary stays, marked.
    const visible = summaryObservations(observations, 5);
    const missing = missingCurrentValues(observations);
    const latest = clinical.querySelector(".nurse-last-update");
    if (latest) latest.textContent = visible.length
      ? `Ultimo aggiornamento: ${dateLabel(visible[0].effective_at, { dateStyle: "short", timeStyle: "short" })}`
      : missing.length ? "Nessun valore attuale da mostrare: vedi gli avvisi nelle ultime rilevazioni."  // R03 CS-N8
      : "Nessuna rilevazione registrata in questo accesso.";  // Lotto 2 / SEC-04: observations are those of the assigned access
    recent.querySelectorAll(".alert").forEach((node) => node.remove());
    for (const row of missing) recent.append(alertBox(missingValueNotice(row), "warning"));  // C05.2 Q-F05: cause-specific text
    recent.hidden = !visible.length && !missing.length;
    list.replaceChildren(...visible.map((row) => h("li", {},
      h("strong", { text: row.display || row.code || "Parametro" }),
      h("span", { text: `${formatClinicalDecimal(row.value_numeric) ?? row.value_text ?? "—"} ${unitLabel(row.unit_code)}` }),
      row.status === "PRELIMINARY" ? h("span", { className: "badge badge--warning", text: "Preliminare" }) : null)));
  };
  if (encounter.status === "IN_PROGRESS") {
    const editor = clinicalObservationEditor(api, encounter, (confirmed) => {
      observations = mergeConfirmedObservation(observations, confirmed);
      renderRecent();
      editor.refreshPressure?.();
    }, onRefresh, { session, homonym, getObservations: () => observations, holdLeave });
    clinical.append(editor);
  } else if (encounter.status === "PLANNED") {
    const starter = h("section", { className: "nurse-card" }, h("h3", { text: "Accesso non ancora avviato" }), h("p", { className: "nurse-muted", text: "Avvia l’accesso assegnato prima di registrare i parametri. L’operazione è verificata dal server." }));
    const action = h("button", { className: "nurse-button", type: "button", text: "Avvia accesso" });
    action.addEventListener("click", async () => {
      let unknown = false;
      setBusy(action, true, "Avvio…");
      const done = holdLeave();
      try { await api.startEncounter(encounter.public_id, etag); done(); await onStarted?.(); }
      catch (error) {
        done();
        // No answer, or an error after the commit: the access may have been started.
        unknown = writeOutcome(error) === "uncertain";
        if (unknown) notify(starter, "Esito dell’avvio non confermato: l’accesso potrebbe essere stato avviato. Ricarica la pagina e verifica lo stato prima di ripetere.", "warning");
        else if (error?.code !== "LOCK_WAIT_TIMEOUT" && [409, 412].includes(Number(error?.status))) notify(starter, "Lo stato dell’accesso è cambiato: potrebbe essere già stato avviato. Questa richiesta non ha modificato nulla. Ricarica la pagina e verifica.", "warning");
        else notify(starter, error?.code === "LOCK_WAIT_TIMEOUT" ? "Accesso non avviato: un’altra operazione stava usando gli stessi dati. Attendi qualche secondo e riprova."
          : "Accesso non avviato. Verifica l’autorizzazione, ricarica e riprova.", "danger");
        if (!section.isConnected) await onStarted?.();   // another activity is on screen: only the lists are read again
      }
      finally { if (action.isConnected) { setBusy(action, false); action.disabled = unknown; } }   // RV5-7: an unknown start is not repeated from here
    });
    starter.append(action); clinical.append(starter);
  } else clinical.append(h("section", { className: "nurse-card" }, h("h3", { text: "Accesso concluso" }), h("p", { className: "nurse-muted", text: "La registrazione di nuove rilevazioni non è disponibile su un accesso completato." })));
  clinical.append(recent);
  if (encounter.task_scope === "CLINICAL_RECORD") clinical.append(nurseReportDocuments({ api, encounter }));
  renderRecent();
  return section;
}

// MB-09 (C01.2): read-only attachments of the encounter's reports, through the existing encounter-scoped report API
// (the server allows it only to a CLINICAL_RECORD assignment on an active encounter). The attachments of an
// invalidated report are introduced by the approved warning and an explicit action label before any download.
let documentGroupSequence = 0;
function nurseReportDocuments({ api, encounter }) {
  const panel = h("section", { className: "nurse-card nurse-documents", "aria-label": "Documenti dei referti" },
    h("h3", { text: "Documenti dei referti" }), h("p", { className: "muted", text: "Caricamento dei documenti…" }));
  let load;
  const open = async (button, group, doc) => {
    setBusy(button, true);
    try {
      if (!group.invalidated) {
        // Review F1: re-check the report status (list projection: no body, no audit) before opening a valid-looking
        // attachment; an invalidation that happened after loading re-renders the panel with the warning instead.
        const listing = await collectAllPages((page, size) => api.listReports(page, size, encounter.public_id));
        const latest = (listing.items || []).find((row) => row.public_id === group.report.public_id)?.status;
        if (!mayOpenWithoutRefresh(group, latest)) {
          await load();
          // Re-review D3: also covers a report no longer visible (e.g. the assignment ended) without claiming a status change.
          notify(panel, "Documento non più disponibile o stato del referto cambiato: verifica le avvertenze prima di aprire un documento.", "warning");
          return;
        }
      }
      // Lotto 2 / MB-15: the server decides atomically; only an invalidated group asks for the historical consultation.
      const blob = await api.downloadDocument(doc.public_id, { acknowledgeInvalidated: group.invalidated });
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener");  // "noopener" always yields null: a blocked tab cannot be detected (ADR-037)
      setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (error) {
      if (isSourceInvalidated(error)) {
        await load();
        notify(panel, "Documento non più disponibile o stato del referto cambiato: verifica le avvertenze prima di aprire un documento.", "warning");
      } else notify(panel, "Documento non disponibile.", "danger");
    } finally {
      if (button.isConnected) setBusy(button, false);
    }
  };
  const render = (groups) => {
    const content = groups.map((group) => {
      const view = reportDocumentGroupView(group, `nurse-documents-${++documentGroupSequence}`);
      const warning = view.warning ? alertBox(view.warning, "danger") : null;
      if (warning) {
        warning.id = view.warningId;
        warning.setAttribute("role", "note");  // review F6: static warning, linked to each action, not a live alert
      }
      const rows = view.rows.map((row) => {
        const button = h("button", { className: "nurse-button nurse-button--small", type: "button", text: row.action, "aria-describedby": row.describedBy });
        button.addEventListener("click", () => open(button, group, row.doc));
        return h("li", { className: "nurse-document-row" }, h("span", { id: row.labelId, text: row.label }), button);
      });
      return h("article", { className: `nurse-document-group${group.invalidated ? " nurse-document-group--invalidated" : ""}` },
        h("div", { className: "nurse-document-group__title" }, h("strong", { text: reportLabel(group.report.report_type) }),
          group.invalidated ? statusBadge("ENTERED_IN_ERROR") : h("span", { className: "badge", text: reportStatusText(group.report.status) })),
        warning, h("ul", {}, ...rows));
    });
    panel.replaceChildren(h("h3", { text: "Documenti dei referti" }),
      ...(content.length ? content : [h("p", { className: "muted", text: "Nessun documento allegato ai referti di questo accesso." })]));
  };
  load = async () => {
    try {
      // Lotto 2 / MB-14: every authorized page, never a silent first-page truncation.
      const listing = await collectAllPages((page, size) => api.listReports(page, size, encounter.public_id));
      const candidates = (listing.items || []).filter((row) => row.status !== "DRAFT");
      const details = await Promise.all(candidates.map(async (row) => (await api.getReport(row.public_id)).payload.data));
      render(reportDocumentGroups(details));
    } catch {
      panel.replaceChildren(h("h3", { text: "Documenti dei referti" }), alertBox("Documenti dei referti non disponibili.", "warning"));
    }
  };
  load();
  return panel;
}

export function nurseEncounterPage({ api, session = null, id, setLeaveGuard, holdLeave }) {
  const node = root("nurse-encounter-page"); protectTypedValues(setLeaveGuard, node);
  const body = h("div", {}, loadingState("Caricamento attività infermieristica…")); node.append(body);
  const load = async (retainOnError = false, focusDetail = false) => {
    try {
      const result = await api.getEncounter(id);
      const encounter = result.payload.data;
      // C06.1 PD-12: homonyms within the Nurse's own authorized list (summary list, no dossier read), read in parallel with
      // the dossier; null (stated in the page) if it fails (review CS-11/FE-8), with the same filter as «Oggi».
      const [dossier, homonym] = await Promise.all([api.getDossier(encounter.patient.public_id),
        collectAllPages((page, size) => api.listEncounters(page, size)).then((list) => homonymPatients(homonymRows(list.items)).has(encounter.patient.public_id), () => null)]);
      checkSamePatient(encounter, dossier);
      const detail = nurseActivityDetail({ api, session, encounter, dossier, etag: result.headers?.get("ETag"), homonym, holdLeave,
        onStarted: () => load(false, true), onRefresh: () => load(true) });
      // C06-A11Y-01: the route's page h1 (the router announces the route on it). Screen-reader only: the detail is shared
      // with the inline panel of «Oggi»/«Attività», whose page already has its h1, so its visible h2 title stays as it is.
      node.querySelector(":scope > h1")?.remove();
      node.prepend(h("h1", { className: "sr-only", text: `Attività infermieristica: ${scopeLabel(encounter.task_scope)}` }));
      body.replaceChildren(detail);
      if (retainOnError || focusDetail) detail.focus();   // review FE-12: after a start, focus is not left on <body>
    } catch (error) {
      if (retainOnError) throw error;
      // C06-AUTH-01: the masked 404 (assignment ended, care relationship of the responsible Doctor no longer valid, or no
      // such access) gets one neutral text that discloses nothing and leads back to the assigned activities.
      body.replaceChildren(Number(error?.status) === 404 ? h("section", { className: "service-error service-error--missing", role: "alert" },
        h("span", { className: "service-error__icon", "aria-hidden": "true" }, icon("file-text")),
        h("h2", { text: "Attività non disponibile" }),
        h("p", { text: "Questa attività non risulta disponibile per la tua assegnazione: potrebbe essere terminata o non esistere." }),
        h("a", { href: "/app/nurse/today", "data-route": true, className: "button button--secondary", text: "Torna alle attività di oggi" }))
        : error?.patientMismatch ? mismatchNotice() : serviceError(error, load));
      // C06 R07-R5: after an earlier success the router has already announced the route and stopped watching for a late
      // heading, so the stale page h1 goes and the error heading becomes the page h1 here (as followLateHeading does).
      const stale = node.querySelector(":scope > h1");
      if (stale) {
        stale.remove();
        const errorHeading = body.querySelector(".service-error h2");
        if (errorHeading) errorHeading.replaceWith(h("h1", { className: errorHeading.className, text: errorHeading.textContent }));
      }
    }
  };
  load(); return node;
}
