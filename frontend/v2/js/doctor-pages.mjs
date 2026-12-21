import { formatClinicalDecimal } from "./clinical-values.mjs";
import { icon } from "./icons.mjs";
import { alertBox, backLink, confirmationDialog, emptyState, formatDate, h, loadingState, mountDialog, pagination, serviceError, setBusy, statusBadge, validationSummary } from "./components.mjs";
import { collectAllPages, normalizePage } from "./pagination-state.mjs";
import { createDraftSession, draftStatusText, reportEditState } from "./report-edit-state.mjs";
import { nurseAssignmentPanel } from "./doctor-nurse-assignments.mjs";
import { clinicalPatientContext } from "./clinical-patient-context.mjs";
import { allergyAlerts, allergyOverview, allergyTier, isCurrentAssertion, allergyStatementText, assertionStatusCode, isSourceInvalidated, historicalValueProvenance, lastValidHistoricalValue, missingCurrentValues, missingValueNotice, summaryObservations, observationStatusCode, preferredReport, reportLabel, reportViewKind } from "./clinical-projections.mjs";
import { REPORT_BODY_LIMIT_TEXT, ENCOUNTER_INVALIDATION_REASONS, OBSERVATION_CORRECTION_REASONS, amendmentOutcome, REPORT_AMENDMENT_REASONS, accessesQuery, allergyCodeRequired, announceStatus, assertionFailure, createServerOperation, dialogOutcome, performWrite, serverOperationNotice, refreshFailed, replayNotice, doctorNextAccess, encounterCommandFailure, outcomeText, reasonLabel, recordMutationFailure, reportBodySections, reportMutationFailure, reportListIdentity, todayWorklistQuery, worklistWhen } from "./doctor-logic.mjs";
// C05.1: the Start/Complete classifier moved to doctor-logic (pure, with the EXT-C05-01 taxonomy); re-exported for callers.
export { encounterCommandFailure };
import { isConflict } from "./manager-logic.mjs";
import { documentFacts } from "./patient-logic.mjs";
import { reasonDialog } from "./workflow-pages.mjs";
import { ACTION_LABELS, ACTION_PATHS, ASSERTION_CORRECTION_REASONS, ASSERTION_INVALIDATION_REASONS, ASSERTION_VERIFICATION_METHODS, assertionActions, assertionEtag, assertionProvenance, allergyChainReviewNotice, assessmentFailure, assessmentReconcile, historyEntryText, RECONCILE_RELOAD_KINDS, pendingAllergyNotice, resolveDateMax } from "./doctor-assertion-logic.mjs";
// C05.1 BR-02 option C: the Q-F05 notice stays as is; the last valid value follows it as a separate, labelled HISTORY
// block (never current, never used by indicators), or an explicit statement that no valid predecessor exists.
const lastValidBlock = (rows, missing) => {
  const name = missing.display || missing.code || "il parametro";
  const previous = lastValidHistoricalValue(rows, missing);
  if (!previous) return h("p", { className: "doctor-last-valid doctor-last-valid--none", text: `Ultimo valore valido — Storico: nessun valore valido precedente nei dati disponibili per ${name}.` });
  return h("section", { className: "doctor-last-valid", "aria-label": `Ultimo valore valido — Storico, ${name}` },
    h("p", { className: "doctor-last-valid__title", text: "Ultimo valore valido — Storico" }),
    h("p", { className: "doctor-last-valid__value" },
      h("strong", { text: `${valueOf(previous)}${previous.unit_code ? ` ${previous.unit_code}` : ""}` }),
      h("span", { text: ` · ${name} · ` }),
      h("time", { datetime: previous.effective_at, text: doctorDate(previous.effective_at, { dateStyle: "medium", timeStyle: "short" }) })),
    provenanceLine(previous),
    h("p", { className: "doctor-last-valid__note", text: "Valore storico: non è il valore corrente e non è usato per indicatori o calcoli." }));
};
// C05.2 Q-F05: date, author (only when the server sent it to this reader) and provenance of the historical value.
function provenanceLine(previous) {
  const { author, recordedAt, origin } = historicalValueProvenance(previous);
  const who = author ? `Registrato da ${author}${recordedAt ? ` il ${doctorDate(recordedAt, { dateStyle: "medium", timeStyle: "short" })}` : ""} · ` : "";
  return h("p", { className: "doctor-last-valid__provenance", text: `${who}${origin}` });
}
const missingValueNotices = (rows) => missingCurrentValues(rows).map((row) =>
  h("div", { className: "doctor-missing-value" },
    alertBox(`${missingValueNotice(row)} Registrare un nuovo valore definitivo.`, "warning"),
    lastValidBlock(rows, row)));
const hasConfirmedAllergy = (dossier) => allergyAlerts(dossier?.allergies).confirmed.length > 0;
/** C05 D-06/CS-03/CS-04: one alert per failure, explained by status; an optional explicit reload never runs by itself. */
function failureAlert(outcome, { onReload = null } = {}) {
  // C05.2-final EXT-C052-01: the reconcile outcomes (other, different, undetermined, unreconcilable) are warnings with a reload.
  const warning = ["session", "refresh-failed", ...RECONCILE_RELOAD_KINDS.filter((kind) => kind !== "conflict")];
  const box = alertBox(outcome.message, outcome.kind === "confirmed" ? "info" : warning.includes(outcome.kind) ? "warning" : "danger");
  if (outcome.detail) box.lastElementChild.append(h("p", { text: outcome.detail }));
  if (onReload && RECONCILE_RELOAD_KINDS.includes(outcome.kind)) box.lastElementChild.append(h("button", { className: "button button--secondary", type: "button", text: "Ricarica la versione corrente", onClick: onReload }));
  box.tabIndex = -1;
  return box;
}
const replaceAlert = (container, box) => { container.querySelector(":scope > .alert")?.remove(); container.prepend(box); focusSafely(box); };
/** RV-FE F7: a confirmed write rebuilds the page; focus returns to the page heading and the outcome is announced.
 * C05 browser QA CH-F1: writes confirmed inside a modal run before it closes, and the page is inert while it is open:
 * focus moves only after the dialog has closed (its trigger was removed by the rebuild). */
function whenNoModal(action) {
  const modal = document.querySelector("dialog[open]");
  if (modal) modal.addEventListener("close", action, { once: true }); else action();
}
/** Focus now when the element is inside the open modal (or none is open), otherwise once the modal has closed. */
function focusSafely(element) {
  const modal = document.querySelector("dialog[open]");
  if (!modal || modal.contains(element)) element.focus();
  else modal.addEventListener("close", () => { if (element.isConnected) element.focus(); }, { once: true });
}
/** R01 delta D3/D4, R01-BL-17: an outcome belongs to the page that asked for it. Once the Doctor has opened another page,
 * which may be another patient's, it is neither shown nor announced there. `page` is the page element taken BEFORE the
 * request (never the route name), and it is checked again when the delayed announcement is written. */
const pageLeft = (page) => Boolean(page) && !page.isConnected;
const currentPageRegion = () => document.querySelector("#main-content");
const announceFrom = (page, message) => announceStatus(document.querySelector("#route-status"), message,
  { schedule: (write, delay) => setTimeout(() => { if (!pageLeft(page)) write(); }, delay) });
function settleAfterWrite(message, target = null, page = null) {
  whenNoModal(() => {
    if (pageLeft(page)) return;
    // C05 review RV-4: when the reload rendered an error state without a heading, focus the main region instead of <body>.
    const heading = target?.isConnected ? target : document.querySelector("#main-content h1") || document.querySelector("#main-content");
    if (heading) { if (!heading.hasAttribute("tabindex")) heading.tabIndex = -1; heading.focus(); }
    // C05 review RV-5 / C05.1: clear first and write in a later task, so a repeated identical message is re-announced.
    announceFrom(page, message);
  });
}
/** C05.2 EXT-C051-02: a write confirmed by the server whose page refresh failed. The page may now show a service error;
 * the outcome is put on top of the main region, focused and announced, and says not to repeat the operation. */
function showOutcomeOnTop(outcome, page = null) {
  whenNoModal(() => {
    if (pageLeft(page)) return;
    const region = document.querySelector("#main-content"); const box = failureAlert(outcome);
    box.classList.add("doctor-refresh-failed");
    if (region) { region.querySelector(".doctor-refresh-failed")?.remove(); region.prepend(box); box.focus(); }
    announceFrom(page, outcomeText(outcome));
  });
}
/** C05.2 EXT-C051-02: refresh after a confirmed write without keys (If-Match commands). A refresh error is never a write error. */
// R01 closure CS-4: the page is taken here, after the write was answered. Safe only because leaving the page aborts its
// requests (api.forRoute): an aborted write rejects and never reaches this line.
async function refreshAfterWrite(refresh, written, target = null) {
  const page = currentPageRegion();
  let ok; try { ok = (await refresh()) !== false; } catch { ok = false; }
  if (ok) settleAfterWrite(written, typeof target === "function" ? target() : target, page); else showOutcomeOnTop(refreshFailed(written), page);
  return ok;
}
/** R01-A: the authorization ended while the page was open: patient, context and text leave the screen. `last` says what is
 * known of the last operation (RV-R01-05 F4): an uncertain outcome is never described as "not recorded". */
const LAST_OPERATION = {
  saved: "L’ultimo salvataggio è stato registrato.",
  "save-uncertain": "L’esito dell’ultimo salvataggio non è verificabile: il testo inviato potrebbe essere stato registrato. Il testo dell’editor non è stato conservato.",
  "finalize-uncertain": "L’esito della finalizzazione non è verificabile: il referto potrebbe essere stato finalizzato.",
  "finalize-refused": "Il referto non è stato finalizzato.",
};
function showAccessLost(region, { unsaved = false, last = null } = {}) {
  const lines = ["L’autorizzazione potrebbe essere scaduta o revocata.", LAST_OPERATION[last]];
  if (unsaved && last !== "save-uncertain") lines.push(`Le modifiche ${last === "saved" ? "successive" : "non salvate"} non sono state registrate né conservate.`);
  const box = failureAlert({ kind: "gone", message: "Referto o accesso non più disponibile.", detail: lines.filter(Boolean).join(" ") });
  region.replaceChildren(h("div", { className: "stack" }, h("h1", { text: "Pagina non più accessibile" }), box, link("/app/doctor/today", "Torna a Oggi", "arrow-left")));
  focusSafely(box); announceFrom(currentPageRegion(), "");   // R01-BL-21: never erases what the next page announces
}
const PAGE_REFUSED = ["INVALID_CSRF", "INVALID_ORIGIN"];   // the request was refused, not the access
const lostAccess = (error) => Number(error?.status) === 404 || (Number(error?.status) === 403 && !PAGE_REFUSED.includes(error?.code));
/** C05.2 EXT-C051-01: the signed-in principal of the current Doctor page; operation keys are bound to it (memory only). */
let activePrincipal = () => null;
/** C08 (R01-BL-19): while `work` runs, leaving the page asks first. From the check of the earlier submissions to the outcome
 * shown: what the Doctor is told in between is nothing. The hold belongs to the route that started it. */
let holdLeave = () => () => {};
async function whileWriting(work) { const done = holdLeave(); try { return await work(); } finally { done(); } }
/** C05.2: outcome of a keyed create (FE-50) once `performWrite` has settled. */
function showKeyedOutcome(form, out, written, page) {
  if (!out.outcome) { settleAfterWrite(replayNotice(out.result, written), null, page); return; }
  if (out.outcome.kind === "refresh-failed") { showOutcomeOnTop(out.outcome, page); return; }
  replaceAlert(form, failureAlert(out.outcome));
}
/** C05.2-final ADR-049: the server operation token of one logical create, or the reason why no write is allowed now (an
 * earlier submission recorded, in progress, or no longer verifiable), with the explicit action that unblocks it. */
async function readyOperation(form, ops, retry, options = {}) {
  const ready = await ops.prepare(options);
  if (ready.kind === "ready") return ready.key;
  const notice = serverOperationNotice(ready);
  const box = failureAlert(notice);
  if (notice.action) box.lastElementChild.append(h("button", { className: "button button--secondary", type: "button", text: notice.action,
    onClick: () => retry(ready.kind === "completed-before" ? { newValue: ready.rows } : { acknowledged: ready.rows }) }));
  replaceAlert(form, box);
  return null;
}
/** D-05 / FE-44: one paragraph per typed line. */
const reportParagraphs = (section) => section.paragraphs.map((text) => h("p", { text }));

const main = (className) => h("main", { className: `page-main doctor-main ${className}`, id: "main-content", tabindex: "-1" });
const link = (href, label, iconName = null, className = "button button--secondary") => h("a", { className, href, "data-route": true }, iconName ? icon(iconName) : null, h("span", { text: label }));
const doctorDate = (value, options = { dateStyle: "medium" }) => formatDate(value, { timeZone: "Europe/Rome", ...options });
const timeOf = (value) => doctorDate(value, { timeStyle: "short" });
// C11-QA Q-17: one birth-date format (gg/mm/aaaa) on every doctor screen; dateStyle "short" wrote «12/03/80».
const birthDay = (value) => doctorDate(value, { day: "2-digit", month: "2-digit", year: "numeric" });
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
    h("div", { className: "doctor-safety__patient" }, h("span", { className: "doctor-avatar doctor-avatar--large", text: initials(encounter.patient.display_name) }), h("div", {}, h("strong", { text: encounter.patient.display_name.toUpperCase() }), h("span", { text: `Data di nascita: ${birthDay(encounter.patient.date_of_birth)}${age !== null ? `  ·  ${age} anni` : ""}` }))),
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

function doctorWorklistRow(row, { withDate = false } = {}) {
  const age = ageOf(row.patient.date_of_birth);
  const person = row.patient.display_name;
  const open = link(`/app/doctor/encounters/${row.public_id}`, "Apri", null, "button button--secondary");
  open.setAttribute("aria-label", `Apri accesso di ${person}`);
  return h("tr", { role: "row" },
    h("td", { role: "cell", dataset: { label: withDate ? "Data e ora" : "Orario" } }, h("strong", { text: worklistWhen(row.appointment.starts_at, { withDate }) })),
    h("td", { role: "cell", dataset: { label: "Paziente" } }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", "aria-hidden": "true", text: initials(person) }), h("div", {}, h("strong", { text: person }), h("span", { text: `${birthDay(row.patient.date_of_birth)}${age !== null ? ` · ${age} anni` : ""}` })))),
    h("td", { role: "cell", dataset: { label: "Prestazione e sede" } }, h("div", { className: "doctor-service-cell" }, icon("activity"), h("div", {}, h("strong", { text: row.appointment.service_name }), h("span", { text: row.location?.name || "Sede non disponibile" })))),
    h("td", { role: "cell", dataset: { label: "Stato" } }, statusBadge(row.status)),
    h("td", { role: "cell", dataset: { label: "Azione" } }, open)
  );
}

function doctorWorklistTable(rows, { withDate = false } = {}) {
  return h("div", { className: "doctor-table-wrap" }, h("table", { className: "doctor-table doctor-worklist-table", role: "table" },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, ...[withDate ? "Data e ora" : "Orario", "Paziente", "Prestazione e sede", "Stato", "Azione"].map((label) => h("th", { scope: "col", role: "columnheader", text: label })))),
    h("tbody", { role: "rowgroup" }, ...rows.map((row) => doctorWorklistRow(row, { withDate })))
  ));
}

export function doctorTodayPage({ api, todayOnly = true }) {
  const node = main("doctor-today-page");
  // Keep the page heading in all request states, including 503 and retry.
  const heading = h("header", { className: "doctor-page-heading" }, h("div", {}, h("h1", { text: todayOnly ? "Oggi" : "Accessi" }), h("p")));
  const body = h("div", { className: "doctor-today__body" }, loadingState("Caricamento attività di oggi…"));
  node.append(heading, body);
  let currentPage = 1;
  const load = async (pageNumber = currentPage) => {
    const now = new Date();
    heading.querySelector("p").textContent = doctorDate(now, { dateStyle: "full" });
    body.replaceChildren(loadingState("Caricamento attività di oggi…"));
    try {
      // Encounters are the primary worklist. An unavailable reports service must not hide it.
      // C05.1 FE-69: the server filters (today, open, start order) or paginates (accesses, most recent first).
      const encountersRequest = todayOnly
        ? collectAllPages((page, size) => api.listEncounters(page, size, todayWorklistQuery(now)))
        : api.listEncounters(pageNumber, 25, accessesQuery()).then((result) => normalizePage(result.payload, pageNumber));
      // The accesses page keeps its «Prossimo accesso» card on today's open accesses, independent of the page shown.
      const todayRequest = todayOnly ? encountersRequest : collectAllPages((page, size) => api.listEncounters(page, size, todayWorklistQuery(now)));
      const [encountersOutcome, reportsOutcome, todayOutcome] = await Promise.allSettled([encountersRequest, api.listReports(1, 3, null, "DRAFT"), todayRequest]);
      if (encountersOutcome.status === "rejected") throw encountersOutcome.reason;
      currentPage = pageNumber;
      const serverPage = todayOnly ? null : encountersOutcome.value;
      const valid = encountersOutcome.value.items.filter((row) => Number.isFinite(Date.parse(row.appointment?.starts_at)));
      const rows = todayOnly
        ? valid.sort((a, b) => Date.parse(a.appointment.starts_at) - Date.parse(b.appointment.starts_at) || a.public_id.localeCompare(b.public_id))
        : valid;
      const dayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome", year: "numeric", month: "2-digit", day: "2-digit" });
      const today = dayFormat.format(now);
      const todaySource = todayOnly ? rows : (todayOutcome.status === "fulfilled" ? todayOutcome.value.items : []);
      // Defence in depth: the server already filtered by local day and status; the same rule is re-applied here.
      const todayRows = todaySource.filter((row) => Number.isFinite(Date.parse(row.appointment?.starts_at)) && ["PLANNED", "IN_PROGRESS"].includes(row.status)
        && dayFormat.format(new Date(row.appointment.starts_at)) === today);
      const worklistRows = todayOnly ? todayRows : rows;
      const drafts = reportsOutcome.status === "fulfilled"
        ? (reportsOutcome.value.payload.items || []).filter((row) => row.status === "DRAFT") : [];
      const worklist = h("section", { className: "card doctor-card doctor-today__worklist" }, h("h2", { text: todayOnly ? "Prossimi accessi" : "Accessi assegnati" }), worklistRows.length ? doctorWorklistTable(worklistRows, { withDate: !todayOnly }) : emptyState("Nessun accesso", todayOnly ? "Non risultano accessi clinici aperti per oggi." : "Non risultano accessi clinici assegnati."));
      if (serverPage && (serverPage.hasNext || serverPage.hasPrevious)) worklist.append(h("p", { className: "muted", text: `${serverPage.total} accessi in totale` }),
        pagination({ page: serverPage.page, hasNext: serverPage.hasNext, onPrevious: () => load(serverPage.page - 1), onNext: () => load(serverPage.page + 1) }));
      const draftsCard = h("section", { className: "card doctor-card doctor-drafts" }, h("h2", { text: "Referti in bozza" }));
      if (reportsOutcome.status === "rejected") draftsCard.append(serviceError(reportsOutcome.reason, load));
      else if (drafts.length) for (const row of drafts.slice(0, 3)) {
        const who = reportListIdentity(row);  // C05.1 CS-10: the real patient, not a placeholder
        const open = link(`/app/doctor/reports/${row.public_id}`, "Apri");
        open.setAttribute("aria-label", `Apri bozza di ${who.patient}`);
        draftsCard.append(h("div", { className: "doctor-draft-row" }, icon("file-text"), h("div", {}, h("strong", { text: who.patient }), h("span", { text: [reportLabel(row.report_type), who.version].filter(Boolean).join(" · ") }), h("small", { text: `Creato ${doctorDate(row.created_at, { dateStyle: "short", timeStyle: "short" })}` })), open));
      }
      else draftsCard.append(h("p", { className: "muted", text: "Nessuna bozza aperta." }));
      if (drafts.length) draftsCard.append(link("/app/doctor/reports?status=DRAFT", "Vedi tutte le bozze"));
      const upcoming = doctorNextAccess(todayRows, now);
      const next = upcoming?.row;
      const nextCard = h("section", { className: "card doctor-card doctor-next" }, h("h2", { text: "Prossimo accesso" }));
      if (next) nextCard.append(h("div", { className: "doctor-next__panel" }, h("strong", { className: "doctor-next__time", text: timeOf(next.appointment.starts_at) }), upcoming.late ? h("span", { className: "badge badge--warning doctor-next__late" }, icon("clock"), "In ritardo") : null, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(next.patient.display_name) }), h("div", {}, h("strong", { text: next.patient.display_name }), h("span", { text: `Data di nascita: ${birthDay(next.patient.date_of_birth)}` }))), h("span", {}, icon("heart-pulse"), next.appointment.service_name), h("span", {}, icon("map-pin"), next.location?.name || "Sede"), link(`/app/doctor/encounters/${next.public_id}`, "Apri", null, "button")));
      // C05.1 review PF-03: a failed request for today's accesses is an error, never a false «no access today».
      else if (!todayOnly && todayOutcome.status === "rejected") nextCard.append(serviceError(todayOutcome.reason, load));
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
  const body = h("div", {}, loadingState("Caricamento pazienti assegnati…")); node.append(body);   // the placeholder goes, the container stays
  const load = async () => {
    try {
      const result = await collectAllPages((page, size) => api.listEncounters(page, size));
      const map = new Map();
      for (const encounter of result.items) if (!map.has(encounter.patient.public_id)) map.set(encounter.patient.public_id, encounter);
      const rows = [...map.values()];
      body.replaceChildren(h("header", { className: "doctor-page-heading" }, h("div", {}, h("h1", { text: "Pazienti assegnati" }), h("p", { text: "Pazienti presenti negli accessi clinici autorizzati." }))), h("section", { className: "card doctor-card" }, rows.length ? h("div", { className: "doctor-patient-list" }, ...rows.map((row) => h("article", { className: "doctor-patient-row" }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(row.patient.display_name) }), h("div", {}, h("strong", { text: row.patient.display_name }), h("span", { text: `Data di nascita: ${birthDay(row.patient.date_of_birth)}` }))), h("span", { text: row.appointment.service_name }), link(`/app/doctor/encounters/${row.public_id}`, "Apri accesso")))) : emptyState("Nessun paziente", "Non risultano pazienti negli accessi assegnati.")));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
  };
  load(); return node;
}

function doctorAllergyWarning(dossier) {
  const { confirmed, verification, review } = allergyAlerts(dossier.allergies);
  const allergy = confirmed[0];
  const pendingNotice = verification.length
    ? alertBox(pendingAllergyNotice(verification), "warning")
    : null;
  // C05.2-final M3c/M3b: inconsistent correction chains, a separate warning that never replaces the other two.
  const reviewNotice = review.length ? alertBox(allergyChainReviewNotice(review), "warning") : null;
  const pending = pendingNotice && reviewNotice ? h("div", { className: "stack" }, pendingNotice, reviewNotice) : pendingNotice || reviewNotice;
  if (!allergy && !pending) {
    const { state } = allergyOverview(dossier.allergies);
    return alertBox(state === "NONE_KNOWN" ? "Nessuna allergia nota." : "Informazione sulle allergie non disponibile.", "info");
  }
  if (!allergy) return pending;
  const banner = h("section", { className: "doctor-allergy-alert" },
    icon("triangle-alert"),
    h("div", {},
      h("strong", { text: "Allergia documentata" }),
      // C05.2 ADR-048 §4: each documented allergen says whether a doctor verified it (text, not colour). Wording: matrix M7.
      h("b", { text: confirmed.map((row) => `${row.display || "Allergia presente"} (${allergyTier(row) === "DOCUMENTED_VERIFIED" ? "verificata" : "non verificata"})`).join(", ") })
    ),
    h("p", { text: "Prestare attenzione nella prescrizione di farmaci e nella scelta dei trattamenti." })
  );
  return pending ? h("div", { className: "stack" }, banner, pending) : banner;
}

function doctorSummary({ encounter, dossier, report }) {
  const latest = summaryObservations(dossier.observations, 2);  // C05.1 BR-02: no stale value shown as current
  const problems = (dossier.problems || []).filter(isCurrentAssertion);  // C05.2 ADR-048 §4: refuted/superseded are history

  const left = h("div", { className: "doctor-content-stack" });

  // C05 D-08: the summary has its own page heading, so the route is announced like the other sections.
  left.append(h("header", { className: "doctor-section-heading" }, h("div", {}, h("h1", { text: "Riepilogo accesso" }))));
  // C05.2 CS-C051-11: a whole invalidated encounter is stated in words (not colour only), right after the heading, at every
  // width; a static notice, not role=alert (it is not an event). Its records stay history; none is invalidated one by one.
  if (encounter.status === "ENTERED_IN_ERROR") left.append(h("section", { className: "alert alert--danger doctor-encounter-invalidated", "aria-labelledby": "doctor-encounter-invalidated-title" },
    icon("triangle-alert"),
    h("div", {},
      h("h2", { id: "doctor-encounter-invalidated-title", text: "Accesso invalidato" }),
      h("p", { text: "I dati registrati in questo accesso non sono validi: parametri e referto restano nello storico e non sono mostrati come valori correnti." }),
      h("p", { text: "Le informazioni riportate da questo accesso devono essere verificate prima di essere usate." }))));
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
    : null;
  const missing = missingValueNotices(dossier.observations);
  // CS-C051-01: «Nessun parametro disponibile» is never shown next to a missing-value notice.
  const vitalsOrEmpty = latest.length || missing.length ? vitalsContent : h("p", { className: "muted", text: "Nessun parametro disponibile." });

  left.append(h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" },
      h("h2", {}, icon("activity"), "Ultimi parametri"),
      link(`/app/doctor/encounters/${encounter.public_id}/observations`, "Vedi tutti", "arrow-right", "doctor-inline-link")
    ),
    vitalsOrEmpty,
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
      h("dt", { text: "Data di nascita" }), h("dd", { text: birthDay(encounter.patient.date_of_birth) })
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
  // C05.2-final ADR-049: one server operation token per logical submission (server-side reconciliation, memory only).
  const ops = createServerOperation({ api, operation: "clinical.observation.create", targetType: "Encounter", targetId: encounter.public_id });
  const send = (options = {}) => whileWriting(async () => {
    const page = currentPageRegion(); const button = form.querySelector('[type="submit"]'); setBusy(button, true); let key = null;
    try {
      const payload = { clinical_code_public_id: select.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null, status: "FINAL" };
      key = await readyOperation(form, ops, send, options); if (!key) return;
      // C05.2 EXT-C051-02: the write and the refresh are separate steps (performWrite).
      const out = await performWrite({ mutate: () => api.createObservation(encounter.public_id, payload, key),
        refresh: () => { form.reset(); return reload(); }, keys: ops, classify: (error) => assertionFailure(error, "observations"), written: "Parametro registrato." });
      showKeyedOutcome(form, out, "Parametro registrato.", page);
    } finally { ops.release(key); setBusy(button, false); }
  });
  form.onsubmit = (event) => { event.preventDefault(); if (select.disabled || validationSummary(form)) return; send(); };
  return form;
}

const observationEtag = (row) => `"observation:${row.public_id}:${row.version}"`;
/** C05 FE-42: a current FINAL/CORRECTED value of THIS encounter can be corrected or invalidated (server decides the rest). */
const observationActionable = (row, encounter) => row.is_current && ["FINAL", "CORRECTED"].includes(row.status)
  && row.encounter_public_id === encounter.public_id && ["IN_PROGRESS", "COMPLETED"].includes(encounter.status);

function observationCorrectionDialog({ api, row, reload }) {
  const form = h("form", { method: "dialog", className: "stack", novalidate: true },
    h("div", { className: "dialog__body" },
      h("h2", { text: `Correggi ${row.display}` }),
      h("p", { text: `Valore registrato: ${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}. Il valore originale resta nello storico come sostituito.` }),
      h("label", { className: "field", for: "observation-correct-value" }, "Valore corretto", h("input", { id: "observation-correct-value", name: "value_numeric", type: "number", step: "any", required: true })),
      h("label", { className: "field", for: "observation-correct-unit" }, "Unità di misura", h("input", { id: "observation-correct-unit", name: "unit_code", maxlength: "64", value: row.unit_code || "" })),
      h("label", { className: "field", for: "observation-correct-reason" }, "Motivo", h("select", { id: "observation-correct-reason", name: "reason_code", required: true }, h("option", { value: "", text: "Seleziona il motivo" }), ...OBSERVATION_CORRECTION_REASONS.map(({ code, label }) => h("option", { value: code, text: label }))))),
    h("div", { className: "dialog__actions" }));
  const dialog = h("dialog", { "aria-label": `Correggi ${row.display}` }, form);
  const confirm = h("button", { className: "button", type: "submit", text: "Registra correzione" });
  const back = h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() });
  form.lastChild.append(back, confirm);
  form.onsubmit = async (event) => {
    event.preventDefault(); if (validationSummary(form)) return; setBusy(confirm, true); back.disabled = true;
    try {
      await whileWriting(() => api.correctObservation(row.public_id, { reason_code: form.elements.reason_code.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null }, observationEtag(row)));
      dialog.close();
    } catch (error) { replaceAlert(form.firstChild, failureAlert(recordMutationFailure(error, "observation"))); return; }
    finally { setBusy(confirm, false); back.disabled = false; }
    await refreshAfterWrite(reload, "Correzione registrata.");  // C05.2 EXT-C051-02: after the dialog closed, never inside it
  };
  mountDialog(dialog); form.elements.value_numeric.focus(); return dialog;
}

function observationActions({ api, row, encounter, reload }) {
  if (!observationActionable(row, encounter)) return null;
  // RV-FE F6: the correction dialog edits a number, so only QUANTITY rows can be corrected; any row can be invalidated.
  const correct = row.value_type === "QUANTITY" ? h("button", { className: "button button--secondary doctor-row-action", type: "button", "aria-label": `Correggi ${row.display}`, text: "Correggi",
    onClick: () => observationCorrectionDialog({ api, row, reload }) }) : null;
  const invalidate = h("button", { className: "button button--secondary doctor-row-action doctor-invalidate-action", type: "button", "aria-label": `Invalida ${row.display}`, text: "Invalida",
    onClick: () => reasonDialog({
      title: `Invalidare ${row.display}?`,
      message: "Il valore è stato registrato per errore. Resta nello storico come invalidato e non compare più tra i valori correnti.",
      contextRows: [["Valore", `${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}`], ["Rilevato", doctorDate(row.effective_at, { dateStyle: "medium", timeStyle: "short" })]],
      reasons: ENCOUNTER_INVALIDATION_REASONS, confirmLabel: "Invalida valore", danger: true,
      errorMessage: (error) => dialogOutcome(recordMutationFailure(error, "observation")),
      onConfirm: async (reason) => { await whileWriting(() => api.enterObservationInError(row.public_id, reason, observationEtag(row))); refreshAfterWrite(reload, "Valore invalidato."); },
    }) });
  return h("div", { className: "doctor-row-actions" }, correct, invalidate);
}

function doctorObservations({ api, encounter, dossier, reload }) {
  const rows = dossier.observations || [];
  let table;
  if (rows.length) {
    const head = h("thead", {},
      h("tr", {}, ...["Data e ora", "Parametro", "Valore", "Stato", "Azioni"].map((label) =>
        h("th", { scope: "col", text: label })
      ))
    );
    // C05 D-07: a value that is no longer valid is struck through and labelled (never colour alone).
    const body = h("tbody", {}, ...rows.map((row) =>
      h("tr", { className: row.status === "ENTERED_IN_ERROR" || row.encounter_invalidated || row.superseded_by_public_id ? "doctor-row--invalidated" : "" },
        h("td", { dataset: { label: "Data e ora" }, text: doctorDate(row.effective_at, { dateStyle: "medium", timeStyle: "short" }) }),
        h("td", { dataset: { label: "Parametro" }, text: row.display }),
        h("td", { dataset: { label: "Valore" } }, h("strong", { text: `${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}` }),
          row.correction_reason_code ? h("small", { className: "doctor-row-reason", text: `Motivo: ${reasonLabel(row.correction_reason_code)}` }) : null,
          // C05.2 §12: author of the value (full-dossier readers only; absent otherwise, never a placeholder).
          row.recorder?.display_name ? h("small", { className: "doctor-row-author", text: `Registrato da ${row.recorder.display_name}` }) : null),
        h("td", { dataset: { label: "Stato" } }, statusBadge(observationStatusCode(row))),
        h("td", { dataset: { label: "Azioni" } }, observationActions({ api, row, encounter, reload }))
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
    // C05-UX-01: the five-column history needs the full width below 90rem; the form follows it (the heading button links to it).
    h("div", { className: "doctor-two-column doctor-two-column--wide-table" }, history, editor)
  );
}
function doctorAssertionForm(api, encounter, kind, reload, loadCodes) {
  const cfg = { allergies:["Aggiungi allergia","ALLERGY"], problems:["Aggiungi problema","PROBLEM"], medications:["Aggiungi farmaco","MEDICATION"] }[kind];
  const form = h("form", { className: "doctor-inline-form", hidden: true }, h("label", { className: "field" }, "Voce clinica", h("select", { name: "clinical_code_public_id", required: true }, h("option", { value: "", text: "Seleziona" }))), kind === "allergies" ? h("label", { className: "field" }, "Dichiarazione", h("select", { name: "assertion" }, h("option", { value: "PRESENT", text: "Presente" }), h("option", { value: "KNOWN_ABSENT", text: "Assenza nota" }), h("option", { value: "UNKNOWN", text: "Non noto" }))) : null, h("label", { className: "field" }, kind === "medications" ? "Dosaggio dichiarato" : "Nota", h("textarea", { name: "note", maxlength: "4000" })), h("div", { className: "doctor-form-actions" }, h("button", { className: "button", type: "submit", text: "Registra" }), h("button", { className: "button button--secondary", type: "button", text: "Annulla", onClick: () => { form.hidden = true; } })));
  const select = form.elements.clinical_code_public_id;
  const focusCatalog = mountClinicalCatalog({ form, loadCodes, categories: [cfg[1]], id: "doctor-" + kind + "-catalog" });
  const ops = createServerOperation({ api, operation: `clinical.${{ allergies: "allergy", problems: "problem", medications: "medication" }[kind]}.create`, targetType: "Encounter", targetId: encounter.public_id });  // C05.2-final ADR-049
  if (kind === "allergies") {
    // C05 D-01 / FE-45: «Assenza nota» and «Non noto» are statements without an allergen (server: a code is required only for PRESENT, optional otherwise).
    const assertion = form.elements.assertion;
    const sync = () => { select.required = allergyCodeRequired(assertion.value); };
    assertion.addEventListener("change", sync); sync();
  }
  const send = (options = {}) => whileWriting(async () => { const page = currentPageRegion(); const button = form.querySelector('[type="submit"]'); setBusy(button, true); let key = null; try { let payload; if (kind === "allergies") payload = { clinical_code_public_id: select.value || null, assertion: form.elements.assertion.value, clinical_status: "ACTIVE", note: form.elements.note.value || null }; else if (kind === "medications") payload = { clinical_code_public_id: select.value, status: "ACTIVE", dosage_text: form.elements.note.value || null }; else payload = { clinical_code_public_id: select.value, status: "ACTIVE", note: form.elements.note.value || null }; key = await readyOperation(form, ops, send, options); if (!key) return; const out = await performWrite({ mutate: () => api.createClinicalAssertion(encounter.public_id, kind, payload, key), refresh: reload, keys: ops, classify: (error) => assertionFailure(error, kind), written: "Voce registrata." }); showKeyedOutcome(form, out, "Voce registrata.", page); } finally { ops.release(key); setBusy(button, false); } });
  form.onsubmit = (event) => { event.preventDefault(); if (select.disabled || validationSummary(form)) return; send(); };
  return { form, focusCatalog, label: cfg[0] };
}

const assertionItemText = (row) => (row.assertion ? allergyStatementText(row) : row.display || "Informazione non disponibile");
const selectField = (id, name, label, options, placeholder) => h("label", { className: "field", for: id }, label,
  h("select", { id, name, required: true }, h("option", { value: "", text: placeholder }), ...options.map(({ code, label: text }) => h("option", { value: code, text }))));
const isoOrNull = (value) => (value ? new Date(value).toISOString() : null);

/** C05.2 ADR-048 A-D dialog. The patient identity is repeated (RV04 CS-A11), the version read travels in If-Match; a
 * 412 / uncertain outcome re-reads the item and reconciles (never resent, never worded as «another session»). */
// rc4 BQ24: the «no future date» limit follows the clock while the dialog stays open.
const refreshDateMax = (event) => { event.currentTarget.max = resolveDateMax(); };
function assertionDialog({ api, encounter, patient, kind, row, action, reload, loadCodes }) {
  const id = (name) => `assertion-${action}-${name}`;
  const fields = [];
  if (action === "verify") fields.push(
    selectField(id("method"), "method_code", "Metodo di verifica", ASSERTION_VERIFICATION_METHODS, "Seleziona il metodo"),
    selectField(id("outcome"), "outcome", "Esito", [{ code: "CONFIRMED", label: "Confermata" }, { code: "REFUTED", label: "Esclusa dopo verifica" }], "Seleziona l’esito"));
  if (action === "correct") {
    fields.push(selectField(id("reason"), "reason_code", "Motivo", ASSERTION_CORRECTION_REASONS, "Seleziona il motivo"));
    const coded = kind !== "allergies" || row.assertion === "PRESENT";
    if (coded) fields.push(h("label", { className: "field", for: id("code") }, "Voce clinica corretta", h("select", { id: id("code"), name: "clinical_code_public_id", required: true }, h("option", { value: "", text: "Seleziona" }))));
    if (kind === "allergies") fields.push(h("p", { className: "muted", text: "La dichiarazione (presente, assenza nota, non noto) non si cambia con una correzione: usa la verifica o l’annullamento." }));
    if (kind === "medications") fields.push(h("label", { className: "field", for: id("dosage") }, "Dosaggio dichiarato", h("textarea", { id: id("dosage"), name: "dosage_text", maxlength: "4000" })),
      h("label", { className: "field", for: id("start") }, "Inizio dichiarato (facoltativo)", h("input", { id: id("start"), name: "started_at", type: "datetime-local" })));
    else fields.push(h("label", { className: "field", for: id("note") }, "Nota", h("textarea", { id: id("note"), name: "note", maxlength: "4000" })));
    if (kind === "problems") fields.push(h("label", { className: "field", for: id("onset") }, "Insorgenza (facoltativa)", h("input", { id: id("onset"), name: "onset_at", type: "datetime-local" })));
    fields.push(h("p", { className: "muted", text: "La voce originale resta nello storico come sostituita; la nuova voce parte non verificata." }));
  }
  if (action === "invalidate") fields.push(selectField(id("reason"), "reason_code", "Motivo", ASSERTION_INVALIDATION_REASONS, "Seleziona il motivo"),
    h("p", { className: "muted", text: "Annullare significa che la voce è stata registrata per errore; resta nello storico. Per una voce non confermata dalla verifica usa «Verifica» con esito «Esclusa»." }));
  if (action === "resolve") fields.push(h("label", { className: "field", for: id("when") }, kind === "medications" ? "Data di fine" : "Data di risoluzione",
    h("input", { id: id("when"), name: "effective_at", type: "datetime-local", required: true, max: resolveDateMax(), onFocus: refreshDateMax, onInput: refreshDateMax, "data-range-message": "La data non può essere nel futuro." })));
  const title = `${ACTION_LABELS[action]}: ${assertionItemText(row)}`;
  const form = h("form", { method: "dialog", className: "stack", novalidate: true },
    h("div", { className: "dialog__body" }, h("h2", { text: title }),
      h("p", { className: "doctor-dialog-patient", text: `Paziente: ${[patient?.first_name, patient?.last_name].filter(Boolean).join(" ") || "non disponibile"}${patient?.date_of_birth ? `, nato/a il ${birthDay(patient.date_of_birth)}` : ""}` }),
      ...fields),
    h("div", { className: "dialog__actions" }));
  const dialog = h("dialog", { "aria-label": title }, form);
  const confirm = h("button", { className: "button", type: "submit", text: ACTION_LABELS[action] });
  const back = h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() });
  form.lastChild.append(back, confirm);
  const focusCatalog = form.elements.clinical_code_public_id
    ? mountClinicalCatalog({ form, loadCodes, categories: [{ allergies: "ALLERGY", problems: "PROBLEM", medications: "MEDICATION" }[kind]], id: id("catalog") }) : null;
  const body = () => {
    const value = (name) => form.elements[name]?.value || null;
    if (action === "verify") return { method_code: value("method_code"), outcome: value("outcome") };
    if (action === "invalidate") return { reason_code: value("reason_code") };
    if (action === "resolve") return { effective_at: isoOrNull(value("effective_at")) };
    const out = { reason_code: value("reason_code"), clinical_code_public_id: value("clinical_code_public_id") };
    if (kind === "allergies") Object.assign(out, { assertion: row.assertion, note: value("note") });
    else if (kind === "problems") Object.assign(out, { note: value("note"), onset_at: isoOrNull(value("onset_at")) });
    else Object.assign(out, { dosage_text: value("dosage_text"), started_at: isoOrNull(value("started_at")) });
    return out;
  };
  // C05.2-final EXT-C052-01: the re-read keeps the whole list, so a CORRECT can be compared with its replacement.
  let rows = null;
  const reread = async () => {
    try { const fresh = await api.getDossier(patient.public_id); rows = fresh?.[kind] || []; return rows.find((item) => item.public_id === row.public_id) || null; }
    catch { return undefined; }
  };
  form.onsubmit = async (event) => {
    event.preventDefault(); if (validationSummary(form)) return; setBusy(confirm, true); back.disabled = true;
    const sent = body();
    try {
      await whileWriting(() => api.assessAssertion(encounter.public_id, kind, row.public_id, ACTION_PATHS[action], sent, assertionEtag(kind, row)));
      dialog.close();
    } catch (error) {
      let outcome = assessmentFailure(error);
      if (["stale", "uncertain", "confirmed", "conflict"].includes(outcome.kind)) {
        const current = await reread();
        if (current !== undefined) outcome = outcome.kind === "conflict" && current ? outcome : assessmentReconcile(action, sent, current, { expectedVersion: row.version, rows });
      }
      if (outcome.kind === "already") { dialog.close(); await refreshAfterWrite(reload, `${outcome.message} ${outcome.detail}`); return; }
      // C05.2 §12 (BQ-F1): the reload re-reads, then focus lands on the page heading with an announcement (never <body>).
      replaceAlert(form.firstChild, failureAlert(outcome, { onReload: async () => { dialog.close(); await refreshAfterWrite(reload, "Versione corrente ricaricata."); } }));
      // §16 a11y review A3: the version read is stale (or the outcome unknown): no second confirm with it, only reload or back.
      if (RECONCILE_RELOAD_KINDS.includes(outcome.kind)) confirm.remove();
      return;
    } finally { setBusy(confirm, false); back.disabled = false; }
    await refreshAfterWrite(reload, `${ACTION_LABELS[action]}: operazione registrata.`);
  };
  mountDialog(dialog);
  (form.querySelector("select, input, textarea") || confirm).focus();
  focusCatalog?.();
  return dialog;
}

/** C05.2 decisions 4-5 / RV04 CS-A5: provenance (who recorded it) and the assessment history, separate from the status. */
function assertionHistory(row) {
  const entries = row.history || [];
  const recorder = row.recorder?.display_name ? h("p", { className: "doctor-assertion-recorder", text: `Registrata da ${row.recorder.display_name} il ${doctorDate(row.recorded_at, { dateStyle: "medium", timeStyle: "short" })}` }) : null;
  if (!entries.length) return recorder;
  return h("div", {}, recorder, h("details", { className: "doctor-assertion-history" }, h("summary", { text: `Storico verifiche e modifiche (${entries.length})` }),
    h("ol", {}, ...entries.map((entry) => h("li", { text: historyEntryText(entry) })))));
}
function assertionStatusCell(row) {
  const code = assertionStatusCode(row);
  const provenance = assertionProvenance(row).filter((label) => label !== code);
  return h("div", { className: "doctor-assertion-status" }, statusBadge(code), ...provenance.map((label) => statusBadge(label)));
}
function assertionActionsCell({ api, encounter, patient, kind, row, reload, loadCodes }) {
  const actions = assertionActions(kind, row, encounter);
  if (!actions.length) return h("span", { className: "muted", text: "—" });
  return h("div", { className: "doctor-assertion-actions" }, ...actions.map((action) => h("button", {
    className: "button button--secondary button--small", type: "button", text: ACTION_LABELS[action],
    "aria-label": `${ACTION_LABELS[action]}: ${assertionItemText(row)}`,
    onClick: () => assertionDialog({ api, encounter, patient, kind, row, action, reload, loadCodes }) })));
}

function conditionSection({ api, encounter, patient = null, title, kind, rows, columns, reload, loadCodes, iconName, danger = false }) {
  const { form, focusCatalog, label } = doctorAssertionForm(api, encounter, kind, reload, loadCodes);
  if (encounter.status === "IN_PROGRESS") columns = [...columns, { label: "Azioni", render: (row) => assertionActionsCell({ api, encounter, patient, kind, row, reload, loadCodes }) }];
  const action = encounter.status === "IN_PROGRESS" ? h("button", { className: "button button--secondary", type: "button", onClick: () => { form.hidden = !form.hidden; if (!form.hidden) focusCatalog(); } }, icon("plus"), h("span", { text: label })) : null;
  const table = h("div", { className: "doctor-table-wrap" }, h("table", { className: "doctor-table" }, h("thead", {}, h("tr", {}, ...columns.map((col) => h("th", { scope: "col", text: col.label })))), h("tbody", {}, ...rows.map((row) => h("tr", {}, ...columns.map((col) => h("td", {}, col.render(row))))))));
  return h("section", { className: "card doctor-card doctor-condition-card" }, h("div", { className: "doctor-card__header" }, h("h2", { className: danger ? "doctor-heading--danger" : "" }, icon(iconName), title), action), rows.length ? table : h("p", { className: "muted", text: "Nessuna informazione registrata." }), form);
}

function doctorConditions({ api, encounter, dossier, reload }) {
  let catalog;
  const loadCodes = () => catalog ??= collectAllPages((page, size) => api.listClinicalCodes(page, size))
    .catch(error => { catalog = null; throw error; });
  const patient = dossier.patient || null;
  const colsBase = [{ label:"Voce", render:(row)=>h("div", {}, h("strong", { text: assertionItemText(row) }), assertionHistory(row)) }, { label:"Stato", render:(row)=>assertionStatusCell(row) }, { label:"Data di documentazione", render:(row)=>h("span", { text: doctorDate(row.recorded_at, { dateStyle:"medium" }) }) }];
  return h("div", { className: "doctor-section-page doctor-conditions-page" }, h("header", { className: "doctor-section-heading" }, h("div", {}, h("h1", { text: "Problemi e allergie" }), h("p", { text: "Consulta le informazioni cliniche rilevanti per la gestione della visita." }))), conditionSection({ api, encounter, patient, title:"Allergie", kind:"allergies", rows:dossier.allergies || [], reload, loadCodes, iconName:"triangle-alert", danger:true, columns:[{label:"Allergene",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di documentazione",render:colsBase[2].render}] }), conditionSection({ api, encounter, patient, title:"Problemi attivi", kind:"problems", rows:dossier.problems || [], reload, loadCodes, iconName:"heart-pulse", columns:[{label:"Problema",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di insorgenza",render:colsBase[2].render}] }), conditionSection({ api, encounter, patient, title:"Farmaci dichiarati", kind:"medications", rows:dossier.medications || [], reload, loadCodes, iconName:"file-text", columns:[{label:"Farmaco",render:colsBase[0].render},{label:"Stato",render:colsBase[1].render},{label:"Data di dichiarazione",render:colsBase[2].render}] }), alertBox("Alcune informazioni sono in sola lettura in base al contesto assistenziale corrente.", "info"));
}

function doctorNewReportDraft({ api, encounter, setLeaveGuard = () => {}, navigate = (path) => location.assign(path), onAccessLost = () => {} }) {
  const form = h("form", { className: "card doctor-card doctor-new-report" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("file-text"), "Nuovo referto")),
    // C11-QA Q-20: the type is chosen by name (the catalogue type the server accepts), never typed as a code.
    h("label", { className: "field" }, "Tipo", h("select", { name: "report_type", required: true }, h("option", { value: "VISIT_REPORT", text: reportLabel("VISIT_REPORT") }))),
    h("label", { className: "field doctor-report-editor__label" }, "Testo del referto", h("textarea", { name: "body", required: true, placeholder: "Inserisci anamnesi, esame obiettivo, conclusioni e indicazioni…" })),
    h("p", { className: "doctor-form-note" }, icon("info"), "La creazione salva una bozza. Il referto potrà essere finalizzato solo dopo un salvataggio coerente.")
  );
  const fields = () => JSON.stringify([form.elements.report_type.value, form.elements.body.value]);
  const state = reportEditState(fields, setLeaveGuard);
  // R01-A: the page moves to the saved draft after the create, so nothing may be typed while it is in flight.
  const lock = (locked) => { form.elements.report_type.disabled = locked; form.elements.body.readOnly = locked; };
  const submit = h("button", { className: "button", type: "submit", text: "Crea bozza" });
  const ops = createServerOperation({ api, operation: "report.create", targetType: "Encounter", targetId: encounter.public_id });  // C05.2-final ADR-049
  form.append(submit);
  const send = async (options = {}) => {
    setBusy(submit, true); lock(true); let key = null;
    try {
      let result, blocked = false;
      await whileWriting(() => state.run(async () => {
        const payload = { report_type: form.elements.report_type.value, body: form.elements.body.value };
        key = await readyOperation(form, ops, send, options); if (!key) { blocked = true; return; }
        result = await api.createReport(encounter.public_id, payload, key);
        ops.settle("done");
        state.saved(JSON.stringify([payload.report_type, payload.body]));
      }));
      if (blocked) return;
      const id = result?.payload?.data?.public_id;
      if (id) navigate(`/app/doctor/reports/${id}`);
    } catch (error) {
      const outcome = reportMutationFailure(error, "create"); ops.settle(outcome.kind);
      if (lostAccess(error) && form.isConnected) { state.saved(); onAccessLost({ unsaved: true }); } else replaceAlert(form, failureAlert(outcome));
    } finally {
      ops.release(key);
      setBusy(submit, false); lock(false);
    }
  };
  form.onsubmit = (event) => { event.preventDefault(); if (state.busy() || validationSummary(form)) return; send(); };
  return h("div", { className: "doctor-report-page" },
    h("div", { className: "doctor-report-title" }, h("h1", { text: "Referto" }), h("span", { className: "badge badge--warning" }, icon("pencil"), "Bozza")),
    h("section", { className: "doctor-report-context" },
      h("div", {}, h("strong", { text: encounter.appointment.service_name }), h("span", { text: "Nuova bozza" })),
      h("div", {}, icon("file-text"), h("span", { text: "Stai creando il referto di questa visita." }))
    ),
    form
  );
}

export function doctorEncounterPage({ api, session = null, id, section = "summary", setLeaveGuard = () => {}, holdLeave: hold = () => () => {}, navigate = (path) => location.assign(path), signal }) {
  holdLeave = hold; activePrincipal = () => session?.principal?.public_id ?? null;  // C05.2 EXT-C051-01: keys bound to the signed-in account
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
      const runEncounterCommand = async (currentTarget) => {
          setBusy(currentTarget, true);
          actionFeedback.replaceChildren();
          let stale = false;
          try {
            await whileWriting(() => (isCompletable ? api.completeEncounter : api.startEncounter)(encounter.public_id, etag));
          } catch (error) {
            const failure = encounterCommandFailure(error, { completing: isCompletable });
            stale = !["failed", "busy"].includes(failure.kind);   // busy: refused without a change, the same command may be repeated
            const notice = failureAlert(failure);
            if (failure.kind === "gone") {
              // R9: the patient context loaded before the rectification must not stay on screen.
              body.replaceChildren(notice, h("a", { className: "button button--secondary", href: "/app/doctor/today", "data-route": true, text: "Torna agli accessi di oggi" }));
            } else actionFeedback.append(notice);
            focusSafely(notice);
            return;
          } finally {
            if (currentTarget.isConnected) { setBusy(currentTarget, false); currentTarget.disabled = stale; }
          }
          // C05 review RV-3 / C05.2 EXT-C051-02: the write is confirmed; a failed refresh is reported as such, never as a failed write.
          await refreshAfterWrite(load, isCompletable ? "Accesso completato." : "Accesso avviato.", () => node.querySelector(".doctor-safety"));
      };
      // C05 D-C05-04 (user decision): completion is confirmed explicitly; open drafts are reported, never blocking.
      const openDrafts = (reportsResult.payload.items || []).filter((row) => row.status === "DRAFT").length;
      const action = canChangeEncounter ? h("button", {
        className: `button${isCompletable ? " button--secondary doctor-complete-action" : ""}`, type: "button",
        onClick: ({ currentTarget }) => {
          if (!isCompletable) { runEncounterCommand(currentTarget); return; }
          confirmationDialog({
            title: "Completare l’accesso?",
            message: openDrafts
              ? `Attenzione: ${openDrafts === 1 ? "è presente una bozza di referto non finalizzata" : `sono presenti ${openDrafts} bozze di referto non finalizzate`}. Potrai finalizzarla durante il periodo di follow-up (30 giorni).`
              : "L’accesso passerà a «Completato». Il referto potrà essere redatto o corretto durante il periodo di follow-up (30 giorni).",
            contextRows: [["Paziente", encounter.patient.display_name], ["Prestazione", encounter.appointment.service_name]],
            confirmLabel: "Completa accesso",
            onConfirm: () => runEncounterCommand(currentTarget),
          });
        },
      }, isCompletable ? icon("circle-check-big") : null,
      h("span", { text: isCompletable ? "Completa accesso" : "Avvia accesso" })) : null;
      // C05 FE-42 (ADR-037): the responsible doctor invalidates an access registered by mistake, with a closed-list reason.
      const invalidate = canChangeEncounter ? h("button", { className: "button button--secondary doctor-invalidate-action", type: "button",
        onClick: () => reasonDialog({
          title: "Invalidare l’accesso clinico?",
          message: "Usa questa azione solo per un accesso registrato per errore. Non è una cancellazione: i dati restano nello storico, esclusi dalle proiezioni correnti.",
          contextRows: [["Paziente", encounter.patient.display_name], ["Prestazione", encounter.appointment.service_name]],
          consequences: ["L’accesso passa a «Invalidato» e non accetta nuove registrazioni.", "Le attività infermieristiche terminano.", "Le bozze restano conservate e non modificabili."],
          reasons: ENCOUNTER_INVALIDATION_REASONS, confirmLabel: "Invalida accesso", danger: true,
          errorMessage: (error) => isConflict(error) ? "L’accesso non può essere invalidato nel suo stato attuale (ad esempio perché ha un referto finalizzato)." : dialogOutcome(recordMutationFailure(error, "encounter")),
          // RV-CS CS-C05-06: the invalidation revokes this doctor's relationship, so the encounter is no longer readable:
          // confirm the outcome here instead of reloading into «Contenuto non trovato».
          onConfirm: async (reason) => {
            const page = currentPageRegion();
            await whileWriting(() => api.enterEncounterInError(encounter.public_id, reason, etag));
            const heading = h("h1", { tabindex: "-1", text: "Accesso invalidato" });
            body.replaceChildren(h("section", { className: "card doctor-card stack doctor-invalidated-confirmation" }, heading,
              alertBox(`L’accesso di ${encounter.patient.display_name} è stato invalidato. Motivo: ${reasonLabel(reason)}.`, "success"),
              h("p", { text: "I dati restano nello storico, esclusi dalle proiezioni correnti. L’accesso non è più consultabile da questa sezione." }),
              link("/app/doctor/today", "Torna a Oggi", "arrow-left")));
            settleAfterWrite("Accesso invalidato.", heading, page);
          },
        }) }, icon("triangle-alert"), h("span", { text: "Invalida accesso" })) : null;
      let allergy = doctorAllergyWarning(dossier); let banner = doctorSafetyBanner(encounter);
      let patientContext = clinicalPatientContext(encounter.patient, hasConfirmedAllergy(dossier));
      const onAccessLost = (detail) => showAccessLost(body, detail);
      // R01-A: after a draft save the safety context is read again and replaced around the editor, which stays as it is.
      const refreshContext = async (live) => {
        const fresh = (await api.getEncounter(id)).payload.data; const freshDossier = await api.getDossier(fresh.patient.public_id);
        if (!live()) return fresh;
        const next = doctorSafetyBanner(fresh); banner.replaceWith(next); banner = next;
        allergy?.remove(); allergy = doctorAllergyWarning(freshDossier); if (allergy) banner.after(allergy);
        const context = clinicalPatientContext(fresh.patient, hasConfirmedAllergy(freshDossier)); patientContext.replaceWith(context); patientContext = context;
        placeCompactContent();
        return fresh;
      };
      const toolbar = h("div", { className: "doctor-encounter-toolbar" }, backLink("/app/doctor/today", "Oggi"), invalidate, action);
      const top = h("div", { className: "doctor-encounter-top" }, banner, allergy, toolbar, tabs);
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
            ? (encounter.status === "ENTERED_IN_ERROR" ? doctorLockedDraft({ report: fullReport, encounter }) : doctorDraftReport({ api, report: fullReport, encounter, etag: reportEtag, setLeaveGuard, reload: load, refreshContext, onAccessLost }))
            : kind === "invalidated"
              ? doctorInvalidatedReportWithNew({ api, report: fullReport, encounter, author: report.author?.display_name, setLeaveGuard, navigate, onAccessLost })
              : doctorFinalReport({ api, report: fullReport, encounter, etag: reportEtag, reload: load, author: report.author?.display_name });
        } else {
          content = doctorNewReportDraft({ api, encounter, setLeaveGuard, navigate, onAccessLost });
        }
      }
        else {
          content = doctorSummary({ api, encounter, dossier, report, encounterEtag: etag, reload: load });
          if (["PLANNED", "IN_PROGRESS"].includes(encounter.status)) {
            const assignments = nurseAssignmentPanel(api, encounter.public_id, whileWriting);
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
      body.replaceChildren(top, patientContext, content, mobileCompletion);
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
          else toolbar.append(...[invalidate, action, actionFeedback].filter(Boolean));
        }
      };
      placeCompactContent();
      return true;  // C05.2 EXT-C051-02: callers after a write distinguish a failed refresh from a failed write
    } catch (error) { body.replaceChildren(serviceError(error, load)); return false; }
  }; load(); return node;
}


// Lotto 2 / MB-15: only the invalidated report view asks for the historical consultation; any other view that meets a
// server refusal (the report was invalidated after the page loaded) reloads so the invalidated view and its warning appear.
function reportDocumentRows(api, report, { acknowledgeInvalidated = false, onSourceInvalidated = null } = {}) {
  const documents = [...(report.versions || [])].reverse().flatMap((version) =>
    (version.documents || []).map((document) => ({ ...document, version_no: version.version_no }))
  );
  const list = h("div", { className: "doctor-document-list" });

  for (const row of documents) {
    const open = h("button", { className: "button button--secondary", type: "button", text: "Apri", "aria-describedby": `document-${row.public_id} document-${row.public_id}-facts` });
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

    // C11 D-FIG-54: the row reads the server summary (file_name, mime_type, size_bytes, created_at).
    const facts = documentFacts(row, { reportVersion: row.version_no });
    list.append(h("div", { className: "doctor-document-row" },
      h("span", { className: "doctor-document-icon" }, icon("file-text")),
      h("div", {},
        h("strong", { id: `document-${row.public_id}`, text: facts.title }),
        h("span", { id: `document-${row.public_id}-facts`, text: facts.details.join(" · ") })
      ),
      open
    ));
  }
  return { list, documents };
}
function doctorUploadForm(api, current, onUploaded) {
  if (!current) return null;
  const form = h("form", { className:"doctor-upload-form" }, h("label", { className:"button button--secondary doctor-file-button" }, icon("plus"), h("span", { text:"Aggiungi documento" }), h("input", { name:"file", type:"file", accept:"application/pdf,image/jpeg,image/png", required:true })), h("input", { name:"category", type:"hidden", value:"REPORT" }));
  const input = form.elements.file;
  // C05.2-final ADR-049: one server operation token per upload (the server fingerprint covers the bytes; memory only).
  const ops = createServerOperation({ api, operation: "document.upload", targetType: "ReportVersion", targetId: current.public_id });
  let uploading = false;
  const send = (data, options = {}) => whileWriting(async () => {
    const page = currentPageRegion(); const button = form.querySelector(".doctor-file-button");
    uploading = true;
    setBusy(button, true, "Caricamento…");
    const written = "File caricato."; let key = null;
    try {
      key = await readyOperation(form, ops, (next) => send(data, next), options); if (!key) return;
      // RV-CS CS-C05-03 / C05.2 EXT-C051-02: once stored, a failed list refresh never reads as a failed upload.
      const out = await performWrite({ mutate: () => api.uploadDocument(data, key), refresh: async () => { input.value = ""; return onUploaded(); },
        keys: ops, classify: (error) => reportMutationFailure(error, "upload"), written });
      if (!out.outcome) { form.querySelector(":scope > .alert")?.remove(); settleAfterWrite(replayNotice(out.result, written), button, page); }
      else if (out.outcome.kind === "refresh-failed") {
        const stored = { ...out.outcome, message: "File caricato, ma l’elenco degli allegati non si è aggiornato.", detail: "Ricarica la pagina per vederlo: non caricarlo di nuovo." };
        // R01-BL-18: on a final report the failed re-read replaced the whole page, this form included: the outcome goes on top.
        if (form.isConnected) replaceAlert(form, failureAlert(stored)); else showOutcomeOnTop(stored, page);
      }
      else replaceAlert(form, failureAlert(out.outcome));
    } finally {
      ops.release(key);
      setBusy(button, false);
      uploading = false;
    }
  });
  input.addEventListener("change", () => {
    if (uploading || !input.files?.length) return;
    // Capture the file before setBusy temporarily detaches the label's children.
    const data = new FormData(form);
    data.set("kind", "CLINICAL");
    data.set("target_type", "ReportVersion");
    data.set("target_public_id", current.public_id);
    send(data);
  });
  return form;
}

// C11 mockup 03 (owner, 2026-12-21): a released or invalidated report is one sheet under one patient header.
function doctorReportContext(encounter) {
  const age = ageOf(encounter.patient.date_of_birth);
  const [state, stateIcon] = { COMPLETED: ["Completato", "check"], ENTERED_IN_ERROR: ["Invalidato", "triangle-alert"] }[encounter.status] || [statusCopy(encounter.status), "clock"];
  const fact = ([iconName, label, value]) => h("div", {}, h("dt", {}, icon(iconName), label), h("dd", { text: value }));
  return h("section", { className: "doctor-sheet-context", "aria-label": "Paziente e visita" },
    h("div", { className: "doctor-sheet-context__patient" },   // CS-07: this part stays on screen while the report scrolls
      h("strong", {}, icon("user-round"), encounter.patient.display_name),
      h("span", { text: `Data di nascita: ${birthDay(encounter.patient.date_of_birth)}${age !== null ? ` · ${age} anni` : ""}` })),
    h("dl", {}, ...[
      ["heart-pulse", "Prestazione", encounter.appointment.service_name],
      ["calendar-days", "Data e ora", doctorDate(encounter.appointment.starts_at, { dateStyle: "medium", timeStyle: "short" })],
      ["map-pin", "Sede", encounter.location?.name],
      [stateIcon, "Stato dell’accesso", state],
    ].filter(([, , value]) => value).map(fact)));
}
// Who and when: the date is the version's; only the author may finalize or correct a report (reports/service.py `authorized`),
// so the author of the report list is who did it. Without a name (list not readable) the date stands alone.
function reportReleasedLine(version, author) {
  const verb = { FINAL: "Finalizzato", AMENDED: "Corretto" }[version?.status];
  return verb ? h("p", { text: `${verb}${author ? ` da ${author}` : ""} il ${doctorDate(version.provenance?.recorded_at, { dateStyle: "medium", timeStyle: "short" })}` }) : null;
}
function doctorReportSheet({ report, encounter, context, author, state, notice = null, label = null }, ...side) {
  const current = report.versions?.at(-1); const sections = reportBodySections(current?.body);
  return h("div", { className: `doctor-report-page doctor-report-page--final doctor-sheet${report.status === "ENTERED_IN_ERROR" ? " doctor-sheet--invalidated" : ""}` },
    backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), context,
    h("div", { className: "doctor-report-final-layout" },
      h("article", { className: "card doctor-card doctor-report-paper", "aria-label": label },
        h("div", { className: "doctor-report-title doctor-report-title--final" },
          h("div", {}, h("h1", { text: reportLabel(report.report_type) }), reportReleasedLine(current, author)),
          h("span", { className: "badge", dataset: { status: report.status }, text: state })),
        notice,
        // Text before the first known heading has no title of its own: none is shown.
        ...sections.map((section) => h("section", { className: "doctor-report-section" }, section.title === "Referto" ? null : h("h2", { text: section.title }),
          ...(section.paragraphs.length ? reportParagraphs(section) : [h("p", { className: "muted", text: "Il referto non contiene testo." })])))),
      h("aside", { className: "doctor-side-stack", "aria-label": "Azioni, versioni e documenti" }, ...side)));
}
const sheetBox = (iconName, title, ...content) => h("section", { className: "card doctor-card" }, h("div", { className: "doctor-card__header" }, h("h2", {}, icon(iconName), h("span", { text: title }))), ...content);

function doctorVersionTimeline(report, { invalidated = false } = {}) {
  const versions = [...(report.versions || [])].reverse();
  return h("ol", { className: "doctor-version-timeline doctor-sheet-versions" }, ...versions.map((version, index) => h("li", { className: index === 0 && !invalidated ? "doctor-version doctor-version--current" : "doctor-version" },
    h("strong", { text: `Versione ${version.version_no}` }), index === 0 && !invalidated ? h("span", { className: "badge", text: "Corrente" }) : null,
    h("span", { text: `${versionKind(version)} · ${doctorDate(version.provenance?.recorded_at, { dateStyle: "medium", timeStyle: "short" })}` }),
    version.provenance?.reason_code ? h("span", { text: `Motivo: ${reasonLabel(version.provenance.reason_code)}` }) : null)));
}
const versionKind = (version) => (version.status === "AMENDED" ? "Correzione" : version.status === "FINAL" ? "Finale" : "Bozza");
// «Storico versioni» beside the correction form.
function doctorVersionHistory(report) {
  const versions = [...(report.versions || [])].reverse();
  return h("div", { className:"doctor-version-timeline" }, ...versions.map((version, index) => h("article", { className:index===0?"doctor-version doctor-version--current":"doctor-version" }, h("span", { className:"doctor-version__number", text:`v${version.version_no}` }), h("span", { className:"doctor-version__dot" }), h("div", {}, h("strong", { text:versionKind(version) }), index===0 ? h("span", { className:"badge badge--success", text:"Corrente" }) : null, h("span", { text:doctorDate(version.provenance?.recorded_at, { dateStyle:"medium", timeStyle:"short" }) }), version.provenance?.reason_code ? h("small", { text:`Motivo: ${reasonLabel(version.provenance.reason_code)}` }) : null))));
}

function doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload, refreshContext = async () => encounter, onAccessLost = () => {} }) {
  const current = report.versions?.at(-1);
  const savedAt = (version) => `Ultimo salvataggio: ${doctorDate(version?.provenance?.recorded_at, { timeStyle: "short" })}`;
  const area = h("textarea", { name: "body", required: true, text: current?.body || "" });
  const count = h("span"); const savedLine = h("span", { text: savedAt(current) }); const contextLine = h("span", { text: savedAt(current) });
  const status = h("p", { id: "doctor-draft-status", className: "doctor-draft-status" });
  const form = h("form", { className: "doctor-report-editor" },
    h("label", { className: "doctor-report-editor__label" }, "Testo del referto", area), status,
    h("div", { className: "doctor-report-editor__meta" }, count, savedLine));
  const stateBadge = h("span", { className: "badge badge--warning" }, icon("pencil"), "Bozza");
  const actionNote = h("small");   // next to the buttons: why one is not available, otherwise the standing warning
  form.addEventListener("submit", (event) => event.preventDefault());
  // R01-A (DR-DRAFT-WINDOW): the editor node is never rebuilt after a save. Confirmed content, sent snapshot and current
  // text are kept apart in createDraftSession; text typed while a request is in flight stays and reads as not saved.
  const text = () => area.value;
  const draft = createDraftSession({ body: text(), version: report.version, etag });
  let saved = false; let reading = 0;
  setLeaveGuard(() => form.isConnected && (draft.dirty(text()) || !["idle", "locked"].includes(draft.phase())));
  const saveLabel = h("span", { text: "Salva bozza" });
  const save = h("button", { className: "button button--secondary", type: "button", "aria-describedby": status.id }, saveLabel);
  const finalize = h("button", { className: "button", type: "button", "aria-describedby": status.id }, icon("circle-check-big"), h("span", { text: "Finalizza referto" }));
  // The announcement is delayed: it is dropped if the page has changed meanwhile.
  const announce = (message) => { if (form.isConnected) announceStatus(document.querySelector("#route-status"), message,
    { schedule: (write, delay) => setTimeout(() => { if (form.isConnected) write(); }, delay) }); };
  // Under an open dialog the page is inert: what appeared meanwhile is said when the dialog closes, if it is still there.
  const tell = (box, message) => whenNoModal(() => { if (box.isConnected) announce(message); });
  const render = () => {
    const phase = draft.phase(); const kind = draft.pendingKind();
    // aria-disabled (not disabled): the button that was used keeps the focus; submit() refuses anything not allowed.
    save.setAttribute("aria-disabled", String(!draft.canSave()));
    if (phase === "saving") save.setAttribute("aria-busy", "true"); else save.removeAttribute("aria-busy");
    saveLabel.textContent = phase === "saving" ? "Salvataggio…" : "Salva bozza";
    finalize.setAttribute("aria-disabled", String(!draft.canFinalize(text())));
    const refresh = form.querySelector(":scope > .doctor-draft-refresh button"); if (refresh) refresh.disabled = phase !== "idle";
    area.readOnly = phase === "finalizing" || phase === "locked" || (phase === "uncertain" && kind === "finalize");
    count.textContent = `Caratteri: ${text().length.toLocaleString("it-IT")} di ${REPORT_BODY_LIMIT_TEXT}`;
    if (phase === "locked") stateBadge.replaceChildren("Non modificabile");   // R01-BL-11
    status.textContent = draftStatusText({ phase, kind, dirty: draft.dirty(text()), editedSinceSent: draft.editedSinceSent(text()), saved, blank: text().trim() === "" });
    actionNote.textContent = draft.canFinalize(text()) ? "Dopo la finalizzazione il contenuto non potrà essere modificato direttamente." : status.textContent;
  };
  area.addEventListener("input", render);
  const clearNotices = () => form.querySelectorAll(":scope > .alert, :scope > .doctor-draft-compare").forEach((node) => node.remove());
  // An alert takes the focus unless the Doctor is typing: then the caret stays and the message is announced.
  const notice = ({ message, detail = null, tone = "warning", action = null, run = null, focus = document.activeElement !== area }) => {
    const box = alertBox(message, tone); box.tabIndex = -1;
    if (detail) box.lastElementChild.append(h("p", { text: detail }));
    if (action) box.lastElementChild.append(h("button", { className: "button button--secondary", type: "button", text: action, onClick: run }));
    if (!focus) box.removeAttribute("role");   // said once, by #route-status
    clearNotices(); form.prepend(box); if (focus) focusSafely(box); else tell(box, [message, detail].filter(Boolean).join(" "));
  };
  const serverState = ({ payload, headers }) => {
    const version = payload.data.versions?.at(-1);
    // The textarea normalises line endings: the server text is compared in the same form.
    return { status: payload.data.status, version: payload.data.version, body: (version?.body || "").replace(/\r\n?/g, "\n"), etag: headers.get("ETag"), current: version };
  };
  // 404, or 403 for a reason other than the request itself: the clinical content is not kept on screen.
  const accessLost = lostAccess;
  const lost = (last = null) => onAccessLost({ unsaved: draft.dirty(text()), last });
  const conflictNotice = (message, focus) => notice({ message, focus, tone: "danger",
    detail: "Il tuo testo resta nell’editor e non ha sostituito nulla. Confronta le due versioni prima di salvare.",
    action: "Confronta con la versione salvata", run: verify });
  const uncertainNotice = (message, detail) => notice({ message, detail, action: "Verifica l’esito", run: verify });
  // What is known of the last text sent when the editor is closed: "unsent" (refused or never sent), "uncertain", "saved".
  const CLOSED_OUTCOME = { unsent: "Le modifiche non salvate non sono state registrate.", uncertain: "Non è possibile stabilire se il testo inviato con l’ultimo salvataggio è stato registrato.",
    saved: "L’ultimo salvataggio inviato è stato registrato.", "saved-edited": "L’ultimo salvataggio inviato è stato registrato. Le modifiche successive non sono state registrate." };
  let closedMessage = "Il referto non è più una bozza modificabile.";
  const closedNotice = (message, focus, outcome = "unsent") => notice({ message, focus,
    detail: `${CLOSED_OUTCOME[outcome]} Copia il testo se ti serve: aprendo la versione corrente non sarà più visibile.`,
    action: "Apri la versione corrente", run: () => refreshAfterWrite(reload, "Versione corrente caricata.") });
  const closed = async (message, { focus, uncertain = false } = {}) => {
    draft.lock(); closedMessage = message; render();
    if (draft.dirty(text())) { closedNotice(message, focus, uncertain ? "uncertain" : "unsent"); return; }
    await refreshAfterWrite(reload, message);
  };
  // The text is read-only after a finalize, so nothing is lost; but the final report may hold another text: the current
  // version is opened and the warning stays visible on top of it, not only announced.
  const closedByAnother = async () => {
    const page = currentPageRegion(); draft.lock(); render();
    let ok; try { ok = (await reload()) !== false; } catch { ok = false; }
    showOutcomeOnTop({ kind: "refresh-failed", message: "Il referto non è più una bozza, ma non è confermato che la tua finalizzazione sia stata eseguita.",
      detail: ok ? "Potrebbe contenere un testo diverso dal tuo: controlla la versione corrente." : "L’aggiornamento della pagina non è riuscito: ricaricala e controlla la versione corrente." }, page);
  };
  const compare = (server) => {
    const choose = (body, message) => { if (body !== null) area.value = body; draft.adopt(server); clearNotices(); render(); focusSafely(area); whenNoModal(() => announce(message)); };
    if (server.body === text()) { choose(null, "La versione salvata contiene già questo testo."); return; }
    const heading = h("h2", { tabindex: "-1", text: "Versione salvata sul server" });
    clearNotices();
    form.prepend(h("section", { className: "doctor-draft-compare", "aria-label": "Confronto con la versione salvata" }, heading,
      h("p", { text: "Il tuo testo è nell’editor qui sotto, non ancora salvato. Nessuna delle due versioni viene scelta da sola." }),
      h("div", { className: "doctor-draft-compare__text", role: "group", tabindex: "0", "aria-label": "Testo salvato sul server", text: server.body }),
      h("div", { className: "doctor-draft-compare__actions" },
        h("button", { className: "button button--secondary", type: "button", text: "Continua con il mio testo",
          onClick: () => choose(null, "Il tuo testo è nell’editor e non è ancora salvato: salvandolo sostituirai la versione salvata.") }),
        h("button", { className: "button button--secondary", type: "button", text: "Usa la versione salvata",
          onClick: () => choose(server.body, "La versione salvata ha sostituito il testo dell’editor.") }))));
    render();
    if (document.activeElement !== area) focusSafely(heading); else announce("Versione salvata diversa dalla tua. Confronta le due versioni sopra l’editor.");
  };
  // Explicit only: after an uncertain outcome, a conflict or a refusal for state (409) the page reads the report once and
  // says what it found. A newer command or re-read cancels it and gives its button back.
  async function verify() {
    const run = ++reading; const kind = draft.pendingKind(); const phase = draft.phase(); const wasUncertain = phase === "uncertain"; let server;
    const buttons = [...form.querySelectorAll(":scope > .alert button")];
    buttons.forEach((button) => setBusy(button, true, "Verifica in corso…"));
    const cancelled = () => { if (run === reading && form.isConnected) return false; buttons.forEach((button) => setBusy(button, false)); return true; };
    try { server = serverState(await api.getReport(report.public_id)); } catch (error) {
      if (cancelled()) return;
      if (accessLost(error)) { lost(wasUncertain ? `${kind}-uncertain` : null); return; }
      notice({ message: "La verifica non è riuscita: lo stato del referto non è noto.", detail: "Il testo resta nell’editor. Riprova la verifica: nessun dato è stato inviato di nuovo.",
        action: wasUncertain ? "Verifica l’esito" : phase === "conflict" ? "Confronta con la versione salvata" : "Verifica lo stato", run: verify });
      return;
    }
    if (cancelled()) return;
    const found = draft.reconcile(server);
    if (found === "finalized") { await refreshAfterWrite(reload, "Referto finalizzato."); return; }
    if (found === "closed" && wasUncertain && kind === "finalize") { await closedByAnother(); return; }
    if (found === "closed") { await closed("Il referto non è più una bozza.", { uncertain: wasUncertain && kind === "save" }); return; }
    if (found === "changed") { compare(server); return; }
    if (found === "saved") { saved = true; clearNotices(); render(); if (document.activeElement !== area) focusSafely(save); announceSaved(); await refreshPage(); return; }
    render();
    if (found === "unchanged") {
      notice(!wasUncertain ? { message: "Il referto salvato non è cambiato, ma lo stato dell’accesso non consente questa operazione.", detail: "Il testo resta nell’editor." }
        : kind === "finalize" ? { message: "La finalizzazione non risulta eseguita: il referto è ancora una bozza.", detail: "Puoi ripeterla." }
        : { message: "Il salvataggio non risulta registrato.", detail: "Il testo resta nell’editor: salva di nuovo la bozza." });
    } else uncertainNotice("La verifica non è riuscita: la risposta ricevuta non è aggiornata.", "Riprova tra qualche istante.");
  }
  const failed = (error, sent, action) => {
    if (!form.isConnected) return;
    if (accessLost(error)) { lost(action === "finalize" ? "finalize-refused" : null); return; }
    announce("");
    const outcome = Number(error?.status) === 403
      ? { kind: "invalid", message: `${action === "finalize" ? "Finalizzazione non eseguita" : "Bozza non salvata"}: la pagina non è più abilitata a inviare modifiche.`, detail: "Il testo resta nell’editor. Copialo prima di ricaricare la pagina." }
      : reportMutationFailure(error, action);
    // The editor was closed while the request was in flight: it stays closed, and only what is known of the text changes.
    if (draft.phase() === "locked") {
      if (!["uncertain", "confirmed"].includes(outcome.kind) && draft.dirty(text())) closedNotice(closedMessage);
      return;
    }
    if (["uncertain", "confirmed"].includes(outcome.kind)) {
      draft.uncertain(sent); render();
      uncertainNotice(outcome.kind === "confirmed" ? "Operazione ricevuta dal server, ma la risposta non è leggibile." : outcome.message, "Il testo resta nell’editor. Verifica l’esito: nulla viene inviato di nuovo da solo.");
    } else if (outcome.kind === "stale") { draft.conflict(sent); render(); conflictNotice(outcome.message); }
    else {
      // 409: the server refused for the state of the report or of the access; nothing says that another version exists.
      draft.refuse(sent); render();
      notice({ message: outcome.message, tone: "danger", ...(outcome.kind === "conflict"
        ? { detail: "Nulla è stato modificato e il testo resta nell’editor. Verifica lo stato aggiornato.", action: "Verifica lo stato", run: verify } : { detail: outcome.detail }) });
    }
  };
  const announceSaved = () => announce(draft.dirty(text()) ? "Bozza salvata. Le modifiche successive non sono ancora salvate." : "Bozza salvata.");
  const STALE = "Bozza salvata, ma il resto della pagina non si è aggiornato.";
  const staleNotice = () => {
    const box = alertBox(STALE, "warning"); box.removeAttribute("role");
    form.append(h("div", { className: "doctor-draft-refresh" }, box,
      h("button", { className: "button button--secondary", type: "button", text: "Aggiorna i dati della pagina", onClick: refreshPage })));
    return box;
  };
  /** After a confirmed save: save time, versions and safety context are read again; the editor is not touched. */
  async function refreshPage() {
    if (draft.phase() !== "idle") return;
    const run = ++reading; const live = () => run === reading && form.isConnected;
    const [read, context] = await Promise.allSettled([api.getReport(report.public_id), refreshContext(live)]);
    if (!live()) return;   // a newer command took over: an earlier "not refreshed" notice stays, because it is still true
    form.querySelector(":scope > .doctor-draft-refresh")?.remove();
    const errors = [read, context].filter((item) => item.status === "rejected").map((item) => item.reason);
    if (errors.some(accessLost)) { lost("saved"); return; }
    if (context.status === "fulfilled" && context.value?.status === "ENTERED_IN_ERROR") { await closed("L’accesso clinico è stato invalidato: la bozza non è più modificabile.", { focus: false }); return; }
    if (read.status === "fulfilled") {
      const server = serverState(read.value); const seen = draft.observe(server);
      if (seen === "closed") { await closed("Il referto non è più una bozza.", { focus: false }); return; }
      if (seen === "changed") {   // the safety context may be old as well: it is said once, and its notice outlives the conflict
        if (errors.length) staleNotice();
        render(); conflictNotice(`Il referto è stato modificato in un’altra sessione.${errors.length ? " Anche il resto della pagina non si è aggiornato." : ""}`, false); return;
      }
      if (seen === "current") savedLine.textContent = contextLine.textContent = savedAt(server.current);
    }
    if (errors.length) tell(staleNotice(), STALE);
  }
  const submit = async () => {
    const sent = draft.begin("save", text()); if (!sent) return;
    reading += 1;  // any re-read still running belongs to the previous version
    clearNotices(); render(); announce("Salvataggio della bozza in corso…");
    let result;
    try {
      result = await whileWriting(() => api.changeReport(report.public_id, "draft", { body: sent.snapshot }, sent.etag));
      if (!result?.payload?.data?.version || !result.headers?.get("ETag")) throw Object.assign(new Error("unreadable"), { status: 200 });
    } catch (error) { failed(error, sent, "draft"); return; }
    if (!form.isConnected) return;
    if (!draft.confirm(sent, { version: result.payload.data.version, etag: result.headers.get("ETag") })) {
      closedNotice(closedMessage, undefined, text() === sent.snapshot ? "saved" : "saved-edited"); return;   // closed while saving
    }
    saved = true; render(); announceSaved();
    await refreshPage();
  };
  save.onclick = submit;
  // C05 D-C05-04 (user decision): finalization is irreversible and notifies the patient, so it is confirmed explicitly.
  const runFinalize = async () => {
    const sent = draft.begin("finalize", text());
    if (!sent && draft.phase() === "conflict") { conflictNotice("Referto non finalizzato: è stato modificato in un’altra sessione."); return; }
    if (!sent && draft.phase() === "locked") { closedNotice("Referto non finalizzato: non è più una bozza modificabile."); return; }
    if (!sent) { notice({ message: "Referto non finalizzato: ci sono modifiche non salvate o un’operazione in corso.", detail: "Salva la bozza, poi finalizza.", tone: "danger" }); return; }
    reading += 1; clearNotices(); render();
    try { await whileWriting(() => api.changeReport(report.public_id, "finalize", {}, sent.etag)); } catch (error) { failed(error, sent, "finalize"); return; }
    if (!form.isConnected) return;
    draft.lock(); render();
    refreshAfterWrite(reload, "Referto finalizzato.");
  };
  finalize.onclick = () => { if (!draft.canFinalize(text())) return; confirmationDialog({ title: "Finalizzare il referto?", message: "Dopo la finalizzazione il testo non può essere modificato: eventuali correzioni creeranno una nuova versione. Il referto diventa disponibile al paziente.", contextRows: [["Paziente", encounter.patient.display_name], ["Referto", reportLabel(report.report_type)]], confirmLabel: "Finalizza", onConfirm: runFinalize }); };
  render();
  // An attachment refused because the report was invalidated closes the editor like any other discovery: text is not dropped.
  const onSourceInvalidated = () => closed("Il referto è stato invalidato: la bozza non è più modificabile.", { uncertain: ["saving", "uncertain"].includes(draft.phase()) });
  const docs=reportDocumentRows(api,report,{ onSourceInvalidated });
  // C05 CS-06: an upload refreshes the attachment list only; the editor and its unsaved text stay untouched.
  const attachmentsBody=h("div",{className:"doctor-attachments"}, docs.documents.length ? docs.list : h("p", { className:"muted", text:"Nessun allegato." }));
  const refreshAttachments=async()=>{ const fresh=(await api.getReport(report.public_id)).payload.data; const next=reportDocumentRows(api,fresh,{ onSourceInvalidated }); attachmentsBody.replaceChildren(next.documents.length ? next.list : h("p", { className:"muted", text:"Nessun allegato." })); }; const versions=h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")), report.versions?.some(v=>["FINAL","AMENDED"].includes(v.status)) ? doctorVersionTimeline(report) : emptyState("Nessuna versione finalizzata", "Le versioni del referto appariranno qui dopo la finalizzazione."));
  return h("div", { className:"doctor-report-page doctor-report-page--draft" }, h("div", { className:"doctor-report-title-row" }, h("div", {}, backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), h("div", { className:"doctor-report-title" }, h("h1", { text:"Referto" }), stateBadge)), h("div")), h("section", { className:"doctor-report-context" }, h("div", {}, h("strong", { text:reportLabel(report.report_type) }), contextLine), h("div", {}, icon("file-text"), h("span", { text:"Stai modificando il referto di questa visita. Completa le informazioni e finalizza il referto." }))), h("div", { className:"doctor-report-layout" }, h("section", { className:"card doctor-card" }, form), h("aside", { className:"doctor-side-stack" }, h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("external-link"), "Allegati")), attachmentsBody, doctorUploadForm(api,current,refreshAttachments)), versions)), h("div", { className:"doctor-sticky-actions" }, save, finalize, actionNote));
}

// FE-40 / ADR-037: an invalidated report stays in the history for authorized staff, clearly marked as invalid,
// with no amendment or upload actions.
function doctorInvalidatedReport({ api, report, encounter, context = null, author = null }) {
  const docs = reportDocumentRows(api, report, { acknowledgeInvalidated: true });
  return doctorReportSheet({ report, encounter, context, author, state: "Invalidato", label: "Contenuto del referto invalidato",
    notice: alertBox("Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche.", "danger") },
    sheetBox("clock", "Versioni", doctorVersionTimeline(report, { invalidated: true }),
      h("p", { className: "doctor-sheet-hint", text: "Nessuna correzione o caricamento di documenti è possibile su un referto invalidato." })),
    sheetBox("file-text", "Allegati storici di un documento invalidato",
      docs.documents.length ? h("p", { className: "doctor-sheet-hint", text: "Conservati nello storico: appartengono a un documento invalidato e non devono essere utilizzati per assumere decisioni cliniche." }) : null,
      docs.documents.length ? docs.list : h("p", { className: "muted", text: "Nessun documento." })));
}

// ADR-037 (C01.2 final): an invalidated report stays in history; when the encounter still allows reporting, the
// responsible doctor can write a new report with its own identity (same encounter, next sequence).
function doctorInvalidatedReportWithNew({ api, report, encounter, author, setLeaveGuard, navigate, onAccessLost }) {
  const writable = ["IN_PROGRESS", "COMPLETED"].includes(encounter.status);
  return h("div", { className: "doctor-content-stack" },
    doctorInvalidatedReport({ api, report, encounter, author }),
    writable ? doctorNewReportDraft({ api, encounter, setLeaveGuard, navigate, onAccessLost }) : alertBox("L'accesso clinico non consente nuovi referti.", "info"));
}

function doctorFinalReport({ api, report, encounter, etag, reload, context = null, author = null }) {
  const current=report.versions?.at(-1); const docs=reportDocumentRows(api,report,{ onSourceInvalidated: reload });
  // C05 FE-42 (ADR-037): a released report registered by mistake is invalidated (never deleted) with a closed-list reason.
  const invalidate = h("button", { className:"button button--secondary button--block doctor-invalidate-action", type:"button",
    onClick: () => reasonDialog({
      title: "Invalidare il referto?",
      message: "Il referto resta nello storico con l’avvertenza «Documento invalidato» e non sarà più presentato come valido, né al personale né al paziente.",
      contextRows: [["Paziente", encounter.patient.display_name], ["Referto", reportLabel(report.report_type)], ["Versione corrente", `v${current?.version_no}`]],
      reasons: ENCOUNTER_INVALIDATION_REASONS, confirmLabel: "Invalida referto", danger: true,
      errorMessage: (error) => dialogOutcome(reportMutationFailure(error, "entered-in-error")),
      onConfirm: async (reason) => { await whileWriting(() => api.changeReport(report.public_id, "entered-in-error", { reason_code: reason }, etag)); refreshAfterWrite(reload, "Referto invalidato."); },
    }) }, icon("triangle-alert"), h("span", { text: "Invalida referto" }));
  return doctorReportSheet({ report, encounter, context, author, state: report.status === "AMENDED" ? "Corretto" : "Finale" },
    h("div", { className: "doctor-sheet-action" }, link(`/app/doctor/reports/${report.public_id}/amend`, "Crea correzione", "pencil", "button button--block"),
      h("p", { className: "doctor-sheet-hint", text: "Crea una nuova versione. Le precedenti restano conservate." })),
    sheetBox("clock", "Versioni", doctorVersionTimeline(report)),
    sheetBox("file-text", "Documenti", docs.documents.length ? docs.list : h("p", { className: "muted", text: "Nessun documento." }), doctorUploadForm(api, current, reload)),
    h("div", { className: "doctor-sheet-danger" }, invalidate));
}

// C05 CS-11 (state-machines.md:96, ADR-037 §2): the draft of an invalidated access is kept, readable and not editable.
function doctorLockedDraft({ report, encounter }) {
  const sections = reportBodySections(report.versions?.at(-1)?.body);
  return h("div", { className: "doctor-report-page doctor-report-page--final" },
    backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"),
    h("div", { className: "doctor-report-title doctor-report-title--final" },
      h("div", {}, h("h1", { text: reportLabel(report.report_type) }), h("p", { text: "Bozza di un accesso invalidato" })), statusBadge("ENTERED_IN_ERROR")),
    alertBox("Bozza conservata nello storico e non modificabile: l’accesso clinico è stato invalidato. Non deve essere utilizzata per decisioni cliniche.", "warning"),
    h("article", { className: "card doctor-card doctor-report-paper", "aria-label": "Contenuto della bozza conservata" },
      ...sections.map((section) => h("section", { className: "doctor-report-section" }, h("h2", { text: section.title }), ...reportParagraphs(section)))));
}

// C05 FE-48: only a released (FINAL or AMENDED) report can receive an amendment.
function doctorAmendRefused({ report }) {
  return h("div", { className: "doctor-report-page" },
    backLink(`/app/doctor/reports/${report.public_id}`, reportLabel(report.report_type)),
    h("header", { className: "doctor-section-heading" }, h("div", {}, h("h1", { text: "Crea correzione" }))),
    alertBox("Solo un referto finalizzato può essere corretto. Apri il referto per vederne lo stato attuale.", "info"));
}

function doctorAmendReport({ api, report, encounter, etag, setLeaveGuard, navigate, onAccessLost = () => {} }) {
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
      // C05 D-C05-01 / D-20: closed list (server 422 for any other code).
      h("select", { name: "reason_code", required: true }, h("option", { value: "", text: "Seleziona il motivo" }),
        ...REPORT_AMENDMENT_REASONS.map(({ code, label }) => h("option", { value: code, text: label })))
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
    // R01-A: the page leaves the form after the create, so nothing may be typed while it is in flight.
    const lock = (locked) => { form.elements.body.readOnly = locked; form.elements.reason_code.disabled = locked; };
    const sent = { reason_code: form.elements.reason_code.value, body: form.elements.body.value };
    lock(true);
    try {
      await whileWriting(() => state.run(async () => {
        await api.changeReport(report.public_id, "amendments", { ...sent, base_version: current.version_no }, etag);
        state.saved(JSON.stringify([sent.reason_code, sent.body]));
      }));
      navigate(`/app/doctor/reports/${report.public_id}`);
    } catch (error) {
      // C05.2 §9: a refusal is explained with the verified current state (re-read; nothing is claimed if unreadable).
      if (lostAccess(error) && form.isConnected) { state.saved(); onAccessLost({ unsaved: true }); return; }
      let outcome = reportMutationFailure(error, "amendments");
      if (outcome.kind === "conflict") { let fresh = null; try { fresh = (await api.getReport(report.public_id)).payload.data; } catch { fresh = null; } outcome = amendmentOutcome(outcome, fresh, current.version_no); }
      replaceAlert(form, failureAlert(outcome, { onReload: () => navigate(`/app/doctor/reports/${report.public_id}`) }));
    } finally {
      setBusy(submit, false); lock(false);
    }
  };

  const history = h("section", { className: "card doctor-card" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("clock"), "Storico versioni")),
    doctorVersionHistory(report)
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
export function doctorReportDetailPage({ api, session = null, id, amendment = false, setLeaveGuard = () => {}, holdLeave: hold = () => () => {}, navigate = (path) => location.assign(path) }) {
  holdLeave = hold; activePrincipal = () => session?.principal?.public_id ?? null;  // C05.2 EXT-C051-01
  const node = main("doctor-report-detail-page");
  const body = h("div", {}, loadingState("Caricamento referto…"));
  node.append(body);
  const load = async () => {
    try {
      const result = await api.getReport(id);
      const report = result.payload.data;
      const kind = reportViewKind(report);
      const released = ["FINAL", "AMENDED"].includes(report.status);
      const sheet = kind === "invalidated" || (released && !amendment);   // C11 mockup 03: read-only sheet with its own patient header
      // The detail has no author; the list has it. Its failure never blocks the report: the name is left out.
      const authorOf = async () => (await api.listReports(1, 25, report.encounter_public_id)).payload.items.find((row) => row.public_id === report.public_id)?.author?.display_name;
      const [encounter, author] = await Promise.all([api.getEncounter(report.encounter_public_id).then((found) => found.payload.data), sheet ? authorOf().catch(() => null) : null]);
      const etag = result.headers.get("ETag");
      const locked = kind === "draft" && encounter.status === "ENTERED_IN_ERROR";
      const editing = kind !== "invalidated" && !locked && ((amendment && released) || kind === "draft");
      const warningDossier = editing ? await api.getDossier(encounter.patient.public_id) : null;
      const contextNodes = ({ encounter, warningDossier }) => [
        doctorSafetyBanner(encounter, { reportFinalized: released }),
        ...[warningDossier ? doctorAllergyWarning(warningDossier) : null].filter(Boolean),
        clinicalPatientContext(encounter.patient, hasConfirmedAllergy(warningDossier)),
      ];
      let context = sheet ? [] : contextNodes({ encounter, warningDossier });
      const onAccessLost = (detail) => showAccessLost(body, detail);
      // R01-A: after a draft save the safety context is read again and replaced around the editor, which stays as it is.
      const refreshContext = async (live) => {
        const fresh = (await api.getEncounter(report.encounter_public_id)).payload.data; const dossier = await api.getDossier(fresh.patient.public_id);
        if (!live()) return fresh;
        const next = contextNodes({ encounter: fresh, warningDossier: dossier }); context[0].before(...next); context.forEach((node) => node.remove()); context = next;
        return fresh;
      };
      const view = kind === "invalidated"
        ? doctorInvalidatedReport({ api, report, encounter, author, context: doctorReportContext(encounter) })
        : amendment
        ? (released ? doctorAmendReport({ api, report, encounter, etag, setLeaveGuard, navigate, onAccessLost }) : doctorAmendRefused({ report }))
        : kind === "draft"
          ? (locked ? doctorLockedDraft({ report, encounter }) : doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload: load, refreshContext, onAccessLost }))
          : doctorFinalReport({ api, report, encounter, etag, reload: load, author, context: doctorReportContext(encounter) });
      body.replaceChildren(...context, view);
      return true;  // C05.2 EXT-C051-02
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
      return false;
    }
  };
  load(); return node;
}

export function doctorReportsPage({ api }) {
  const node = main("doctor-reports-page");
  const body = h("div", {}, loadingState("Caricamento referti…"));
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
        section.append(h("div", { className: "doctor-report-list" }, ...data.items.map((row) => {
          const who = reportListIdentity(row);  // C05.1 CS-10 / L2-BL-01: patient, author and version per row
          const open = link("/app/doctor/reports/" + row.public_id, "Apri");
          open.setAttribute("aria-label", `Apri referto di ${who.patient}`);
          return h("article", { className: "doctor-report-list-row" },
            h("div", {}, h("strong", { text: who.patient }),
              h("span", { text: [reportLabel(row.report_type), who.version].filter(Boolean).join(" · ") }),
              h("span", { text: [doctorDate(row.created_at, { dateStyle: "medium", timeStyle: "short" }), who.author].filter(Boolean).join(" · ") }),
              who.birthDate ? h("small", { text: `Data di nascita: ${birthDay(who.birthDate)}` }) : null),
            statusBadge(row.status),
            open
          );
        })));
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
