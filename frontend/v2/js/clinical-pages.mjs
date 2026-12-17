import { alertBox, backLink, dataTable, emptyState, formatDate, h, loadingState, pageHeader, pagination, patientSafetyBanner, serviceError, setBusy, statusBadge, summaryList, validationSummary } from "./components.mjs";

import { collectAllPages } from "./pagination-state.mjs";
import { reportEditState } from "./report-edit-state.mjs";
import { nurseEncounterPage, nurseTodayPage } from "./nurse-pages.mjs";
import { doctorAccessesPage, doctorEncounterPage, doctorPatientsPage, doctorReportDetailPage, doctorReportsPage, doctorTodayPage } from "./doctor-pages.mjs";

const main = (title, intro) => h("main", { className: "page-main stack", id: "main-content", tabindex: "-1" }, pageHeader(title, intro));
const link = (href, label) => h("a", { className: "button button--secondary", href, "data-route": true, text: label });
const valueOf = (row) => row.value_numeric ?? row.value_text ?? (row.value_boolean === null || row.value_boolean === undefined ? "Non disponibile" : row.value_boolean ? "Sì" : "No");

export function clinicalToday({ api, session, ...rest }) {
  const role = session.active_role.role_code;
  if (role === "DOCTOR") return doctorTodayPage({ api, session, ...rest });
  if (role === "NURSE") return nurseTodayPage({ api, session, ...rest });
  const node = main(role === "NURSE" ? "Attività di oggi" : "Accessi di oggi", role === "NURSE" ? "Mostra soltanto gli accessi e le attività assegnate." : "Worklist clinica derivata dagli accessi autorizzati.");
  const body = loadingState("Caricamento worklist…"); node.append(body);
  const load = async (page = 1) => { body.replaceChildren(loadingState("Caricamento worklist…")); try { const result = await api.listEncounters(page); const payload = result.payload; if (!payload.items.length) { body.replaceChildren(emptyState("Nessun accesso assegnato", "Non risultano accessi clinici disponibili per il ruolo corrente.")); return; } const base = role === "NURSE" ? "/app/nurse/encounters/" : "/app/doctor/encounters/"; body.replaceChildren(dataTable([{ label: "Orario", render: (row) => formatDate(row.appointment.starts_at, { timeStyle: "short" }) }, { label: "Paziente", render: (row) => row.patient.display_name }, { label: "Prestazione", render: (row) => row.appointment.service_name }, ...(role === "NURSE" ? [{ label: "Attività", render: (row) => row.task_scope?.replaceAll("_", " ") || "Assegnata" }] : []), { label: "Stato", render: (row) => statusBadge(row.status) }, { label: "", render: (row) => link(`${base}${row.public_id}`, "Apri") }], payload.items), pagination({ page, hasNext: Boolean(payload.links?.next), onPrevious: () => load(page - 1), onNext: () => load(page + 1) })); } catch (error) { body.replaceChildren(serviceError(error, () => load(page))); } };
  load(); return node;
}

function tabs(encounter, role, active) { const base = role === "NURSE" ? `/app/nurse/encounters/${encounter.public_id}` : `/app/doctor/encounters/${encounter.public_id}`; const items = role === "NURSE" ? [[base, "Riepilogo"], [`${base}/observations`, "Parametri"]] : [[base, "Riepilogo"], [`${base}/observations`, "Parametri"], [`${base}/conditions`, "Problemi e allergie"], [`${base}/report`, "Referto"]]; return h("nav", { className: "workspace-tabs", "aria-label": "Sezioni accesso" }, ...items.map(([href, label]) => h("a", { className: active === href ? "button" : "button button--secondary", href, "data-route": true, text: label }))); }

function observationForm(api, encounter, dossier, reload) { const form = h("form", { className: "card stack" }, h("h2", { text: "Registra parametro" }), h("label", { className: "field" }, "Tipo", h("select", { name: "clinical_code_public_id", id: "clinical-code", required: true }, h("option", { value: "", text: "Seleziona" }))), h("label", { className: "field" }, "Valore", h("input", { name: "value_numeric", id: "observation-value", type: "number", step: "any", required: true })), h("label", { className: "field" }, "Unità", h("input", { name: "unit_code", id: "observation-unit", maxlength: "64" })), h("div", { className: "form-actions" }, h("button", { className: "button", type: "submit", text: "Registra" })) ); const select = form.elements.clinical_code_public_id; collectAllPages((page, size) => api.listClinicalCodes(page, size)).then((result) => { for (const code of result.items.filter((item) => ["OBSERVATION", "VITAL"].includes(item.category))) select.append(h("option", { value: code.public_id, text: code.display })); }).catch(() => form.prepend(alertBox("Catalogo dei parametri non disponibile.", "warning"))); form.onsubmit = async (event) => { event.preventDefault(); if (validationSummary(form)) return; const button = form.querySelector("button"); setBusy(button, true); try { await api.createObservation(encounter.public_id, { clinical_code_public_id: select.value, value_type: "QUANTITY", value_numeric: Number(form.elements.value_numeric.value), unit_code: form.elements.unit_code.value || null, status: "FINAL" }); form.reset(); await reload(); } catch { form.prepend(alertBox("Registrazione non completata. Verifica lo stato dell’accesso e l’attività assegnata.", "danger")); } finally { setBusy(button, false); } }; return form; }

function assertionForm(api, encounter, kind, reload) {
  const config = {
    allergies: { title: "Registra allergia", category: "ALLERGY", codeOptional: true },
    problems: { title: "Registra problema", category: "PROBLEM", codeOptional: false },
    medications: { title: "Registra farmaco dichiarato", category: "MEDICATION", codeOptional: false },
  }[kind];
  const select = h("select", { name: "clinical_code_public_id", id: `${kind}-clinical-code`, required: !config.codeOptional }, h("option", { value: "", text: config.codeOptional ? "Nessun codice / stato dichiarativo" : "Seleziona" }));
  const form = h("form", { className: "card stack" }, h("h2", { text: config.title }), h("label", { className: "field" }, "Voce clinica", select));
  if (kind === "allergies") form.append(h("label", { className: "field" }, "Dichiarazione", h("select", { name: "assertion", id: "allergy-assertion" }, ...[["PRESENT", "Presente"], ["KNOWN_ABSENT", "Assenza nota"], ["UNKNOWN", "Non noto"]].map(([value, label]) => h("option", { value, text: label })))));
  if (kind === "allergies") {
    const syncCode = () => { select.required = form.elements.assertion.value === "PRESENT"; select.disabled = !select.required; };
    form.elements.assertion.addEventListener("change", syncCode);
    syncCode();
  }
  form.append(h("label", { className: "field" }, kind === "medications" ? "Dosaggio dichiarato" : "Nota", h("textarea", { name: "note", id: `${kind}-note`, maxlength: "4000" })), h("button", { className: "button", type: "submit", text: "Registra" }));
  collectAllPages((page, size) => api.listClinicalCodes(page, size)).then((result) => { for (const code of result.items.filter((item) => item.category === config.category)) select.append(h("option", { value: code.public_id, text: code.display })); }).catch(() => form.prepend(alertBox("Catalogo clinico non disponibile.", "warning")));
  form.onsubmit = async (event) => { event.preventDefault(); if (kind === "allergies") select.required = form.elements.assertion.value === "PRESENT"; if (validationSummary(form)) return; const button = form.querySelector("button"); setBusy(button, true); const code = kind === "allergies" && form.elements.assertion.value !== "PRESENT" ? null : select.value || null; let payload; if (kind === "allergies") payload = { clinical_code_public_id: code, assertion: form.elements.assertion.value, clinical_status: "ACTIVE", note: form.elements.note.value || null }; else if (kind === "medications") payload = { clinical_code_public_id: code, status: "ACTIVE", dosage_text: form.elements.note.value || null }; else payload = { clinical_code_public_id: code, status: "ACTIVE", note: form.elements.note.value || null }; try { await api.createClinicalAssertion(encounter.public_id, kind, payload); await reload(); } catch { form.prepend(alertBox("Registrazione non completata. Verifica stato e autorizzazioni dell’accesso.", "danger")); setBusy(button, false); } };
  return form;
}

export function clinicalEncounter({ api, session, id, section = "summary", setLeaveGuard, holdLeave, navigate, signal }) {
  const role = session.active_role.role_code;
  if (role === "DOCTOR") return doctorEncounterPage({ api, session, id, section, setLeaveGuard, holdLeave, navigate, signal });
  if (role === "NURSE") return nurseEncounterPage({ api, session, id, section, setLeaveGuard, holdLeave });
  const node = main("Accesso clinico", "Il contesto paziente proviene da una singola proiezione autorizzata.");
  const body = loadingState("Caricamento contesto clinico…");
  node.append(body);
  const load = async () => {
    body.replaceChildren(loadingState("Caricamento contesto clinico…"));
    try {
      const encounterResult = await api.getEncounter(id);
      const encounter = encounterResult.payload.data;
      const encounterEtag = encounterResult.headers.get("ETag");
      body.replaceChildren(patientSafetyBanner(encounter), tabs(encounter, role, location.pathname));
      if (section === "report") {
        body.append(reportForEncounter({ api, encounter, setLeaveGuard, navigate }));
        return;
      }
      const dossier = await api.getDossier(encounter.patient.public_id);
      if (section === "observations") {
        const content = h("section", { className: "card stack" }, h("h2", { text: "Parametri" }));
        content.append(dossier.observations.length ? dataTable([
          { label: "Tipo", key: "display" },
          { label: "Valore", render: (row) => `${valueOf(row)}${row.unit_code ? ` ${row.unit_code}` : ""}` },
          { label: "Rilevato", render: (row) => formatDate(row.effective_at, { dateStyle: "short", timeStyle: "short" }) },
          { label: "Stato", render: (row) => statusBadge(row.status) },
        ], dossier.observations) : emptyState("Nessun parametro", "Non risultano osservazioni visibili."));
        body.append(content);
        if (encounter.status === "IN_PROGRESS") body.append(observationForm(api, encounter, dossier, load));
        return;
      }
      if (section === "conditions") {
        const cards = [["Allergie", dossier.allergies], ["Problemi attivi", dossier.problems], ["Farmaci dichiarati", dossier.medications]];
        body.append(h("div", { className: "grid grid--3" }, ...cards.map(([title, rows]) =>
          h("section", { className: "card" }, h("h2", { text: title }), rows.length
            ? h("ul", {}, ...rows.map((row) => h("li", {}, h("strong", { text: row.display || (row.assertion === "KNOWN_ABSENT" ? "Nessuna allergia nota" : "Informazione non specificata") }), " ", statusBadge(row.status))))
            : h("p", { className: "muted", text: "Nessuna informazione registrata." })),
        )));
        if (role === "DOCTOR" && encounter.status === "IN_PROGRESS") body.append(h("div", { className: "grid grid--3" }, ...["allergies", "problems", "medications"].map((kind) => assertionForm(api, encounter, kind, load))));
        return;
      }
      body.append(h("section", { className: "card grid grid--2" },
        summaryList([["Prestazione", encounter.appointment.service_name], ["Sede", encounter.location.name], ["Stato accesso", statusBadge(encounter.status)], ["Attività assegnata", encounter.task_scope?.replaceAll("_", " ")]]),
        dossier.allergies.length ? alertBox(`Avvertenza allergie: ${dossier.allergies.map((row) => row.display || row.assertion).join(", ")}`, "warning") : alertBox("Nessuna allergia registrata nel contesto visibile.", "info"),
      ));
      if (encounter.status === "PLANNED" || (role === "DOCTOR" && encounter.status === "IN_PROGRESS")) {
        const action = h("button", { className: "button", type: "button", text: encounter.status === "PLANNED" ? "Avvia accesso" : "Completa accesso" });
        action.onclick = async () => { setBusy(action, true); try { if (encounter.status === "PLANNED") await api.startEncounter(encounter.public_id, encounterEtag); else await api.completeEncounter(encounter.public_id, encounterEtag); await load(); } catch { body.prepend(alertBox("Cambio di stato non completato. Ricarica il contesto e riprova.", "danger")); setBusy(action, false); } };
        body.append(h("div", { className: "form-actions" }, action));
      }
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
    }
  };
  load();
  return node;
}
function reportForEncounter({ api, encounter, setLeaveGuard, navigate }) { const section = h("section", { className: "card stack" }, h("h2", { text: "Referto dell’accesso" })); const body = h("div", { className: "stack" }, loadingState()); section.append(body); const render = async (page = 1) => { body.replaceChildren(loadingState()); try { const result = await api.listReports(page, 25, encounter.public_id); const payload = result.payload; body.replaceChildren(payload.items.length ? dataTable([{ label: "Tipo", key: "report_type" }, { label: "Stato", render: (row) => statusBadge(row.status) }, { label: "Creato", render: (row) => formatDate(row.created_at) }, { label: "", render: (row) => link(`/app/doctor/reports/${row.public_id}`, "Apri") }], payload.items) : reportEditor(api, encounter, setLeaveGuard, navigate), pagination({ page, hasNext: Boolean(payload.links?.next), onPrevious: () => render(page - 1), onNext: () => render(page + 1) })); } catch (error) { body.replaceChildren(serviceError(error, () => render(page))); } }; render(); return section; }

function reportEditor(api, encounter, setLeaveGuard, navigate = (path) => location.assign(path)) {
  const form = h("form", { className: "stack" }, h("label", { className: "field" }, "Tipo referto", h("input", { name: "report_type", id: "report-type", value: "VISIT_REPORT", pattern: "[A-Z0-9_]+", required: true })), h("label", { className: "field" }, "Testo clinico", h("textarea", { name: "body", id: "report-body", required: true })), h("button", { className: "button", type: "submit", text: "Salva bozza" }));
  const state = reportEditState(() => JSON.stringify([form.elements.report_type.value, form.elements.body.value]), setLeaveGuard);
  form.onsubmit = async (event) => {
    event.preventDefault(); if (state.busy() || validationSummary(form)) return;
    const payload = { report_type: form.elements.report_type.value, body: form.elements.body.value };
    const controls = [...form.elements]; controls.forEach((control) => { control.disabled = true; });
    try {
      let result;
      await state.run(async () => { result = await api.createReport(encounter.public_id, payload); state.saved(); });
      navigate(`/app/doctor/reports/${result.payload.data.public_id}`);
    } catch { form.prepend(alertBox("Bozza non salvata. Il testo resta nell’editor.", "danger")); }
    finally { controls.forEach((control) => { control.disabled = false; }); }
  };
  return form;
}

function legacyDoctorReports({ api }) { const node = main("Referti", "Bozze e versioni finalizzate degli accessi autorizzati."); const body = h("section", { className: "stack" }, loadingState()); node.append(body); const load = async (page = 1) => { body.replaceChildren(loadingState()); try { const result = await api.listReports(page); const payload = result.payload; body.replaceChildren(payload.items.length ? dataTable([{ label: "Tipo", key: "report_type" }, { label: "Stato", render: (row) => statusBadge(row.status) }, { label: "Data", render: (row) => formatDate(row.created_at) }, { label: "", render: (row) => link(`/app/doctor/reports/${row.public_id}`, "Apri") }], payload.items) : emptyState("Nessun referto", "Non risultano referti visibili."), pagination({ page, hasNext: Boolean(payload.links?.next), onPrevious: () => load(page - 1), onNext: () => load(page + 1) })); } catch (error) { body.replaceChildren(serviceError(error, () => load(page))); } }; load(); return node; }

function reportDocuments(api, report, reload) {
  const section = h("section", { className: "card stack" }, h("h2", { text: "Documenti clinici" }));
  const documents = (report.versions || []).flatMap((version) => (version.documents || []).map((document) => ({ ...document, version_no: version.version_no })));
  section.append(documents.length ? dataTable([
    { label: "Versione referto", render: (row) => `Versione ${row.version_no}` },
    { label: "Categoria", render: (row) => row.category || "Documento clinico" },
    { label: "Stato", render: (row) => statusBadge(row.status) },
    { label: "", render: (row) => h("button", { className: "button button--secondary", type: "button", text: "Scarica", onClick: async (event) => { const button = event.currentTarget; setBusy(button, true); try { const blob = await api.downloadDocument(row.public_id); const url = URL.createObjectURL(blob); const anchor = h("a", { href: url, download: "documento-clinico" }); anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); } catch { section.prepend(alertBox("Download non completato.", "danger")); } finally { setBusy(button, false); } } }) },
  ], documents) : emptyState("Nessun documento", "Non risultano documenti collegati alle versioni del referto."));
  const current = report.versions?.at(-1);
  if (current) {
    const form = h("form", { className: "stack" }, h("h3", { text: "Allega alla versione corrente" }), h("label", { className: "field" }, "Categoria", h("input", { name: "category", id: "document-category", maxlength: "64" })), h("label", { className: "field" }, "File PDF, JPEG o PNG", h("input", { name: "file", id: "document-file", type: "file", accept: "application/pdf,image/jpeg,image/png", required: true })), h("button", { className: "button", type: "submit", text: "Carica documento" }));
    form.onsubmit = async (event) => { event.preventDefault(); if (validationSummary(form)) return; const button = form.querySelector("button"); setBusy(button, true); try { const data = new FormData(form); data.set("kind", "CLINICAL"); data.set("target_type", "ReportVersion"); data.set("target_public_id", current.public_id); await api.uploadDocument(data); await reload(); } catch { form.prepend(alertBox("Caricamento non completato.", "danger")); setBusy(button, false); } };
    section.append(form);
  }
  return section;
}

function legacyDoctorReportDetail({ api, id, amendment = false, setLeaveGuard, navigate = (path) => location.assign(path) }) {
  const node = main(amendment ? "Correggi referto" : "Dettaglio referto", "La cronologia precedente resta immutabile.");
  const body = loadingState();
  node.append(body);
  let editState;
  const load = async () => {
    if (editState?.dirty() || editState?.busy()) {
      body.prepend(alertBox("Salva le modifiche alla bozza prima di aggiornare il dettaglio.", "warning"));
      return;
    }
    body.replaceChildren(loadingState("Caricamento contesto del referto…"));
    try {
      const result = await api.getReport(id);
      const report = result.payload.data;
      const encounterResult = await api.getEncounter(report.encounter_public_id);
      const encounter = encounterResult.payload.data;
      if (encounter.public_id !== report.encounter_public_id) throw new Error("Contesto referto incoerente");
      const etag = result.headers.get("ETag");
      const current = report.versions?.at(-1);
      const content = h("div", { className: "stack" },
        patientSafetyBanner(encounter),
        backLink("/app/doctor/reports", "Referti"),
        h("section", { className: "card stack" },
          h("div", { className: "card__header" }, h("h2", { text: report.report_type }), statusBadge(report.status)),
          summaryList([["Versione corrente", current?.version_no], ["Stato", report.status], ["Attività", current?.provenance?.activity], ["Registrato", formatDate(current?.provenance?.recorded_at, { dateStyle: "medium", timeStyle: "short" })]]),
          h("div", { className: "report-body", text: current?.body || "Nessun testo disponibile." }),
        ),
      );
      if (report.versions?.length > 1) {
        content.append(h("section", { className: "card" }, h("h2", { text: "Cronologia versioni" }), h("ol", {}, ...report.versions.map((version) =>
          h("li", { text: `Versione ${version.version_no} · ${version.status}${version.provenance.reason_code ? ` · Motivo: ${version.provenance.reason_code}` : ""}` }),
        ))));
      }
      content.append(reportDocuments(api, report, load));
      if (report.status === "DRAFT" && !amendment) {
        const finalize = h("button", { className: "button", type: "button", text: "Finalizza" });
        const form = h("form", { className: "card stack" }, h("h2", { text: "Modifica bozza" }), h("label", { className: "field" }, "Testo clinico", h("textarea", { name: "body", id: "draft-body", required: true, text: current?.body || "" })), h("div", { className: "form-actions" }, h("button", { className: "button button--secondary", type: "submit", text: "Salva bozza" }), finalize));
        editState = reportEditState(() => form.elements.body.value, setLeaveGuard);
        const dirty = editState.dirty;
        const saveHint = h("p", { className: "muted", id: "draft-save-hint", text: "Salva le modifiche prima di finalizzare il referto." });
        form.append(saveHint);
        finalize.setAttribute("aria-describedby", "draft-save-hint");
        form.elements.body.addEventListener("input", () => { finalize.disabled = dirty(); });
        const mutate = async (action, payload) => {
          if (editState.busy()) return;
          const controls = [...form.elements]; controls.forEach((control) => { control.disabled = true; });
          try {
            await editState.run(async () => { await api.changeReport(id, action, payload, etag); editState.saved(); });
            await load();
          } catch {
            form.prepend(alertBox(action === "draft" ? "Bozza non salvata. Il testo resta nell’editor." : "Finalizzazione non completata. Nessuna conferma di referto finalizzato.", "danger"));
          } finally { controls.forEach((control) => { control.disabled = false; }); finalize.disabled = dirty(); }
        };
        finalize.onclick = () => editState.canFinalize() && mutate("finalize", {});
        form.onsubmit = (event) => { event.preventDefault(); if (!validationSummary(form)) return mutate("draft", { body: form.elements.body.value }); };
        content.append(form);
      } else if (amendment) {
        if (!["FINAL", "AMENDED"].includes(report.status)) content.append(alertBox("Solo un referto finalizzato può essere corretto.", "warning"));
        else {
          const form = h("form", { className: "card stack" }, h("h2", { text: "Nuova versione corretta" }), h("label", { className: "field" }, "Motivo", h("input", { name: "reason_code", id: "amend-reason", pattern: "[A-Z0-9_]+", required: true })), h("label", { className: "field" }, "Testo", h("textarea", { name: "body", id: "amend-body", required: true, text: current.body })), h("button", { className: "button", type: "submit", text: "Crea versione corretta" }));
          editState = reportEditState(() => JSON.stringify([form.elements.body.value, form.elements.reason_code.value]), setLeaveGuard);
          form.onsubmit = async (event) => {
            event.preventDefault(); if (editState.busy() || validationSummary(form)) return;
            const payload = { body: form.elements.body.value, reason_code: form.elements.reason_code.value, base_version: current.version_no };
            const controls = [...form.elements]; controls.forEach((control) => { control.disabled = true; });
            try {
              await editState.run(async () => { await api.changeReport(id, "amendments", payload, etag); editState.saved(); });
              navigate(`/app/doctor/reports/${id}`);
            } catch { form.prepend(alertBox("Correzione non completata. Le modifiche restano nell’editor.", "danger")); }
            finally { controls.forEach((control) => { control.disabled = false; }); }
          };
          content.append(form);
        }
      } else if (["FINAL", "AMENDED"].includes(report.status)) content.append(link(`/app/doctor/reports/${id}/amend`, "Crea correzione"));
      body.replaceChildren(content);
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
    }
  };
  load();
  return node;
}

export function doctorReports(args) { return doctorReportsPage(args); }
export function doctorReportDetail(args) { return doctorReportDetailPage(args); }
export function doctorAccesses(args) { return doctorAccessesPage(args); }
export function doctorPatients(args) { return doctorPatientsPage(args); }
