import { formatClinicalDecimal } from "./clinical-values.mjs";
// F42 — Nurse. Clinical actions use only encounter-scoped, authorized API projections.
// No client-side activity-completion state is invented: completion refers to the encounter.
import { icon } from "./icons.mjs";
import { alertBox, backLink, emptyState, formatDate, h, loadingState, mountDialog, serviceError, setBusy, statusBadge, summaryList, validationSummary } from "./components.mjs";
import { collectAllPages } from "./pagination-state.mjs";
import { clinicalPatientContext } from "./clinical-patient-context.mjs";
import { allergyChainReviewItemText, allergyTier, allergyOverview, currentObservations, pendingAllergyItemText, isSourceInvalidated, mayOpenWithoutRefresh, missingCurrentValues, missingValueNotice, reportDocumentGroupView, reportDocumentGroups, reportLabel, reportStatusText } from "./clinical-projections.mjs";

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
const nursePerson = (row, large = false) => h("div", { className: `nurse-person${large ? " nurse-person--large" : ""}` },
  h("span", { className: "nurse-avatar", "aria-hidden": "true", text: letters(row.patient.display_name) }),
  h("div", {}, h("strong", { text: row.patient.display_name }), h("span", { text: `Nato il ${dateLabel(row.patient.date_of_birth)}` })));
const nurseStatus = (row) => {
  const status = row.status;
  const [label, glyph] = status === "COMPLETED" ? ["Completato", "circle-check-big"] : status === "IN_PROGRESS" ? ["In corso", "activity"] : status === "PLANNED" ? ["Da eseguire", "clock"] : ["Non disponibile", "circle"];
  return h("span", { className: `nurse-status nurse-status--${status.toLowerCase()}` }, icon(glyph), h("span", { text: label }));
};
const heading = (title, subtitle) => h("header", { className: "nurse-heading" }, h("h1", { text: title }), h("p", { text: subtitle }));
const card = (title, className, ...content) => h("section", { className: `nurse-card ${className}` }, h("h2", { text: title }), ...content);
const notify = (target, message, tone = "info") => { target.querySelector(".nurse-message")?.remove(); const node = h("div", { className: "nurse-message" }, alertBox(message, tone)); target.prepend(node); return node; };

function nurseTable(rows, { actions = true, onOpen = null, completed = false } = {}) {
  const columns = ["Ora", "Paziente", "Attività", "Area", "Stato", ...(actions ? ["Azione"] : [])];
  const cell = (label, ...content) => h("td", { role: "cell", dataset: { label } }, ...content);
  return h("div", { className: "nurse-table-scroll" }, h("table", { className: "nurse-table", role: "table" },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" }, ...columns.map((name) => h("th", { scope: "col", role: "columnheader", text: name })))),
    h("tbody", { role: "rowgroup" }, ...rows.map((row) => {
      const open = { className: "nurse-button nurse-button--small", text: "Apri attività",
        "aria-label": `Apri attività di ${row.patient.display_name}` };
      return h("tr", { role: "row" },
        cell("Ora", h("strong", { text: timeLabel(completed ? (row.completed_at || row.appointment.starts_at) : row.appointment.starts_at) })),
        cell("Paziente", nursePerson(row)),
        cell("Attività", scopeLabel(row.task_scope)),
        cell("Area", areaLabel(row)),
        cell("Stato", nurseStatus(row)),
        actions ? cell("Azione", onOpen
          ? h("button", { ...open, type: "button", onClick: () => onOpen(row) })
          : h("a", { ...open, href: destination(row), "data-route": true })) : null);
    }))));
}

function nextActivity(row, onOpen) {
  const panel = card("Prossima attività", "nurse-next");
  if (!row) { panel.append(h("p", { className: "nurse-muted", text: "Nessuna attività da svolgere." })); return panel; }
  panel.append(nursePerson(row, true),
    h("div", { className: "nurse-next__details" },
      h("div", {}, icon("calendar-days"), h("strong", { text: timeLabel(row.appointment.starts_at) })),
      h("div", {}, icon("file-text"), h("span", { text: scopeLabel(row.task_scope) })),
      h("div", {}, icon("map-pin"), h("span", { text: areaLabel(row) }))
    ), h("button", { type: "button", className: "nurse-button nurse-button--block", text: "Apri attività", onClick: () => onOpen(row) }));
  return panel;
}

const readonlyNotice = () => h("aside", { className: "nurse-scope-notice" }, icon("info"), h("div", {},
  h("strong", { text: "Solo le tue attività assegnate" }),
  h("p", { text: "Qui vedi esclusivamente gli accessi autorizzati per il tuo ruolo. I dati non pertinenti non sono disponibili." })));

// A nurse's clinical work may not be completed simply because a vital observation was saved.
// This label must not be confused with a separate task-completion endpoint (which doesn't exist).
function completedExplanation() {
  return h("p", { className: "nurse-caption", text: "Gli elementi in questa sezione sono accessi clinici completati, non conferme di completamento delle singole attività." });
}

export function nurseTodayPage({ api, mode = "today" }) {
  const node = root("nurse-today-page");
  const body = h("div", { className: "nurse-dashboard-body" }, loadingState("Caricamento attività assegnate…")); node.append(body);
  const load = async (preferredId = null) => {
    try {
      const fetched = await collectAllPages((page, size) => api.listEncounters(page, size));
      const all = fetched.items.filter((row) => row?.patient?.public_id && row?.appointment?.starts_at && row.status !== "ENTERED_IN_ERROR");
      const today = dayKey(new Date());
      const matches = mode === "today" ? all.filter((row) => dayKey(row.appointment.starts_at) === today || (row.status === "COMPLETED" && dayKey(row.completed_at) === today)) : all;
      const sorted = matches.sort((a, b) => new Date(a.appointment.starts_at) - new Date(b.appointment.starts_at));
      const pending = sorted.filter((row) => (row.status === "PLANNED" || row.status === "IN_PROGRESS") && (mode !== "today" || dayKey(row.appointment.starts_at) === today));
      const done = sorted.filter((row) => row.status === "COMPLETED" && (mode !== "today" || dayKey(row.completed_at) === today));
      const label = mode === "today" ? "Attività di oggi" : mode === "accesses" ? "Accessi assegnati" : "Attività assegnate";
      const intro = mode === "today" ? dateLabel(new Date(), { dateStyle: "full" }) : mode === "accesses" ? "Accessi clinici autorizzati, anche dei giorni precedenti." : "Attività da svolgere negli accessi autorizzati.";
      const selection = h("section", { className: "nurse-selection", id: "nurse-activity-detail", "aria-label": "Dettaglio attività selezionata" });
      let generation = 0;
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
          const detail = nurseActivityDetail({ api, encounter, dossier, etag: response.headers?.get("ETag"),
            onStarted: () => load(row.public_id), onRefresh: () => open(row, false, true) });
          selection.replaceChildren(detail);
          if (scroll || retainOnError) {
            detail.focus({ preventScroll: true });
            detail.scrollIntoView({ block: "start" });
          }
        } catch (error) {
          if (retainOnError) throw error;
          if (ticket !== generation || !selection.isConnected) return;
          const failure = serviceError(error, () => open(row));
          selection.replaceChildren(failure);
          if (scroll) {
            failure.tabIndex = -1;
            failure.focus({ preventScroll: true });
            failure.scrollIntoView({ block: "start" });
          }
        }
      };
      const worklist = card(mode === "activities" ? "Attività da svolgere" : "Attività da svolgere", "nurse-pending", pending.length ? nurseTable(pending, { onOpen: open }) : emptyState("Nessuna attività da svolgere", "Non risultano attività da svolgere negli accessi assegnati."));
      const completed = card(mode === "today" ? "Completate oggi" : "Accessi completati", "nurse-completed", done.length ? nurseTable(done, { actions: false, completed: true }) : emptyState("Nessun accesso completato", "Non risultano accessi completati nella selezione."), completedExplanation());
      const summary = h("div", { className: "nurse-summary-layout" },
        h("div", { className: "nurse-worklists" }, worklist, mode === "activities" ? null : completed),
        h("aside", { className: "nurse-sidebar" }, nextActivity(pending[0], open), readonlyNotice()));
      body.replaceChildren(heading(label, intro), summary, selection);
      // The first assigned activity is expanded by default, as in the F42 mockup.
      if (pending.length) open(pending.find((item) => item.public_id === preferredId) || pending[0], false);
      else selection.replaceChildren(h("div", { className: "nurse-empty-detail", text: "Seleziona un’attività per visualizzare i dati clinici autorizzati." }));
    } catch (error) { body.replaceChildren(serviceError(error, load)); }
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

function vitalInput(label, name, suffix, { max, min = 1, disabled = false } = {}) {
  const id = `nurse-${name}`;
  const unitId = `${id}-unit`;
  return h("div", { className: "nurse-field" }, h("label", { for: id, text: label }), h("div", { className: "nurse-input-wrap" },
    h("input", { id, name, type: "number", inputmode: "decimal", step: "any", min, max, disabled, placeholder: "—",
      "aria-describedby": unitId }),
    h("span", { id: unitId, className: "nurse-unit", text: suffix })));
}

function observationReview(encounter, readings, submit, onConfirm) {
  const title = h("h2", { id: "nurse-review-title", text: "Controlla le rilevazioni" });
  const dialog = h("dialog", { className: "dialog nurse-review-dialog", "aria-labelledby": title.id },
    h("div", { className: "dialog__header" }, title),
    h("div", { className: "dialog__body" },
      h("div", { className: "nurse-review-patient" },
        h("strong", { text: encounter.patient.display_name }),
        h("span", { text: `Nato il ${dateLabel(encounter.patient.date_of_birth)}` })
      ),
      summaryList(readings.map(({ label, payload }) => [
        label, [payload.value_numeric ?? payload.value_text, payload.unit_code].filter(value => value != null).join(" "),
      ]))
    ),
    h("div", { className: "dialog__actions" },
      h("button", { className: "button button--secondary", type: "button", text: "Torna ai campi",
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

export function mergeConfirmedObservation(observations, confirmed) {
  return [confirmed, ...observations.filter((row) => row.public_id !== confirmed.public_id)]
    .sort((a, b) => Date.parse(b.effective_at) - Date.parse(a.effective_at));
}

function clinicalObservationEditor(api, encounter, onSaved, onRefresh) {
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
    h("details", { className: "nurse-more-vitals" }, h("summary", { text: "Altri parametri disponibili" }), h("div", {}, h("label", { className: "nurse-field" }, h("span", { text: "Parametro" }), extraSelect), h("label", { className: "nurse-field" }, h("span", { text: "Valore" }), extraValue), h("label", { className: "nurse-field" }, h("span", { text: "Unità" }), h("input", { id: "nurse-extra-unit", name: "extra_unit", maxlength: "64", placeholder: "Es. kg" })))),
    h("div", { className: "nurse-vitals-actions" }, h("span", { className: "nurse-last-update" }), h("button", { type: "reset", className: "nurse-button nurse-button--outline", text: "Annulla" }), h("button", { className: "nurse-button", type: "submit", text: "Salva rilevazioni" })));
  outer.append(form);
  let mapped = null;
  let codes = [];
  let ready = false;
  let uncertain = false;
  let review;
  const compact = window.matchMedia("(max-width:47.99rem)");
  const savedInPartialRequest = new Set();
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
  const feedback = (message, tone) => {
    const notice = notify(form, message, tone);
    if (compact.matches) {
      notice.tabIndex = -1;
      notice.focus();
    }
    return notice;
  };
  collectAllPages((page, size) => api.listClinicalCodes(page, size)).then((result) => {
    if (!outer.isConnected) return;
    codes = result.items.filter((r) => ["VITAL", "OBSERVATION"].includes(r.category));
    mapped = mapVitalCodes(codes);
    for (const name of ["systolic", "diastolic", "heart", "saturation"]) form.elements[name].disabled = !mapped[name];
    if (mapped.notes) notes.disabled = false;
    for (const code of codes) extraSelect.append(h("option", { value: code.public_id, text: code.display }));
    extraSelect.addEventListener("change", () => { extraValue.disabled = !extraSelect.value; if (!extraSelect.value) extraValue.value = ""; });
    ready = codes.length > 0;
    save.disabled = !ready;
    catalogMessage.textContent = !ready ? "Nessun parametro configurato nel catalogo clinico: impossibile registrare." :
      ["systolic", "diastolic", "heart", "saturation"].some((key) => !mapped[key]) ? "Alcuni parametri non sono configurati: usa ‘Altri parametri disponibili’ per selezionare il codice corretto, senza attribuzioni automatiche." :
      !mapped.notes ? "Le note sono disattivate: manca un codice per note infermieristiche nel catalogo." : "I valori vengono registrati sul singolo accesso clinico autorizzato.";
  }).catch(() => { if (outer.isConnected) catalogMessage.textContent = "Catalogo clinico non disponibile. La registrazione è disattivata."; });
  form.addEventListener("reset", () => {
    savedInPartialRequest.clear();
    form.elements.systolic.setCustomValidity("");
    form.elements.diastolic.setCustomValidity("");
    // Run after the native reset has cleared the extra parameter selection.
    setTimeout(() => {
      if (!form.isConnected) return;
      extraValue.disabled = !extraSelect.value;
      showValidation();
    }, 0);
  });
  const persist = async (pending) => {
    setBusy(save, true, "Salvataggio…");
    reset.disabled = true;
    let success = 0;
    try {
      // Clear each confirmed value without discarding edits made while the request was pending.
      for (const item of pending) {
        const { payload } = await api.createObservation(encounter.public_id, item.payload);
        const sameExtra = item.control !== extraValue || (extraSelect.value === item.payload.clinical_code_public_id
          && (form.elements.extra_unit.value || null) === item.payload.unit_code);
        if (sameExtra && item.control.value === item.submittedValue) item.control.value = "";
        if (item.key) savedInPartialRequest.add(item.key);
        success += 1;
        onSaved(payload.data);
      }
      savedInPartialRequest.clear();
      feedback(`${success} rilevazion${success === 1 ? "e salvata" : "i salvate"} correttamente.`, "success");
    } catch (error) {
      const rejected = error?.status >= 400 && error.status < 500 && error.status !== 408;
      if (rejected) {
        const saved = success === 1 ? "Una rilevazione è già stata salvata." : `${success} rilevazioni sono già state salvate.`;
        feedback(success ? `${saved} Il server ha rifiutato il valore successivo. Controlla i campi prima di riprovare.` : "Registrazione rifiutata. Verifica i dati e le autorizzazioni.", "danger");
      } else {
        uncertain = true;
        const confirmed = success === 1 ? "Una rilevazione precedente è stata salvata. "
          : success > 1 ? `${success} rilevazioni precedenti sono state salvate. ` : "";
        const warning = notify(form, `${confirmed}Esito non confermato. L’ultima rilevazione inviata potrebbe essere stata salvata. Rileggi le rilevazioni prima di inviare nuovi valori. La rilettura azzera i campi del modulo.`, "danger");
        const retryNotice = h("div", { role: "status" });
        const refresh = h("button", { className: "nurse-button nurse-button--outline", type: "button", text: "Rileggi le rilevazioni" });
        refresh.onclick = async () => {
          if (refresh.disabled) return;
          setBusy(refresh, true, "Rilettura…");
          retryNotice.textContent = "";
          try { await onRefresh(); }
          catch { retryNotice.textContent = "Rilettura non riuscita. I campi sono ancora disponibili. Riprova quando la connessione è disponibile."; }
          finally { setBusy(refresh, false); }
        };
        warning.append(refresh, retryNotice);
        refresh.focus();
      }
    } finally {
      reset.disabled = false;
      setBusy(save, false);
      if (uncertain) save.disabled = true;
    }
  };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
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
    if (systolicValue && diastolicValue && Number(systolicValue) <= Number(diastolicValue)) {
      systolicField.setCustomValidity("Il valore sistolico deve essere maggiore di quello diastolico.");
      showValidation();
      return;
    }
    const pending = [];
    for (const [key, label, unit] of [["systolic", "Sistolica", "mmHg"], ["diastolic", "Diastolica", "mmHg"],
      ["heart", "Frequenza cardiaca", "bpm"], ["saturation", "Saturazione", "%"]]) {
      const ctrl = form.elements[key]; if (ctrl.disabled || ctrl.value === "") continue;
      pending.push({ key, label, control: ctrl, payload: { clinical_code_public_id: mapped[key].public_id, value_type: "QUANTITY", value_numeric: Number(ctrl.value), unit_code: unit, status: "FINAL" } });
    }
    if (extraSelect.value && extraValue.value !== "") pending.push({ label: extraSelect.selectedOptions[0].textContent, control: extraValue,
      payload: { clinical_code_public_id: extraSelect.value, value_type: "QUANTITY", value_numeric: Number(extraValue.value), unit_code: form.elements.extra_unit.value || null, status: "FINAL" } });
    if (!notes.disabled && notes.value.trim()) pending.push({ label: "Note", control: notes,
      payload: { clinical_code_public_id: mapped.notes.public_id, value_type: "TEXT", value_text: notes.value.trim(), status: "FINAL" } });
    if (!pending.length) { feedback("Inserisci almeno un parametro o una nota abilitata dal catalogo.", "warning"); return; }
    for (const item of pending) item.submittedValue = item.control.value;
    if (compact.matches) review = observationReview(encounter, pending, save, () => persist(pending));
    else persist(pending);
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

export function nurseActivityDetail({ api, encounter, dossier, etag, onStarted, onRefresh }) {
  const section = h("section", { className: "nurse-detail", tabindex: "-1" },
    h("div", { className: "nurse-detail__top" },
      h("a", { href: "/app/nurse/today", "data-route": true, className: "nurse-back" }, icon("arrow-left"), h("span", { text: "Torna a oggi" })), nurseStatus(encounter)),
    h("h2", { text: scopeLabel(encounter.task_scope) }),
    h("div", { className: "nurse-patient-banner" },
      nursePerson(encounter, true),
      h("div", { className: "nurse-patient-banner__visit" }, icon("heart-pulse"), h("div", {}, h("strong", { text: encounter.appointment.service_name }), h("span", { text: `${dateLabel(encounter.appointment.starts_at)} · ${timeLabel(encounter.appointment.starts_at)}` }), h("span", { text: areaLabel(encounter) }))),
      h("div", { className: "nurse-patient-banner__status" }, nurseStatus(encounter))),
    clinicalPatientContext(encounter.patient),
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
    const visible = currentObservations(observations, 5);
    const latest = clinical.querySelector(".nurse-last-update");
    if (latest) latest.textContent = visible.length
      ? `Ultimo aggiornamento: ${dateLabel(visible[0].effective_at, { dateStyle: "short", timeStyle: "short" })}`
      : "Nessuna rilevazione registrata in questo accesso.";  // Lotto 2 / SEC-04: observations are those of the assigned access
    const missing = missingCurrentValues(observations);
    recent.querySelectorAll(".alert").forEach((node) => node.remove());
    for (const row of missing) recent.append(alertBox(missingValueNotice(row), "warning"));  // C05.2 Q-F05: cause-specific text
    recent.hidden = !visible.length && !missing.length;
    list.replaceChildren(...visible.map((row) => h("li", {},
      h("strong", { text: row.display || row.code || "Parametro" }),
      h("span", { text: `${formatClinicalDecimal(row.value_numeric) ?? row.value_text ?? "—"} ${row.unit_code || ""}` }),
      row.status === "PRELIMINARY" ? h("span", { className: "badge badge--warning", text: "Preliminare" }) : null)));
  };
  if (encounter.status === "IN_PROGRESS") {
    clinical.append(clinicalObservationEditor(api, encounter, (confirmed) => {
      observations = mergeConfirmedObservation(observations, confirmed);
      renderRecent();
    }, onRefresh));
  } else if (encounter.status === "PLANNED") {
    const starter = h("section", { className: "nurse-card" }, h("h3", { text: "Accesso non ancora avviato" }), h("p", { className: "nurse-muted", text: "Avvia l’accesso assegnato prima di registrare i parametri. L’operazione è verificata dal server." }));
    const action = h("button", { className: "nurse-button", type: "button", text: "Avvia accesso" });
    action.addEventListener("click", async () => {
      setBusy(action, true, "Avvio…");
      try { await api.startEncounter(encounter.public_id, etag); await onStarted?.(); }
      catch { notify(starter, "Accesso non avviato. Verifica l’autorizzazione, ricarica e riprova.", "danger"); }
      finally { if (action.isConnected) setBusy(action, false); }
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

export function nurseEncounterPage({ api, id }) {
  const node = root("nurse-encounter-page");
  const body = h("div", {}, loadingState("Caricamento attività infermieristica…")); node.append(body);
  const load = async (retainOnError = false) => {
    try {
      const result = await api.getEncounter(id);
      const encounter = result.payload.data;
      const dossier = await api.getDossier(encounter.patient.public_id);
      const detail = nurseActivityDetail({ api, encounter, dossier, etag: result.headers?.get("ETag"),
        onStarted: load, onRefresh: () => load(true) });
      body.replaceChildren(detail);
      if (retainOnError) detail.focus();
    } catch (error) {
      if (retainOnError) throw error;
      body.replaceChildren(serviceError(error, load));
    }
  };
  load(); return node;
}
