/** C07 Health Manager contracts: the production governance-pages module rendered inside the real staff shell with
 * controlled synthetic data and a recording fake API (no backend, no database). Synthetic names only. */

const wrap = (items, extra = {}) => ({ payload: { items, links: {}, total: items.length, ...extra } });
// "unreadable:201" = the server answered 2xx (the write is committed) but the body could not be read (api-client bodyUnreadable).
const reject = (kind) => kind === "network"
  ? Promise.reject(new TypeError("Failed to fetch"))
  : String(kind).startsWith("unreadable:")
  ? Promise.reject(Object.assign(new Error("unreadable 2xx"), { status: Number(String(kind).split(":")[1]), bodyUnreadable: true }))
  : Promise.reject(Object.assign(new Error(`HTTP ${kind}`), { status: Number(String(kind).split(":")[0]), code: String(kind).split(":")[1] || "UNKNOWN_ERROR" }));

const romeDay = (instant = new Date()) => new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Rome" }).format(instant);
const shiftDay = (day, days) => { const [y, m, d] = day.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10); };
const inDays = (days) => new Date(Date.now() + days * 86400000).toISOString();

/** Synthetic practitioners: one expired credential, one expiring in 10 days, one valid for 200 days, one without. */
export function practitioners() {
  const today = romeDay();
  const p = (id, name, credentials, extra = {}) => ({ public_id: id, display_name: name, employee_code: `EMP-${id}`, status: "ACTIVE", staff_status: "ACTIVE",
    registration_scheme: "ALBO", registration_number: `N-${id}`, roles: [{ specialty: "Cardiologia", location: "Sede Uno" }], services: [], credentials, ...extra });
  const c = (validUntil, status = "VALID") => ({ issuer: "Ordine", credential_number: "X", valid_from: "2025-01-01", valid_until: validUntil, status, verified: true });
  return [p("pr1", "Daria Dimostrativa", [c(shiftDay(today, -5), "EXPIRED")]), p("pr2", "Elio Esempio", [c(shiftDay(today, 10))]),
    p("pr3", "Fabio Fittizio", [c(shiftDay(today, 200))]), p("pr4", "Gaia Generica", [])];
}

/** Synthetic care relationships: only the first one is an ACTIVE LONGITUDINAL relationship ending within 30 days. */
export function careRows() {
  const r = (id, scope, status, until, extra = {}) => ({ public_id: id, patient: { public_id: `pt-${id}`, display_name: `Paziente Riservato ${id}`, date_of_birth: "1980-01-01" },
    practitioner: { public_id: "pr2", display_name: "Elio Esempio" }, scope, scope_level: "LOCATION", location_public_id: "loc1", source: "MANUAL", status,
    valid_from: inDays(-30), valid_until: until, version: 3, ...extra });
  return [r("c1", "LONGITUDINAL", "ACTIVE", inDays(5)), r("c2", "LONGITUDINAL", "ACTIVE", inDays(40)), r("c3", "LONGITUDINAL", "REVOKED", inDays(5)),
    r("c4", "FOLLOW_UP", "ACTIVE", inDays(5)), r("c5", "LONGITUDINAL", "ACTIVE", inDays(-1))];
}

export function notices() {
  return [{ public_id: "pn1", version_code: "V1", title: "Informativa uno", body: "Testo uno", status: "PUBLISHED", published_at: "2026-10-01T08:00:00Z", retired_at: null, version: 2 },
    { public_id: "pn2", version_code: "V2", title: "Informativa due", body: "Testo due", status: "DRAFT", published_at: null, retired_at: null, version: 1 }];
}

const APPOINTMENTS = { BOOKED: 4, CHECKED_IN: 1, FULFILLED: 3, CANCELLED: 2, NO_SHOW: 0 };

/** Mount a Health Manager route.
 * options.fail = { method: "412" | "409:CODE" | "network" } rejects every call; options.failOnce rejects only the first one;
 * options.failAfter = { method: [n, kind] } lets the first n calls succeed and rejects the later ones;
 * options.capabilities = [..] limits store.hasCapability (default: every HM capability);
 * options.noticeList = [public_id..] limits the privacy list page to those versions (the version in force can be off-page);
 * options.appointmentCounts / options.careCounts replace the aggregate bodies verbatim (EXT-C07-04 malformed values);
 * options.locationsTotal replaces the total of the locations list; options.guardRoute mounts through managerPageGuard;
 * options.delays = { method: [ms, ms, ..] } delays the n-th call of a method (RV-C07-07 F2 out-of-order answers);
 * options.failSequence = { method: [null | "409:CODE" | "network", ..] } rejects the n-th call of a method (R01-C);
 * options.impactSequence = [counts, ..] answers the n-th impact preview (the last one repeats); options.impactStatus the same for
 * the status; options.siteRows = the rows of the minimal projection of a site (R01-E).
 * options.appointmentCountsBySite = { "": {..counts}, loc1: {..counts} } answers the appointment aggregate per site. */
export async function mountManager(view, options = {}) {
  const shells = await import("/js/shells.mjs");
  const pages = await import("/js/governance-pages.mjs");
  window.__calls = [];
  const state = { rules: [{ kind: "template", public_id: "tp1", status: "ACTIVE", version: 1, location: { public_id: "loc1", name: "Sede Uno" },
      practitioner: { public_id: "pr2", name: "Elio Esempio" }, service_name: null, weekday: 0, local_start: "08:00:00", local_end: "12:00:00",
      valid_from: "2026-09-01", valid_until: "2027-12-31" },
    { kind: "template", public_id: "tp2", status: "INACTIVE", version: 2, location: { public_id: "loc1", name: "Sede Uno" },
      practitioner: { public_id: "pr3", name: "Fabio Fittizio" }, service_name: null, weekday: 1, local_start: "14:00:00", local_end: "18:00:00",
      valid_from: "2026-09-01", valid_until: "2027-12-31" }],
    notices: options.notices || notices(), practitioners: options.siteRows || options.practitioners || practitioners(), care: options.care || careRows(), appointments: { ...APPOINTMENTS, ...(options.appointments || {}) } };
  window.__state = state;
  // C08-E: the structure rows are stateful, so that a command and the list read after it agree.
  Object.assign(state, {
    locations: [{ public_id: "loc1", name: "Sede Uno", code: "S1", status: "ACTIVE", address: "Via Uno", version: 1 }],
    rooms: [{ public_id: "r1", name: "Stanza 1", code: "R1", room_type: "GENERAL", status: "ACTIVE", location_name: "Sede Uno" }, { public_id: "r2", name: "Stanza 2", code: "R2", room_type: "GENERAL", status: "ACTIVE", location_name: "Sede Uno" }].map((row) => ({ version: 1, ...row })),
    services: [{ code: "SV1", name: "Visita dimostrativa", specialty: "Cardiologia", duration_minutes: 30, price_amount: "0.00", price_currency: "EUR", status: "ACTIVE" },
      { code: "SV2", name: "Controllo dimostrativo", specialty: "Cardiologia", duration_minutes: 20, price_amount: null, price_currency: null, status: "ACTIVE" }].map((row, i) => ({ public_id: `sv${i + 1}`, version: 1, ...row })),
    staff: options.staff || Array.from({ length: 30 }, (_, i) => ({ first_name: "Persona", last_name: `Demo ${i + 1}`, employee_code: `E${i + 1}`, status: "ACTIVE" })).map((row, i) => ({ public_id: `st${i + 1}`, ...row })),
  });
  const allowedHas = (code) => (options.capabilities || ["organization.read", "catalog.manage", "staff.read"]).includes(code);
  // options.hold = [method]: the call waits for window.__release(method), as in the Doctor and Nurse fixtures.
  window.__held = {}; window.__release = (name) => { (window.__held[name] || []).splice(0).forEach((resolve) => resolve()); };
  const rec = (name, impl) => (options.hold?.includes(name) ? (...args) => new Promise((resolve) => { (window.__held[name] ||= []).push(resolve); }).then(() => answer(name, impl)(...args)) : answer(name, impl));
  const answer = (name, impl) => (...args) => {
    window.__calls.push([name, ...args]);
    if (options.fail?.[name]) return reject(options.fail[name]);
    if (options.failOnce?.[name]) { const kind = options.failOnce[name]; delete options.failOnce[name]; return reject(kind); }
    const planned = options.failSequence?.[name]?.[window.__calls.filter((c) => c[0] === name).length - 1];
    const wait = options.delays?.[name]?.[window.__calls.filter((c) => c[0] === name).length - 1];
    if (planned) return wait ? new Promise((resolve) => setTimeout(resolve, wait)).then(() => reject(planned)) : reject(planned);
    if (options.failAfter?.[name]) { const [ok, kind] = options.failAfter[name]; if (window.__calls.filter((c) => c[0] === name).length > ok) return reject(kind); }
    // C07 final N5: the server commits the write and the answer is then lost (the state changes, the caller sees the failure).
    if (options.failCommitted?.[name]) return Promise.resolve(impl(...args)).then(() => reject(options.failCommitted[name]));
    if (wait) return new Promise((resolve) => setTimeout(resolve, wait)).then(() => impl(...args));
    return impl(...args);
  };
  const paged = (rows, page, size = 25) => { const start = (page - 1) * size; const items = rows.slice(start, start + size);
    return { payload: { items, links: start + size < rows.length ? { next: `?page=${page + 1}` } : {}, total: rows.length } }; };
  const api = {
    governanceOrganization: rec("governanceOrganization", async () => ({ public_id: "org1", name: "Organizzazione demo", code: "ORG", status: "ACTIVE" })),
    governanceLocations: rec("governanceLocations", async () => wrap(state.locations.map((row) => ({ ...row })),
      "locationsTotal" in options ? { total: options.locationsTotal } : {})),
    governanceRooms: rec("governanceRooms", async () => wrap(state.rooms.map((row) => ({ ...row })))),
    governanceServices: rec("governanceServices", async () => wrap(state.services.map((row) => ({ ...row })))),
    listSpecialties: rec("listSpecialties", async () => wrap([{ public_id: "sp1", name: "Cardiologia" }, { public_id: "sp2", name: "Dermatologia" }])),
    governancePractitioners: rec("governancePractitioners", async (page = 1, filters = {}) => paged(state.practitioners.filter((row) => (row.status === "ARCHIVED") === Boolean(filters.archived)), page, options.pageSize || 25)),
    listStaff: rec("listStaff", async (page = 1, size = 25, filters = {}) => paged(state.staff.filter((row) => (row.status === "ARCHIVED") === Boolean(filters.archived)), page)),
    listAppointments: rec("listAppointments", async (values = {}) => ({ payload: { items: [], links: {}, total: state.appointments[values.status] ?? 0 } })),
    // DEC-C07-17: server-side aggregates (counts only), shaped like GET /governance/appointment-counts and /care-relationship-counts.
    governanceAppointmentCounts: rec("governanceAppointmentCounts", async (localDate, site = "") => options.appointmentCountsBySite
      ? { local_date: localDate, counts: options.appointmentCountsBySite[site] }
      : options.appointmentCounts
      ?? { local_date: localDate, counts: { ...state.appointments }, total: Object.values(state.appointments).reduce((a, b) => a + b, 0) }),
    governanceCareRelationshipCounts: rec("governanceCareRelationshipCounts", async () => options.careCounts ?? { horizon_days: 30,
      longitudinal_expiring: state.care.filter((r) => r.scope === "LONGITUDINAL" && r.status === "ACTIVE" && Date.parse(r.valid_until) > Date.now()
        && Date.parse(r.valid_until) <= Date.now() + 30 * 86400000).length }),
    // options.careAfter: the rows every re-read returns after the first list (C07 final N5 "cannot reconcile").
    governanceCareRelationships: rec("governanceCareRelationships", async (page = 1) => paged(options.careAfter && window.__calls.filter((c) => c[0] === "governanceCareRelationships").length > 1
      ? options.careAfter : state.care, page, options.pageSize || 25)),
    // C07 final EXT-C07-05: server-side credential and structure aggregates (counts only), shaped like the endpoints.
    governanceCredentialCounts: rec("governanceCredentialCounts", async () => options.credentialCounts ?? await (async () => {
      const summary = (await import("/js/manager-logic.mjs")).credentialSummary(state.practitioners);   // same rule as the server (c07f_credential_cases.json)
      return { horizon_days: 30, total: state.practitioners.length, counts: { expired: summary.expired, expiring: summary.expiring,
        not_in_force: summary.notInForce, unverified: summary.unverified, without: summary.without } }; })()),
    governanceStructureCounts: rec("governanceStructureCounts", async () => options.structureCounts ?? Object.fromEntries([
      allowedHas("organization.read") && ["locations", "locationsTotal" in options ? options.locationsTotal : 1], allowedHas("organization.read") && ["rooms", 2],
      allowedHas("catalog.manage") && ["services", 2], allowedHas("staff.read") && ["practitioners", state.practitioners.length]].filter(Boolean))),
    governancePrivacyNotices: rec("governancePrivacyNotices", async () => wrap(state.notices.filter((row) => !options.noticeList || options.noticeList.includes(row.public_id)).map((row) => ({ ...row })))),
    getCurrentPrivacyNotice: rec("getCurrentPrivacyNotice", async () => { const row = state.notices.find((item) => item.status === "PUBLISHED");
      return row ? { public_id: row.public_id, version_code: row.version_code, title: row.title, body: row.body, published_at: row.published_at } : null; }),
    publishPrivacyNotice: rec("publishPrivacyNotice", async (id) => {
      const now = new Date().toISOString();
      for (const row of state.notices) if (row.status === "PUBLISHED") Object.assign(row, { status: "RETIRED", retired_at: now, version: row.version + 1 });
      const row = state.notices.find((item) => item.public_id === id);
      Object.assign(row, { status: "PUBLISHED", published_at: now, version: row.version + 1 });
      return { payload: { data: { public_id: row.public_id, version_code: row.version_code, status: row.status, version: row.version } }, headers: new Headers() };
    }),
    createPrivacyNotice: rec("createPrivacyNotice", async () => ({ public_id: "pn3" })),
    // C07 DEC-C07-05: availability rules, impact preview (counts only, ETag) and deactivation.
    listAvailabilityRules: rec("listAvailabilityRules", async (filters = {}) => ({ payload: { items: state.rules.filter((r) => r.kind === (filters.kind || "template")),
      links: {}, total: state.rules.filter((r) => r.kind === (filters.kind || "template")).length, page: 1, page_size: 25, timezone: "Europe/Rome" } })),
    availabilityRuleImpact: rec("availabilityRuleImpact", async (kind, id) => { const row = state.rules.find((r) => r.public_id === id);
      return { payload: { data: { kind, public_id: id, status: row.status, version: row.version, conflicts: options.conflicts ?? 2 } },
        headers: new Headers({ ETag: `"availability-${kind}:${id}:${row.version}"` }) }; }),
    deactivateAvailabilityRule: rec("deactivateAvailabilityRule", async (kind, id) => { const row = state.rules.find((r) => r.public_id === id);
      Object.assign(row, { status: kind === "closure" ? "REVOKED" : kind === "block" ? "CANCELLED" : "INACTIVE", version: row.version + 1 });
      return { payload: { data: { kind, public_id: id, status: row.status, version: row.version, conflicts: options.conflicts ?? 2 } }, headers: new Headers() }; }),
    // C07 DEC-C07-06: practitioner deactivation impact (counts only, ETag) and lifecycle transition.
    lifecycleImpact: rec("lifecycleImpact", async (resource, id) => { const row = state[resource].find((r) => r.public_id === id);
      const nth = (values) => values?.[Math.min(window.__calls.filter((c) => c[0] === "lifecycleImpact").length, values.length) - 1];
      return { payload: { data: { resource_type: resource, public_id: id, status: nth(options.impactStatus) || row.status, version: row.version || 1,
        counts: nth(options.impactSequence) || options.impactCounts || { future_appointments: 3, open_encounters: 1, active_care_relationships: 2, nurse_assignments: 1, own_participations: 0 } } },
        headers: new Headers({ ETag: `"${resource === "staff" ? "staff" : "practitioner"}:${id}:${row.version || 1}"` }) }; }),
    changeLifecycle: rec("changeLifecycle", async (resource, id, action) => { const row = state[resource].find((r) => r.public_id === id);
      Object.assign(row, { status: { inactivate: "INACTIVE", activate: "ACTIVE", archive: "ARCHIVED", restore: "INACTIVE" }[action] || row.status, version: (row.version || 1) + 1 });
      return { payload: { data: { resource_type: resource, public_id: id, status: row.status, version: row.version } }, headers: new Headers() }; }),
    changeServiceStatus: rec("changeServiceStatus", async (id, etag, status) => { const row = state.services.find((r) => r.public_id === id); Object.assign(row, { status, version: row.version + 1 });
      return { payload: { data: { public_id: id, status, version: row.version } }, headers: new Headers() }; }),
    createLocation: rec("createLocation", async (body) => { const row = { public_id: `loc${state.locations.length + 1}`, version: 1, status: "ACTIVE", ...body }; state.locations.push(row); return row; }),
    createRoom: rec("createRoom", async (body) => { const row = { public_id: `r${state.rooms.length + 1}`, version: 1, status: "ACTIVE", location_name: "Sede Uno", ...body }; state.rooms.push(row); return row; }),
    createService: rec("createService", async (body) => { const row = { public_id: `sv${state.services.length + 1}`, version: 1, specialty: "Cardiologia", price_currency: "EUR", ...body, status: "DRAFT" }; state.services.push(row); return row; }),
    createCareRelationship: rec("createCareRelationship", async () => ({ public_id: "c9" })),
    revokeCareRelationship: rec("revokeCareRelationship", async (id) => { const row = state.care.find((r) => r.public_id === id);
      if (row) Object.assign(row, { status: "REVOKED", version: row.version + 1 });
      return { public_id: id }; }),
  };
  window.__api = api;
  const allowed = options.capabilities || ["organization.read", "organization.manage", "catalog.read", "catalog.manage", "staff.read", "staff.manage", "privacy.notice.manage", "care_relationship.manage", "appointment.manage"];
  const store = { hasCapability: (code) => allowed.includes(code) };
  const session = { capabilities: allowed, principal: { public_id: "u-hm-1", display_name: "Direzione QA", email: "hm@demo.example.com" }, active_role: { role_code: "HEALTH_MANAGER", role_display_name: "Direzione sanitaria" },
    workplace: { organization_name: "Organizzazione demo", location_name: options.orgWide ? null : "Sede Uno" } };
  const factory = { overview: pages.governanceOverview, privacy: pages.governancePrivacy, care: pages.governanceCareRelationships, services: pages.governanceServices,
    practitioners: pages.governancePractitioners, staff: pages.governanceStaff, locations: pages.governanceLocationsRooms,
    availability: (await import("/js/governance-availability.mjs")).governanceAvailability }[view];
  const shared = { api, store, session, navigate: (path) => { window.__navigated = path; }, setLeaveGuard: () => {}, signal: new AbortController().signal };
  const content = (options.guardRoute && pages.managerPageGuard(options.guardRoute, store)) || factory(shared);
  document.querySelector("#app").replaceChildren(shells.staffShell({ session, store, api: {}, path: `/app/manager/${view}`, logout: () => {}, content }));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

export const helpers = { romeDay, shiftDay };
