/** C06 Nurse contracts: the production nurse-pages module rendered inside the real staff shell with controlled
 * synthetic data and the recording fake API of the C05 Doctor contracts (no backend, no database). */
import { encounter, fakeApi, patient, routed } from "/__doctor__.mjs";

const page = (items) => ({ payload: { items, links: {}, total: items.length } });

/** A synthetic observation in the shape of the server DTO (observation_dict). */
export const obs = (id, code, display, value, effectiveAt, extra = {}) => ({ public_id: id, code, display, value_type: "QUANTITY",
  value_numeric: value, value_text: null, value_boolean: null, unit_code: "mmHg", effective_at: effectiveAt, recorded_at: effectiveAt,
  status: "FINAL", version: 1, encounter_public_id: "e1", replaces_public_id: null, superseded_by_public_id: null,
  correction_reason_code: null, encounter_invalidated: false, is_current: true, ...extra });

/** Mount a Nurse route. options.observations replaces the dossier observations; options.scope sets the task scope. */
export async function mountNurse(view, options = {}) {
  const shells = await import("/js/shells.mjs");
  const pages = await import("/js/nurse-pages.mjs");
  // options.startsAt (C06-A11Y-01 contract): an access starting now, so «Oggi» lists it; default: the fixed fixture date.
  const enc = { ...encounter(options.status || "IN_PROGRESS", options.startsAt), task_scope: options.scope || "VITAL_SIGNS" };
  const dossier = { observations: options.observations || [], allergies: options.allergies || [], problems: [], medications: [], patient };
  const state = { encounter: enc, dossier, encounters: [enc], ops: [...(options.pendingOps || [])] };
  const api = fakeApi(state);
  // C06 ADR-049 Rev2 (fixture extension for the Nurse editor): issuance refuses a second unsettled token of the same
  // operation and target with 409 OPERATION_PENDING (as the server); a write consumes its token (COMPLETED until it is
  // acknowledged). options.writes[i] scripts the i-th write: "ok" | "lost" (committed, response lost) | "<status>[:CODE]"
  // (refused, nothing written). options.ackFailures: the first n acknowledgements fail (network). options.issueConflictOnce:
  // another tab of the same account obtains a token just before the first issue of this page.
  const rec = (name, impl) => (...args) => { window.__calls.push([name, ...args]); return impl(...args); };
  const reject = (status, code, details = {}) => Promise.reject(Object.assign(new Error(`HTTP ${status}`), { status, code, details }));
  let writes = 0, acks = 0, issues = 0;
  api.issueOperation = rec("issueOperation", (body) => {
    issues += 1;
    // C06.1 review FE-7: options.issueErrorAt = [n, "<status>[:CODE]"]: the n-th issue is refused (e.g. 401 session expired).
    if (options.issueErrorAt && issues === options.issueErrorAt[0]) { const [status, code] = options.issueErrorAt[1].split(":"); return reject(Number(status), code); }
    if (issues === (options.issueConflictAt || (options.issueConflictOnce ? 1 : 0))) state.ops.push({ operation_id: "op-other-tab", key: "op_other", ...body, status: "NOT_EXECUTED", created_at: "2026-11-08T10:01:00Z" });
    const blocking = state.ops.filter((row) => !row.settled && row.status !== "CANCELLED" && row.operation === body.operation && row.target_public_id === body.target_public_id);
    if (blocking.length) return reject(409, "OPERATION_PENDING", { operation_ids: blocking.map((row) => row.operation_id) });
    const n = state.ops.length + 1;
    const row = { operation_id: `op-${n}`, key: `op_fixture${String(n).padStart(37, "0")}`, ...body, status: "NOT_EXECUTED", created_at: "2026-11-08T10:00:00Z" };
    state.ops.push(row); return Promise.resolve(row);
  });
  api.acknowledgeOperation = rec("acknowledgeOperation", (id) => {
    acks += 1;
    if (acks <= (options.ackFailures || 0)) return Promise.reject(new TypeError("Failed to fetch"));
    const row = state.ops.find((r) => r.operation_id === id); if (row) row.settled = true; return Promise.resolve({});
  });
  api.createObservation = rec("createObservation", (encounterId, body, key) => {
    window.__writesTotal = (window.__writesTotal || 0) + 1;   // C06.1 FE-7: survives a remount (window.__calls does not)
    const outcome = (options.writes || [])[writes] || "ok"; writes += 1;
    const token = state.ops.find((row) => row.key === key);
    if (!token) return reject(404, "OPERATION_UNKNOWN");
    if (token.status !== "NOT_EXECUTED") return reject(409, "IDEMPOTENCY_CONFLICT");
    if (!["ok", "lost", "nodata"].includes(outcome)) { const [status, code] = outcome.split(":"); return reject(Number(status), code || "VALIDATION_ERROR"); }
    token.status = "COMPLETED";
    const code = (options.codes || []).find((row) => row.public_id === body.clinical_code_public_id) || {};
    const data = obs(`o-${writes}`, code.code || "X", code.display || "Parametro", String(body.value_numeric ?? ""), "2026-11-08T10:30:00Z", { unit_code: body.unit_code });
    if (outcome === "lost") return Promise.reject(new TypeError("Failed to fetch"));
    if (outcome === "nodata") return Promise.resolve({ payload: {}, headers: new Headers() });  // committed; a UI step fails on it
    return Promise.resolve({ payload: { data }, headers: new Headers() });
  });
  // options.encounterError: the encounter read is refused like the server (e.g. "404": the masked answer after the end of the
  // assignment or of the responsible Doctor's care relationship, identical to a nonexistent access).
  // options.encounterErrorAfter: the first n encounter reads succeed, the following ones answer the masked 404.
  if (options.encounterErrorAfter) { const first = api.getEncounter; let reads = 0;
    api.getEncounter = (...args) => (++reads > options.encounterErrorAfter ? (window.__calls.push(["getEncounter", ...args]), reject(404, "RESOURCE_NOT_FOUND")) : first(...args)); }
  if (options.encounterError) api.getEncounter = rec("getEncounter", () => reject(Number(options.encounterError), "RESOURCE_NOT_FOUND"));
  // C06.1 fixture extension. options.encounterList: [{id, patient, startsAt, status?, scope?}] (several accesses, each with its
  // own patient; getEncounter/getDossier answer per id); options.delays: {encounterId: ms} delays that encounter's read
  // (stale response after a switch); options.dossierPatientId: the dossier answers for another patient (identity mismatch).
  if (options.encounterList) {
    const list = options.encounterList.map((row) => ({ ...encounter(row.status || "IN_PROGRESS", row.startsAt), public_id: row.id, patient: row.patient,
      task_scope: row.scope || "VITAL_SIGNS", appointment: { service_name: row.service || "Visita demo", starts_at: row.startsAt } }));
    state.encounters = list;
    api.listEncounters = rec("listEncounters", () => Promise.resolve(page(list)));
    api.getEncounter = rec("getEncounter", (id) => new Promise((resolve) => setTimeout(() => resolve({ payload: { data: list.find((row) => row.public_id === id) },
      headers: new Headers({ ETag: `"encounter:${id}:3"` }) }), (options.delays || {})[id] || 0)));
    api.getDossier = rec("getDossier", (patientId) => Promise.resolve({ ...dossier, patient: { public_id: patientId } }));
    // C08-F (R01-BL-20): starting an access of the list changes its state, as on the server.
    api.startEncounter = rec("startEncounter", (id) => { const row = list.find((item) => item.public_id === id); row.status = "IN_PROGRESS"; return Promise.resolve({}); });
  }
  // C08-F: options.fail = { method: "<status>[:CODE]" | "network" } and options.hold = [method], as in the Doctor fixture.
  for (const [name, kind] of Object.entries(options.fail || {})) api[name] = rec(name, () => kind === "network" ? Promise.reject(new TypeError("Failed to fetch")) : reject(Number(kind.split(":")[0]), kind.split(":")[1] || "UNKNOWN_ERROR"));
  window.__held = {}; window.__release = (name) => { (window.__held[name] || []).forEach((resolve) => resolve()); window.__held[name] = []; };
  for (const name of options.hold || []) { const original = api[name]; api[name] = (...args) => new Promise((resolve) => { (window.__held[name] ||= []).push(resolve); }).then(() => original(...args)); }
  // C06.1 review: options.dossierNoPatient: the dossier carries no patient id (fail closed); options.listError: the summary
  // list used for the homonym check fails on the encounter route.
  if (options.dossierNoPatient) api.getDossier = rec("getDossier", () => Promise.resolve({ ...dossier, patient: {} }));
  if (options.listError) api.listEncounters = rec("listEncounters", () => reject(503, "SERVICE_UNAVAILABLE"));
  if (options.dossierPatientId) api.getDossier = rec("getDossier", () => Promise.resolve({ ...dossier, patient: { public_id: options.dossierPatientId } }));
  api.listClinicalCodes = (...args) => { window.__calls.push(["listClinicalCodes", ...args]); return Promise.resolve(page(options.codes || [])); };
  window.__state = state; window.__api = api;
  // C06.1 BQ-06: options.user / options.userRole change the account / role of the session (default: the same Nurse).
  const session = { principal: { public_id: options.user || "u-nurse-1", display_name: "Infermiera QA", email: "nurse@demo.example.com" },
    active_role: { role_code: "NURSE", role_display_name: "Infermiere", user_role_public_id: options.userRole || "ur-nurse-1" }, organization: { name: "Organizzazione demo" }, location: { name: "Sede demo" } };
  const store = { hasCapability: () => true };
  const path = view === "today" ? "/app/nurse/today" : "/app/nurse/encounters/e1";
  const leave = await routed(path, options.router) || {};
  const content = {
    encounter: () => pages.nurseEncounterPage({ ...leave, api, session, id: "e1" }),
    today: () => pages.nurseTodayPage({ ...leave, api, session }),
  }[view]();
  let status = document.querySelector("#route-status");
  if (!status) { status = Object.assign(document.createElement("div"), { id: "route-status", className: "sr-only" }); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); document.body.prepend(status); }
  status.textContent = "";
  document.querySelector("#app").replaceChildren(shells.staffShell({ session, store, api, path, content, logout: () => {} }));
  await document.fonts.ready;
}
