import { formatClinicalDecimal } from "./clinical-values.mjs";
import { icon } from "./icons.mjs";
import { alertBox, backLink, confirmationDialog, emptyState, formatDate, h, loadingState, mountDialog, pagination, serviceError, setBusy, statusBadge, validationSummary } from "./components.mjs";
import { collectAllPages, normalizePage } from "./pagination-state.mjs";
import { reportEditState } from "./report-edit-state.mjs";
import { nurseAssignmentPanel } from "./doctor-nurse-assignments.mjs";
import { clinicalPatientContext } from "./clinical-patient-context.mjs";
import { allergyAlerts, allergyOverview, allergyTier, isCurrentAssertion, allergyStatementText, assertionStatusCode, isSourceInvalidated, historicalValueProvenance, lastValidHistoricalValue, missingCurrentValues, missingValueNotice, summaryObservations, observationStatusCode, preferredReport, reportLabel, reportViewKind } from "./clinical-projections.mjs";
import { ENCOUNTER_INVALIDATION_REASONS, OBSERVATION_CORRECTION_REASONS, amendmentOutcome, REPORT_AMENDMENT_REASONS, accessesQuery, allergyCodeRequired, announceStatus, assertionFailure, createServerOperation, dialogOutcome, performWrite, serverOperationNotice, refreshFailed, replayNotice, doctorNextAccess, encounterCommandFailure, outcomeText, reasonLabel, recordMutationFailure, reportBodySections, reportMutationFailure, reportListIdentity, reportStatusLabel, todayWorklistQuery, worklistWhen } from "./doctor-logic.mjs";
// C05.1: the Start/Complete classifier moved to doctor-logic (pure, with the EXT-C05-01 taxonomy); re-exported for callers.
export { encounterCommandFailure };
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
function settleAfterWrite(message, target = null) {
  whenNoModal(() => {
    // C05 review RV-4: when the reload rendered an error state without a heading, focus the main region instead of <body>.
    const heading = target?.isConnected ? target : document.querySelector("#main-content h1") || document.querySelector("#main-content");
    if (heading) { if (!heading.hasAttribute("tabindex")) heading.tabIndex = -1; heading.focus(); }
    // C05 review RV-5 / C05.1: clear first and write in a later task, so a repeated identical message is re-announced.
    const status = document.querySelector("#route-status"); announceStatus(status, message);
  });
}
/** C05.2 EXT-C051-02: a write confirmed by the server whose page refresh failed. The page may now show a service error;
 * the outcome is put on top of the main region, focused and announced, and says not to repeat the operation. */
function showRefreshFailed(outcome) {
  whenNoModal(() => {
    const region = document.querySelector("#main-content"); const box = failureAlert(outcome);
    box.classList.add("doctor-refresh-failed");
    if (region) { region.querySelector(".doctor-refresh-failed")?.remove(); region.prepend(box); box.focus(); }
    announceStatus(document.querySelector("#route-status"), outcomeText(outcome));
  });
}
/** C05.2 EXT-C051-02: refresh after a confirmed write without keys (If-Match commands). A refresh error is never a write error. */
async function refreshAfterWrite(refresh, written, target = null) {
  let ok; try { ok = (await refresh()) !== false; } catch { ok = false; }
  if (ok) settleAfterWrite(written, typeof target === "function" ? target() : target); else showRefreshFailed(refreshFailed(written));
  return ok;
}
/** C05.2 EXT-C051-01: the signed-in principal of the current Doctor page; operation keys are bound to it (memory only). */
let activePrincipal = () => null;
/** C05.2: outcome of a keyed create (FE-50) once `performWrite` has settled. */
function showKeyedOutcome(form, out, written) {
  if (!out.outcome) { settleAfterWrite(replayNotice(out.result, written)); return; }
  if (out.outcome.kind === "refresh-failed") { showRefreshFailed(out.outcome); return; }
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
    h("div", { className: "doctor-safety__patient" }, h("span", { className: "doctor-avatar doctor-avatar--large", text: initials(encounter.patient.display_name) }), h("div", {}, h("strong", { text: encounter.patient.display_name.toUpperCase() }), h("span", { text: `Data di nascita: ${doctorDate(encounter.patient.date_of_birth, { dateStyle: "short" })}${age !== null ? `  ·  ${age} anni` : ""}` }))),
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
    h("td", { role: "cell", dataset: { label: "Paziente" } }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", "aria-hidden": "true", text: initials(person) }), h("div", {}, h("strong", { text: person }), h("span", { text: `${doctorDate(row.patient.date_of_birth, { dateStyle: "short" })}${age !== null ? ` · ${age} anni` : ""}` })))),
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
      if (next) nextCard.append(h("div", { className: "doctor-next__panel" }, h("strong", { className: "doctor-next__time", text: timeOf(next.appointment.starts_at) }), upcoming.late ? h("span", { className: "badge badge--warning doctor-next__late" }, icon("clock"), "In ritardo") : null, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(next.patient.display_name) }), h("div", {}, h("strong", { text: next.patient.display_name }), h("span", { text: `Data di nascita: ${doctorDate(next.patient.date_of_birth, { dateStyle: "short" })}` }))), h("span", {}, icon("heart-pulse"), next.appointment.service_name), h("span", {}, icon("map-pin"), next.location?.name || "Sede"), link(`/app/doctor/encounters/${next.public_id}`, "Apri", null, "button")));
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
  const body = loadingState("Caricamento pazienti assegnati…"); node.append(body);
  const load = async () => {
    try {
      const result = await collectAllPages((page, size) => api.listEncounters(page, size));
      const map = new Map();
      for (const encounter of result.items) if (!map.has(encounter.patient.public_id)) map.set(encounter.patient.public_id, encounter);
      const rows = [...map.values()];
      body.replaceChildren(h("header", { className: "doctor-page-heading" }, h("div", {}, h("h1", { text: "Pazienti assegnati" }), h("p", { text: "Pazienti presenti negli accessi clinici autorizzati." }))), h("section", { className: "card doctor-card" }, rows.length ? h("div", { className: "doctor-patient-list" }, ...rows.map((row) => h("article", { className: "doctor-patient-row" }, h("div", { className: "doctor-person-cell" }, h("span", { className: "doctor-avatar", text: initials(row.patient.display_name) }), h("div", {}, h("strong", { text: row.patient.display_name }), h("span", { text: `Data di nascita: ${doctorDate(row.patient.date_of_birth, { dateStyle: "short" })}` }))), h("span", { text: row.appointment.service_name }), link(`/app/doctor/encounters/${row.public_id}`, "Apri accesso")))) : emptyState("Nessun paziente", "Non risultano pazienti negli accessi assegnati.")));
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
      h("dt", { text: "Data di nascita" }), h("dd", { text: doctorDate(encounter.patient.date_of_birth, { dateStyle: "short" }) })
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
  const send = async (options = {}) => {
    const button = form.querySelector('[type="submit"]'); setBusy(button, true); let key = null;
    try {
      const payload = { clinical_code_public_id: select.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null, status: "FINAL" };
      key = await readyOperation(form, ops, send, options); if (!key) return;
      // C05.2 EXT-C051-02: the write and the refresh are separate steps (performWrite).
      const out = await performWrite({ mutate: () => api.createObservation(encounter.public_id, payload, key),
        refresh: () => { form.reset(); return reload(); }, keys: ops, classify: (error) => assertionFailure(error, "observations"), written: "Parametro registrato." });
      showKeyedOutcome(form, out, "Parametro registrato.");
    } finally { ops.release(key); setBusy(button, false); }
  };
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
  form.lastChild.append(h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() }), confirm);
  form.onsubmit = async (event) => {
    event.preventDefault(); if (validationSummary(form)) return; setBusy(confirm, true);
    try {
      await api.correctObservation(row.public_id, { reason_code: form.elements.reason_code.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null }, observationEtag(row));
      dialog.close();
    } catch (error) { replaceAlert(form.firstChild, failureAlert(recordMutationFailure(error, "observation"))); return; }
    finally { setBusy(confirm, false); }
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
      onConfirm: async (reason) => { await api.enterObservationInError(row.public_id, reason, observationEtag(row)); refreshAfterWrite(reload, "Valore invalidato."); },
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
  const send = async (options = {}) => { const button = form.querySelector('[type="submit"]'); setBusy(button, true); let key = null; try { let payload; if (kind === "allergies") payload = { clinical_code_public_id: select.value || null, assertion: form.elements.assertion.value, clinical_status: "ACTIVE", note: form.elements.note.value || null }; else if (kind === "medications") payload = { clinical_code_public_id: select.value, status: "ACTIVE", dosage_text: form.elements.note.value || null }; else payload = { clinical_code_public_id: select.value, status: "ACTIVE", note: form.elements.note.value || null }; key = await readyOperation(form, ops, send, options); if (!key) return; const out = await performWrite({ mutate: () => api.createClinicalAssertion(encounter.public_id, kind, payload, key), refresh: reload, keys: ops, classify: (error) => assertionFailure(error, kind), written: "Voce registrata." }); showKeyedOutcome(form, out, "Voce registrata."); } finally { ops.release(key); setBusy(button, false); } };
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
      h("p", { className: "doctor-dialog-patient", text: `Paziente: ${[patient?.first_name, patient?.last_name].filter(Boolean).join(" ") || "non disponibile"}${patient?.date_of_birth ? `, nato/a il ${doctorDate(patient.date_of_birth)}` : ""}` }),
      ...fields),
    h("div", { className: "dialog__actions" }));
  const dialog = h("dialog", { "aria-label": title }, form);
  const confirm = h("button", { className: "button", type: "submit", text: ACTION_LABELS[action] });
  form.lastChild.append(h("button", { className: "button button--secondary", type: "button", text: "Indietro", onClick: () => dialog.close() }), confirm);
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
    event.preventDefault(); if (validationSummary(form)) return; setBusy(confirm, true);
    const sent = body();
    try {
      await api.assessAssertion(encounter.public_id, kind, row.public_id, ACTION_PATHS[action], sent, assertionEtag(kind, row));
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
    } finally { setBusy(confirm, false); }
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

function doctorNewReportDraft({ api, encounter, setLeaveGuard = () => {}, navigate = (path) => location.assign(path) }) {
  const form = h("form", { className: "card doctor-card doctor-new-report" },
    h("div", { className: "doctor-card__header" }, h("h2", {}, icon("file-text"), "Nuovo referto")),
    h("label", { className: "field" }, "Tipo", h("input", { name: "report_type", required: true, value: "VISIT_REPORT" })),
    h("label", { className: "field doctor-report-editor__label" }, "Testo del referto", h("textarea", { name: "body", required: true, placeholder: "Inserisci anamnesi, esame obiettivo, conclusioni e indicazioni…" })),
    h("p", { className: "doctor-form-note" }, icon("info"), "La creazione salva una bozza. Il referto potrà essere finalizzato solo dopo un salvataggio coerente.")
  );
  const state = reportEditState(() => form.elements.body.value, setLeaveGuard);
  const submit = h("button", { className: "button", type: "submit", text: "Crea bozza" });
  const ops = createServerOperation({ api, operation: "report.create", targetType: "Encounter", targetId: encounter.public_id });  // C05.2-final ADR-049
  form.append(submit);
  const send = async (options = {}) => {
    setBusy(submit, true); let key = null;
    try {
      let result, blocked = false;
      await state.run(async () => {
        const payload = { report_type: form.elements.report_type.value, body: form.elements.body.value };
        key = await readyOperation(form, ops, send, options); if (!key) { blocked = true; return; }
        result = await api.createReport(encounter.public_id, payload, key);
        ops.settle("done");
        state.saved();
      });
      if (blocked) return;
      const id = result?.payload?.data?.public_id;
      if (id) navigate(`/app/doctor/reports/${id}`);
    } catch (error) {
      const outcome = reportMutationFailure(error, "create"); ops.settle(outcome.kind);
      replaceAlert(form, failureAlert(outcome));
    } finally {
      ops.release(key);
      setBusy(submit, false);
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

export function doctorEncounterPage({ api, session = null, id, section = "summary", setLeaveGuard = () => {}, navigate = (path) => location.assign(path), signal }) {
  activePrincipal = () => session?.principal?.public_id ?? null;  // C05.2 EXT-C051-01: keys bound to the signed-in account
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
            if (isCompletable) await api.completeEncounter(encounter.public_id, etag);
            else await api.startEncounter(encounter.public_id, etag);
          } catch (error) {
            const failure = encounterCommandFailure(error, { completing: isCompletable });
            stale = failure.kind !== "failed";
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
          errorMessage: (error) => Number(error?.status) === 409 ? "L’accesso non può essere invalidato nel suo stato attuale (ad esempio perché ha un referto finalizzato)." : dialogOutcome(recordMutationFailure(error, "encounter")),
          // RV-CS CS-C05-06: the invalidation revokes this doctor's relationship, so the encounter is no longer readable:
          // confirm the outcome here instead of reloading into «Contenuto non trovato».
          onConfirm: async (reason) => {
            await api.enterEncounterInError(encounter.public_id, reason, etag);
            const heading = h("h1", { tabindex: "-1", text: "Accesso invalidato" });
            body.replaceChildren(h("section", { className: "card doctor-card stack doctor-invalidated-confirmation" }, heading,
              alertBox(`L’accesso di ${encounter.patient.display_name} è stato invalidato. Motivo: ${reasonLabel(reason)}.`, "success"),
              h("p", { text: "I dati restano nello storico, esclusi dalle proiezioni correnti. L’accesso non è più consultabile da questa sezione." }),
              link("/app/doctor/today", "Torna a Oggi", "arrow-left")));
            settleAfterWrite("Accesso invalidato.", heading);
          },
        }) }, icon("triangle-alert"), h("span", { text: "Invalida accesso" })) : null;
      const allergy = doctorAllergyWarning(dossier);
      const toolbar = h("div", { className: "doctor-encounter-toolbar" }, backLink("/app/doctor/today", "Oggi"), invalidate, action);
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
            ? (encounter.status === "ENTERED_IN_ERROR" ? doctorLockedDraft({ report: fullReport, encounter }) : doctorDraftReport({ api, report: fullReport, encounter, etag: reportEtag, setLeaveGuard, reload: load }))
            : kind === "invalidated"
              ? doctorInvalidatedReportWithNew({ api, report: fullReport, encounter, setLeaveGuard, navigate })
              : doctorFinalReport({ api, report: fullReport, encounter, etag: reportEtag, reload: load });
        } else {
          content = doctorNewReportDraft({ api, encounter, setLeaveGuard, navigate });
        }
      }
        else {
          content = doctorSummary({ api, encounter, dossier, report, encounterEtag: etag, reload: load });
          if (["PLANNED", "IN_PROGRESS"].includes(encounter.status)) {
            const assignments = nurseAssignmentPanel(api, encounter.public_id, () => activePrincipal());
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
function doctorUploadForm(api, current, onUploaded) {
  if (!current) return null;
  const form = h("form", { className:"doctor-upload-form" }, h("label", { className:"button button--secondary doctor-file-button" }, icon("plus"), h("span", { text:"Aggiungi documento" }), h("input", { name:"file", type:"file", accept:"application/pdf,image/jpeg,image/png", required:true })), h("input", { name:"category", type:"hidden", value:"REPORT" }));
  const input = form.elements.file;
  // C05.2-final ADR-049: one server operation token per upload (the server fingerprint covers the bytes; memory only).
  const ops = createServerOperation({ api, operation: "document.upload", targetType: "ReportVersion", targetId: current.public_id });
  let uploading = false;
  const send = async (data, options = {}) => {
    const button = form.querySelector(".doctor-file-button");
    uploading = true;
    setBusy(button, true, "Caricamento…");
    const written = "File caricato."; let key = null;
    try {
      key = await readyOperation(form, ops, (next) => send(data, next), options); if (!key) return;
      // RV-CS CS-C05-03 / C05.2 EXT-C051-02: once stored, a failed list refresh never reads as a failed upload.
      const out = await performWrite({ mutate: () => api.uploadDocument(data, key), refresh: async () => { input.value = ""; return onUploaded(); },
        keys: ops, classify: (error) => reportMutationFailure(error, "upload"), written });
      if (!out.outcome) { form.querySelector(":scope > .alert")?.remove(); settleAfterWrite(replayNotice(out.result, written), button); }
      else if (out.outcome.kind === "refresh-failed") replaceAlert(form, failureAlert({ ...out.outcome, message: "File caricato, ma l’elenco degli allegati non si è aggiornato.", detail: "Ricarica la pagina per vederlo: non caricarlo di nuovo." }));
      else replaceAlert(form, failureAlert(out.outcome));
    } finally {
      ops.release(key);
      setBusy(button, false);
      uploading = false;
    }
  };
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

function doctorVersionTimeline(report, { invalidated = false } = {}) {
  const versions = [...(report.versions || [])].reverse();
  return h("div", { className:"doctor-version-timeline" }, ...versions.map((version, index) => h("article", { className:index===0?"doctor-version doctor-version--current":"doctor-version" }, h("span", { className:"doctor-version__number", text:`v${version.version_no}` }), h("span", { className:"doctor-version__dot" }), h("div", {}, h("strong", { text:version.status === "AMENDED" ? "Correzione" : version.status === "FINAL" ? "Finale" : "Bozza" }), index===0 ? (invalidated ? statusBadge("ENTERED_IN_ERROR") : h("span", { className:"badge badge--success", text:"Corrente" })) : null, h("span", { text:doctorDate(version.provenance?.recorded_at, { dateStyle:"medium", timeStyle:"short" }) }), version.provenance?.reason_code ? h("small", { text:`Motivo: ${reasonLabel(version.provenance.reason_code)}` }) : null))));
}

function doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload }) {
  const current = report.versions?.at(-1);
  const form = h("form", { className:"doctor-report-editor" }, h("label", { className:"doctor-report-editor__label" }, "Testo del referto", h("textarea", { name:"body", required:true, text:current?.body || "" })), h("div", { className:"doctor-report-editor__meta" }, h("span", { text:`Caratteri: ${(current?.body || "").length}` }), h("span", { text:`Ultimo salvataggio: ${doctorDate(current?.provenance?.recorded_at, { timeStyle:"short" })}` })));
  const state = reportEditState(()=>form.elements.body.value,setLeaveGuard);
  const save = h("button", { className:"button button--secondary", type:"button", text:"Salva bozza" }); const finalize=h("button", { className:"button", type:"button" }, icon("circle-check-big"), h("span", { text:"Finalizza referto" }));
  form.elements.body.addEventListener("input",()=>{finalize.disabled=state.dirty();form.querySelector('.doctor-report-editor__meta span').textContent=`Caratteri: ${form.elements.body.value.length}`;});
  // C05 D-06/CS-03/CS-04: failures explained by status; the typed text is never discarded; reload only on request.
  const mutate=async(action,payload)=>{const controls=[save,finalize,form.elements.body];controls.forEach(c=>c.disabled=true);try{await state.run(async()=>{await api.changeReport(report.public_id,action,payload,etag);state.saved();});}catch(error){replaceAlert(form,failureAlert(reportMutationFailure(error,action),{onReload:reloadKeepingFocus}));return false;}finally{controls.forEach(c=>{if(c.isConnected)c.disabled=false;});finalize.disabled=state.dirty();}return refresh;};
  // C05.2 EXT-C051-02: the write is confirmed here; the caller refreshes and announces (refreshAfterWrite).
  const refresh=()=>reload();
  // C05.2 §12 A11Y-C051-10: the explicit reload after 412 puts focus back on the editor and announces it.
  const reloadKeepingFocus=async()=>{ const ok=await reload(); if (ok!==false) settleAfterWrite("Versione corrente ricaricata.", document.querySelector(".doctor-report-editor textarea")); };
  save.onclick=async()=>{ const done=await mutate("draft",{body:form.elements.body.value}); if (done) await refreshAfterWrite(done,"Bozza salvata."); };
  // C05 D-C05-04 (user decision): finalization is irreversible and notifies the patient, so it is confirmed explicitly.
  finalize.onclick=()=>{ if(!state.canFinalize()) return; confirmationDialog({ title:"Finalizzare il referto?", message:"Dopo la finalizzazione il testo non può essere modificato: eventuali correzioni creeranno una nuova versione. Il referto diventa disponibile al paziente.", contextRows:[["Paziente", encounter.patient.display_name], ["Referto", reportLabel(report.report_type)]], confirmLabel:"Finalizza", onConfirm: async()=>{ const done=await mutate("finalize",{}); if (done) refreshAfterWrite(done,"Referto finalizzato."); } }); };
  const docs=reportDocumentRows(api,report,{ onSourceInvalidated: reload });
  // C05 CS-06: an upload refreshes the attachment list only; the editor and its unsaved text stay untouched.
  const attachmentsBody=h("div",{className:"doctor-attachments"}, docs.documents.length ? docs.list : h("p", { className:"muted", text:"Nessun allegato." }));
  const refreshAttachments=async()=>{ const fresh=(await api.getReport(report.public_id)).payload.data; const next=reportDocumentRows(api,fresh,{ onSourceInvalidated: reload }); attachmentsBody.replaceChildren(next.documents.length ? next.list : h("p", { className:"muted", text:"Nessun allegato." })); }; const versions=h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")), report.versions?.some(v=>["FINAL","AMENDED"].includes(v.status)) ? doctorVersionTimeline(report) : emptyState("Nessuna versione finalizzata", "Le versioni del referto appariranno qui dopo la finalizzazione."));
  return h("div", { className:"doctor-report-page doctor-report-page--draft" }, h("div", { className:"doctor-report-title-row" }, h("div", {}, backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), h("div", { className:"doctor-report-title" }, h("h1", { text:"Referto" }), h("span", { className:"badge badge--warning" }, icon("pencil"), "Bozza"))), h("div")), h("section", { className:"doctor-report-context" }, h("div", {}, h("strong", { text:reportLabel(report.report_type) }), h("span", { text:`Ultimo salvataggio ${doctorDate(current?.provenance?.recorded_at, { timeStyle:"short" })}` })), h("div", {}, icon("file-text"), h("span", { text:"Stai modificando il referto di questa visita. Completa le informazioni e finalizza il referto." }))), h("div", { className:"doctor-report-layout" }, h("section", { className:"card doctor-card" }, form), h("aside", { className:"doctor-side-stack" }, h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("external-link"), "Allegati")), attachmentsBody, doctorUploadForm(api,current,refreshAttachments)), versions)), h("div", { className:"doctor-sticky-actions" }, save, finalize, h("small", { text:"Dopo la finalizzazione il contenuto non potrà essere modificato direttamente." })));
}

// FE-40 / ADR-037: an invalidated report stays in the history for authorized staff, clearly marked as invalid,
// with no amendment or upload actions.
function doctorInvalidatedReport({ api, report, encounter }) {
  const current = report.versions?.at(-1); const sections = reportBodySections(current?.body); const docs = reportDocumentRows(api, report, { acknowledgeInvalidated: true });
  return h("div", { className:"doctor-report-page doctor-report-page--final" },
    backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"),
    h("div", { className:"doctor-report-final-layout" },
      h("div", { className:"doctor-content-stack" },
        h("div", { className:"doctor-report-title doctor-report-title--final" },
          h("div", {}, h("h1", { text:reportLabel(report.report_type) }), h("p", { text:"Invalidato: referto inserito per errore" })),
          statusBadge("ENTERED_IN_ERROR")),
        alertBox("Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche.", "danger"),
        h("article", { className:"card doctor-card doctor-report-paper", "aria-label":"Contenuto del referto invalidato" },
          ...sections.map((section) => h("section", { className:"doctor-report-section" }, h("h2", { text:section.title }), ...reportParagraphs(section))))),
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

function doctorFinalReport({ api, report, encounter, etag, reload }) {
  const current=report.versions?.at(-1); const sections=reportBodySections(current?.body); const docs=reportDocumentRows(api,report,{ onSourceInvalidated: reload });
  const label = reportStatusLabel(report.status);
  // C05 FE-42 (ADR-037): a released report registered by mistake is invalidated (never deleted) with a closed-list reason.
  const invalidate = h("button", { className:"button button--secondary button--block doctor-invalidate-action", type:"button",
    onClick: () => reasonDialog({
      title: "Invalidare il referto?",
      message: "Il referto resta nello storico con l’avvertenza «Documento invalidato» e non sarà più presentato come valido, né al personale né al paziente.",
      contextRows: [["Paziente", encounter.patient.display_name], ["Referto", reportLabel(report.report_type)], ["Versione corrente", `v${current?.version_no}`]],
      reasons: ENCOUNTER_INVALIDATION_REASONS, confirmLabel: "Invalida referto", danger: true,
      errorMessage: (error) => dialogOutcome(reportMutationFailure(error, "entered-in-error")),
      onConfirm: async (reason) => { await api.changeReport(report.public_id, "entered-in-error", { reason_code: reason }, etag); refreshAfterWrite(reload, "Referto invalidato."); },
    }) }, icon("triangle-alert"), h("span", { text: "Invalida referto" }));
  return h("div", { className:"doctor-report-page doctor-report-page--final" }, backLink(`/app/doctor/encounters/${encounter.public_id}`, "Riepilogo accesso"), h("div", { className:"doctor-report-final-layout" }, h("div", { className:"doctor-content-stack" }, h("div", { className:"doctor-report-title doctor-report-title--final" }, h("div", {}, h("h1", { text:reportLabel(report.report_type) }), h("p", { text:`${label} ${doctorDate(current?.provenance?.recorded_at, { dateStyle:"medium", timeStyle:"short" })}` })), h("span", { className:"badge badge--success" }, icon("circle-check-big"), label)), report.versions?.length>1 ? alertBox(`Stai visualizzando la versione più recente del referto (v${current.version_no}).`,"info") : null, h("article", { className:"card doctor-card doctor-report-paper" }, ...sections.map(section=>h("section", { className:"doctor-report-section" }, h("h2", { text:section.title }), ...reportParagraphs(section))))), h("aside", { className:"doctor-side-stack" }, h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("clock"), "Versioni")), doctorVersionTimeline(report), link(`/app/doctor/reports/${report.public_id}/amend`, "Crea correzione", "file-text", "button button--block"), alertBox("Le versioni precedenti restano conservate. La correzione creerà una nuova versione del referto.","info"), invalidate), h("section", { className:"card doctor-card" }, h("div", { className:"doctor-card__header" }, h("h2", {}, icon("external-link"), "Documenti")), docs.documents.length?docs.list:h("p",{className:"muted",text:"Nessun documento."}),doctorUploadForm(api,current,reload)))));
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
    } catch (error) {
      // C05.2 §9: a refusal is explained with the verified current state (re-read; nothing is claimed if unreadable).
      let outcome = reportMutationFailure(error, "amendments");
      if (outcome.kind === "conflict") { let fresh = null; try { fresh = (await api.getReport(report.public_id)).payload.data; } catch { fresh = null; } outcome = amendmentOutcome(outcome, fresh, current.version_no); }
      replaceAlert(form, failureAlert(outcome, { onReload: () => navigate(`/app/doctor/reports/${report.public_id}`) }));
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
export function doctorReportDetailPage({ api, session = null, id, amendment = false, setLeaveGuard = () => {}, navigate = (path) => location.assign(path) }) {
  activePrincipal = () => session?.principal?.public_id ?? null;  // C05.2 EXT-C051-01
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
      const released = ["FINAL", "AMENDED"].includes(report.status);
      const locked = kind === "draft" && encounter.status === "ENTERED_IN_ERROR";
      const editing = kind !== "invalidated" && !locked && ((amendment && released) || kind === "draft");
      const warningDossier = editing ? await api.getDossier(encounter.patient.public_id) : null;
      const warning = warningDossier ? doctorAllergyWarning(warningDossier) : null;
      const view = kind === "invalidated"
        ? doctorInvalidatedReport({ api, report, encounter })
        : amendment
        ? (released ? doctorAmendReport({ api, report, encounter, etag, setLeaveGuard, navigate }) : doctorAmendRefused({ report }))
        : kind === "draft"
          ? (locked ? doctorLockedDraft({ report, encounter }) : doctorDraftReport({ api, report, encounter, etag, setLeaveGuard, reload: load }))
          : doctorFinalReport({ api, report, encounter, etag, reload: load });
      body.replaceChildren(
        doctorSafetyBanner(encounter, { reportFinalized: ["FINAL", "AMENDED"].includes(report.status) }),
        ...(warning ? [warning] : []),
        clinicalPatientContext(encounter.patient, hasConfirmedAllergy(warningDossier)),
        view
      );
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
        section.append(h("div", { className: "doctor-report-list" }, ...data.items.map((row) => {
          const who = reportListIdentity(row);  // C05.1 CS-10 / L2-BL-01: patient, author and version per row
          const open = link("/app/doctor/reports/" + row.public_id, "Apri");
          open.setAttribute("aria-label", `Apri referto di ${who.patient}`);
          return h("article", { className: "doctor-report-list-row" },
            h("div", {}, h("strong", { text: who.patient }),
              h("span", { text: [reportLabel(row.report_type), who.version].filter(Boolean).join(" · ") }),
              h("span", { text: [doctorDate(row.created_at, { dateStyle: "medium", timeStyle: "short" }), who.author].filter(Boolean).join(" · ") }),
              who.birthDate ? h("small", { text: `Data di nascita: ${doctorDate(who.birthDate, { dateStyle: "short" })}` }) : null),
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
