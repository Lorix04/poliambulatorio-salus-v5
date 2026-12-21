/** C05 Doctor contracts: production modules rendered with controlled synthetic data and a recording fake API.
 * No backend, no database. window.__calls records every API call the page makes. */
const empty = () => ({ payload: { items: [], links: {}, total: 0 } });
const page = (items) => ({ payload: { items, links: {}, total: items.length } });
const romeDay = (date) => new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome" }).format(date);
const at = (hours, minutes = 0) => { const d = new Date(); d.setHours(hours, minutes, 0, 0); return d.toISOString(); };

export const patient = { public_id: "p1", display_name: "Gaia QA", date_of_birth: "1984-03-12" };
export function encounter(status = "IN_PROGRESS", startsAt = "2026-11-08T10:00:00Z") {
  return { public_id: "e1", status, version: 3, patient, appointment: { service_name: "Visita demo", starts_at: startsAt }, location: { name: "Sede demo" } };
}
const observation = (id, display, value, extra = {}) => ({ public_id: id, code: id.toUpperCase(), display, value_type: "QUANTITY", value_numeric: value, value_text: null, value_boolean: null, unit_code: "mmHg", effective_at: "2026-11-08T10:05:00Z", recorded_at: "2026-11-08T10:05:00Z", status: "FINAL", version: 1, encounter_public_id: "e1", replaces_public_id: null, superseded_by_public_id: null, correction_reason_code: null, encounter_invalidated: false, is_current: true, ...extra });
// C05.2: allergy rows use `status` like the server DTO (assertion_dict); `clinical_status` is the create payload field.
export function dossier({ allergy = true, invalidatedObservation = false, textObservation = false, sourceInvalidated = false, lastValid = false } = {}) {
  const observations = [observation("o1", "Pressione sistolica", "120")];
  // RV-FE F6: a Nurse free-text note recorded in this encounter (value_type TEXT).
  if (textObservation) observations.push(observation("o4", "Note infermieristiche", null, { value_type: "TEXT", value_text: "Paziente collaborante", unit_code: null }));
  if (invalidatedObservation) observations.push(observation("o2", "Pressione diastolica", "95", { status: "ENTERED_IN_ERROR", is_current: false, correction_reason_code: "DATA_ENTRY_ERROR" }));
  observations.push(observation("o3", "Frequenza cardiaca", "70", { encounter_public_id: "other-encounter" }));
  // C05.1 BR-02 option C: an older definitive value of the invalidated parameter (history, never current).
  if (lastValid) observations.push(observation("o6", "Pressione diastolica", "82", { code: "O2", effective_at: "2026-11-01T09:30:00Z", recorded_at: "2026-11-01T09:30:00Z", encounter_public_id: "other-encounter" }));
  // C05 browser QA CH-F7: a value recorded in an access later invalidated («Da accesso invalidato» badge).
  if (sourceInvalidated) observations.push(observation("o5", "Saturazione", "97", { unit_code: "%", encounter_public_id: "other-encounter", encounter_invalidated: true, is_current: false }));
  return { observations, allergies: allergy ? [{ public_id: "a1", display: "Penicillina", assertion: "PRESENT", status: "ACTIVE", verification_required: false, source_encounter_invalidated: false, recorded_at: "2026-11-08T10:00:00Z" }] : [], problems: [], medications: [],
    // C05.2 A–D dialog: the dossier carries the patient identity repeated in the action dialog (RV04 CS-A11).
    patient: { public_id: "p1", first_name: "Gaia", last_name: "QA", date_of_birth: "1984-03-12" } };
}
export function report(status = "DRAFT", body = "Anamnesi\nRiga uno\nRiga due\nConclusioni\nTerapia:\n- farmaco A") {
  const versions = [{ public_id: "v1", version_no: 1, status: status === "DRAFT" ? "DRAFT" : "FINAL", body, documents: [], provenance: { recorded_at: "2026-11-08T11:00:00Z" } }];
  if (status === "AMENDED") versions.push({ public_id: "v2", version_no: 2, status: "AMENDED", body: body + "\nIntegrazione", documents: [], provenance: { recorded_at: "2026-11-09T09:00:00Z", reason_code: "ADDENDUM" } });
  // C05.1 CS-10: staff list rows carry patient identity, author and current version number.
  return { public_id: "r1", status, version: 2, report_type: "VISIT_REPORT", encounter_public_id: "e1", created_at: "2026-11-08T11:00:00Z", versions,
    patient: { public_id: "p1", first_name: "Gaia", last_name: "QA", date_of_birth: "1984-03-12" },
    author: { display_name: "Dottoressa QA", is_self: true }, version_no: versions.length };
}

/** A recording fake API; `overrides` replaces single methods (e.g. to reject with a status). */
export function fakeApi(state, overrides = {}) {
  const calls = (window.__calls = []);
  const record = (name, result) => (...args) => { calls.push([name, ...args]); return typeof result === "function" ? result(...args) : Promise.resolve(result); };
  const etag = (kind, id, version) => new Headers({ ETag: `"${kind}:${id}:${version}"` });
  const api = {
    listNotifications: record("listNotifications", empty()),
    listEncounters: record("listEncounters", page(state.encounters || [state.encounter])),
    getEncounter: record("getEncounter", () => Promise.resolve({ payload: { data: state.encounter }, headers: etag("encounter", "e1", state.encounter.version) })),
    getDossier: record("getDossier", () => Promise.resolve(state.dossier)),
    listReports: record("listReports", () => Promise.resolve(page(state.reports || (state.report ? [state.report] : [])))),
    getReport: record("getReport", () => Promise.resolve({ payload: { data: structuredClone(state.report) }, headers: etag("report", state.report?.public_id || "r1", state.report?.version ?? 2) })),
    // C05.2: options.nurseOptions lists assignable nurses (synthetic).
    listNurseOptions: record("listNurseOptions", page(state.nurseOptions || [])),
    assignNurse: record("assignNurse", {}),
    endNurseAssignment: record("endNurseAssignment", {}),
    // C05.2-final review N3 (documented fixture extension): options.nurseAssignments lists active assignments (synthetic).
    listNurseAssignments: record("listNurseAssignments", () => Promise.resolve(page(state.nurseAssignments || []))),
    // R01-BL-17 (documented fixture extension): options.moreCodes adds one synthetic code for problems and one for medications.
    listClinicalCodes: record("listClinicalCodes", page([{ public_id: "c-allergy", category: "ALLERGY", display: "Penicillina" }, { public_id: "c-obs", category: "VITAL", display: "Pressione sistolica" },
      ...(state.moreCodes ? [{ public_id: "c-problem", category: "PROBLEM", display: "Voce problema QA" }, { public_id: "c-medication", category: "MEDICATION", display: "Voce farmaco QA" }] : [])])),
    createClinicalAssertion: record("createClinicalAssertion", {}),
    // C05.2 §9: options.replayed makes the create answer like an idempotent replay of a record now in `replayed` status.
    createObservation: record("createObservation", () => Promise.resolve(state.replayed ? { payload: { data: { public_id: "o1", status: state.replayed } }, headers: new Headers({ "Idempotency-Replayed": "true" }) } : {})),
    // C05.2 ADR-048 A–D. options.assessLost: the command commits but its response is lost (412 on the caller's side
    // after the state already changed), so the page must re-read and reconcile instead of resending.
    assessAssertion: record("assessAssertion", (encounterId, kind, id, action, body) => {
      // options.assessStale: another session made a DIFFERENT change (resolution) before this write: 412, nothing applied.
      // C05.2-final EXT-C052-01: the history entry carries the version it produced and whether the reader is its author.
      if (state.assessStale) {
        state.dossier = { ...state.dossier, [kind]: state.dossier[kind].map((row) => row.public_id !== id ? row : { ...row, version: row.version + 1, status: "RESOLVED",
          history: [...(row.history || []), { operation: "RESOLVE", target_version: row.version + 1, actor: { display_name: "Altro Medico", is_self: false }, recorded_at: "2026-11-08T10:20:00Z", effective_at: "2026-11-08T09:00:00Z" }] }) };
        return Promise.reject(Object.assign(new Error("HTTP 412"), { status: 412, code: "PRECONDITION_FAILED" }));
      }
      if (!state.assessLost) return Promise.resolve({});
      state.dossier = { ...state.dossier, [kind]: state.dossier[kind].map((row) => row.public_id !== id ? row : { ...row, version: row.version + 1,
        verification_status: body.outcome, history: [...(row.history || []), { operation: "VERIFY", to_verification: body.outcome, method_code: body.method_code, target_version: row.version + 1, actor: { display_name: "Dottoressa QA", is_self: true }, recorded_at: "2026-11-08T10:30:00Z", effective_at: "2026-11-08T10:30:00Z" }] }) };
      return Promise.reject(Object.assign(new Error("HTTP 412"), { status: 412, code: "PRECONDITION_FAILED" }));
    }),
    correctObservation: record("correctObservation", {}),
    enterObservationInError: record("enterObservationInError", {}),
    enterEncounterInError: record("enterEncounterInError", {}),
    completeEncounter: record("completeEncounter", {}),
    startEncounter: record("startEncounter", {}),
    // R01-A (documented fixture adaptation): the report commands behave like app/v2/reports/service.py mutate: If-Match
    // against the current version (412), the version advances by one, the answer carries the new ETag and the summary.
    changeReport: record("changeReport", (id, action, body, ifMatch) => {
      const row = state.report;
      const fail = (status, code) => Promise.reject(Object.assign(new Error(`HTTP ${status}`), { status, code }));
      if (ifMatch !== `"report:${id}:${row.version ?? 2}"`) return fail(412, "PRECONDITION_FAILED");
      const versions = structuredClone(row.versions); const last = versions.at(-1); let status = row.status;
      if (action === "draft" || action === "finalize") {
        if (row.status !== "DRAFT" || (action === "finalize" && !last.body.trim())) return fail(409, "INVALID_STATE_TRANSITION");
        if (action === "draft") last.body = body.body; else { last.status = "FINAL"; status = "FINAL"; }
      } else if (action === "amendments") {
        versions.push({ ...last, public_id: `v${last.version_no + 1}`, version_no: last.version_no + 1, status: "AMENDED", body: body.body, documents: [] }); status = "AMENDED";
      } else status = "ENTERED_IN_ERROR";
      state.report = { ...row, versions, status, version: (row.version ?? 2) + 1 };
      return Promise.resolve({ payload: { data: { public_id: id, status, version: state.report.version, report_type: row.report_type } }, headers: etag("report", id, state.report.version) });
    }),
    createReport: record("createReport", { payload: { data: { public_id: "r2" } } }),
    uploadDocument: record("uploadDocument", () => { state.report = { ...state.report, versions: state.report.versions.map((v, i, all) => i === all.length - 1 ? { ...v, documents: [{ public_id: "d1", kind: "CLINICAL", category: "REPORT", status: "AVAILABLE", version: 1, file_name: "document.pdf", mime_type: "application/pdf", size_bytes: 2048, created_at: "2026-11-08T11:30:00Z" }] } : v) }; return Promise.resolve({}); }),
    downloadDocument: record("downloadDocument", new Blob(["%PDF-1.4"], { type: "application/pdf" })),
    // C05.2-final ADR-049 (documented fixture adaptation): the Doctor creates now ask the server for an operation token
    // before writing. A minimal in-memory model of /api/v2/operations: issued tokens stay NOT_EXECUTED until the page
    // acknowledges (settled) or cancels them; options.pendingOps seeds earlier unsettled operations of this account.
    issueOperation: record("issueOperation", (body) => {
      const row = { operation_id: `op-${(state.ops.length + 1)}`, key: `op_fixture${String(state.ops.length + 1).padStart(37, "0")}`, ...body, status: "NOT_EXECUTED", created_at: "2026-11-08T10:00:00Z" };
      state.ops.push(row); return Promise.resolve(row);
    }),
    pendingOperations: record("pendingOperations", (target) => Promise.resolve(state.ops.filter((row) => row.target_public_id === target && !row.settled).map(({ key, ...row }) => row))),
    cancelOperation: record("cancelOperation", (id) => { const row = state.ops.find((r) => r.operation_id === id); if (row) { row.settled = true; row.status = "CANCELLED"; } return Promise.resolve({}); }),
    acknowledgeOperation: record("acknowledgeOperation", (id) => { const row = state.ops.find((r) => r.operation_id === id); if (row) row.settled = true; return Promise.resolve({}); }),
  };
  for (const [name, impl] of Object.entries(overrides)) api[name] = record(name, impl);
  return api;
}

/** C08-F (documented fixture extension), options.router: the page under test lives in the PRODUCTION router, entered from
 * another page (so «back» has where to go); any other route replaces the whole page, as app.mjs does. */
export async function routed(path, enabled) {
  window.__router?.destroy(); window.__router = null;
  if (!enabled) return null;
  const { createRouter } = await import("/js/router.mjs");
  let mine = null, live = null;
  history.replaceState({}, "", "/app/doctor/today");
  const other = () => { const next = Object.assign(document.createElement("main"), { id: "main-content", tabIndex: -1 }); next.append(Object.assign(document.createElement("h1"), { textContent: "Altra pagina" }));
    document.querySelector("#app").replaceChildren(next); const region = document.querySelector("#route-status"); if (region) region.textContent = "Pagina Altra pagina"; };
  window.__router = createRouter({ onRoute: (_route, context) => { live = context; if (mine) other(); } });
  await window.__router.start(); await window.__router.navigate(path); mine = live;
  return { setLeaveGuard: mine.setLeaveGuard, holdLeave: mine.holdLeave, confirmLeave: window.__router.confirmLeave, navigate: (...args) => window.__router.navigate(...args), signal: mine.signal };
}

/** Mount a Doctor route inside the real staff shell. */
// C11 mockup 03 (documented fixture extension): options.reportPatch replaces single fields of the synthetic report (body, documents).
export async function mountDoctor(view, options = {}) {
  const shells = await import("/js/shells.mjs");
  const pages = await import("/js/doctor-pages.mjs");
  const state = { encounter: encounter(options.status), dossier: { ...dossier(options), ...(options.allergies ? { allergies: options.allergies } : {}) }, report: options.report ? { ...report(options.report), ...(options.reportPatch || {}) } : null, encounters: options.encounters, reports: options.reports, nurseOptions: options.nurseOptions, nurseAssignments: options.nurseAssignments, replayed: options.replayed, assessLost: options.assessLost, assessStale: options.assessStale, moreCodes: options.moreCodes, ops: [...(options.pendingOps || [])] };
  // options.fail = { methodName: "412" | "409" | "network" }: that method rejects like the real api-client would.
  const rejection = (kind) => kind === "network" ? new TypeError("Failed to fetch") : Object.assign(new Error(`HTTP ${kind}`), { status: Number(String(kind).split(":")[0]), code: String(kind).split(":")[1] || "UNKNOWN_ERROR" });
  const overrides = Object.fromEntries(Object.entries(options.fail || {}).map(([name, kind]) => [name, () => Promise.reject(rejection(kind))]));
  const api = fakeApi(state, overrides);
  // options.failAfter = { methodName: [n, kind] }: the first n calls behave normally, the following ones reject.
  for (const [name, [n, kind]] of Object.entries(options.failAfter || {})) {
    const original = api[name]; let count = 0;
    api[name] = (...args) => (++count > n ? (window.__calls.push([name, ...args]), Promise.reject(rejection(kind))) : original(...args));
  }
  // C05.2-final review N3 (documented fixture extension): options.hold = [methodName]: the call stays pending until the
  // test calls window.__release(methodName), to exercise a click while another write of the panel is in flight.
  window.__held = {};
  window.__release = (name) => { (window.__held[name] || []).forEach((resolve) => resolve()); window.__held[name] = []; };
  for (const name of options.hold || []) {
    const original = api[name];
    api[name] = (...args) => new Promise((resolve) => { (window.__held[name] ||= []).push(resolve); }).then(() => original(...args));
  }
  // C05.2 options.failOnce = { methodName: kind }: only the first call rejects, the following ones behave normally.
  for (const [name, kind] of Object.entries(options.failOnce || {})) {
    const original = api[name]; let failed = false;
    api[name] = (...args) => (failed ? original(...args) : (failed = true, window.__calls.push([name, ...args]), Promise.reject(rejection(kind))));
  }
  // R01-A (documented fixture extension): controls usable after the mount. __hold(name): the next calls wait BEFORE they
  // reach the fake server. __holdResponse(name): the server answers at once, the answer waits (a late, stale response).
  // __loseResponse(name): the next call commits, its response is lost. __failNext(name, kind): the next call is refused.
  // __free(name) ends the hold and lets everything waiting for that name go, in order.
  const gates = { hold: new Set(), response: new Set(), lose: new Set(), fail: new Map() };
  window.__hold = (name) => gates.hold.add(name);
  window.__holdResponse = (name) => gates.response.add(name);
  window.__loseResponse = (name) => gates.lose.add(name);
  window.__failNext = (name, kind) => gates.fail.set(name, kind);
  window.__free = (name) => { gates.hold.delete(name); gates.response.delete(name); window.__release(name); };
  const wait = (name) => new Promise((resolve) => { (window.__held[name] ||= []).push(resolve); });
  for (const name of ["getReport", "getEncounter", "getDossier", "changeReport", "createReport", "createObservation", "createClinicalAssertion"]) {
    const original = api[name];
    api[name] = async (...args) => {
      const kind = gates.fail.get(name);
      if (kind) gates.fail.delete(name);
      const lost = gates.lose.delete(name);
      if (gates.hold.has(name)) await wait(name);
      if (kind) { window.__calls.push([name, ...args]); throw rejection(kind); }   // a held call can also be refused late
      let result, refused = null;
      try { result = await original(...args); } catch (error) { refused = error; }
      if (gates.response.has(name)) await wait(name);
      if (lost) throw new TypeError("Failed to fetch");
      if (refused) throw refused;
      return result;
    };
  }
  window.__state = state;
  const session = { principal: { public_id: options.principal || "u-doctor-1", display_name: "Dottoressa QA", email: "doc@demo.example.com" }, active_role: { role_code: "DOCTOR", role_display_name: "Medico" }, organization: { name: "Organizzazione demo" }, location: { name: "Sede demo" } };
  const store = { hasCapability: () => true };
  const navigate = (path) => { window.__navigated = path; };
  const path = { today: "/app/doctor/today", accesses: "/app/doctor/accesses" }[view] || "/app/doctor/encounters/e1";
  const shared = { api, session, navigate, setLeaveGuard: () => {}, signal: new AbortController().signal, ...(await routed(path, options.router)) };
  const content = {
    today: () => pages.doctorTodayPage({ api }),
    accesses: () => pages.doctorAccessesPage({ api }),
    summary: () => pages.doctorEncounterPage({ ...shared, id: "e1", section: "summary" }),
    observations: () => pages.doctorEncounterPage({ ...shared, id: "e1", section: "observations" }),
    conditions: () => pages.doctorEncounterPage({ ...shared, id: "e1", section: "conditions" }),
    report: () => pages.doctorEncounterPage({ ...shared, id: "e1", section: "report" }),
    detail: () => pages.doctorReportDetailPage({ ...shared, id: "r1" }),
    amend: () => pages.doctorReportDetailPage({ ...shared, id: "r1", amendment: true }),
  }[view]();
  // C05 review RV-1: the live region of index.html, so announcements are asserted (empty at every mount).
  let status = document.querySelector("#route-status");
  if (!status) { status = Object.assign(document.createElement("div"), { id: "route-status", className: "sr-only" }); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); status.setAttribute("aria-atomic", "true"); document.body.prepend(status); }
  status.textContent = "";
  document.querySelector("#app").replaceChildren(shells.staffShell({ session, store, api, path, content, logout: () => {} }));
  await document.fonts.ready;
}

export const helpers = { romeDay, at };
