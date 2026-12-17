/** C08 System Administrator contracts: the production administration modules inside the real administration shell, with
 * synthetic accounts and a recording fake API (no backend, no database). */
const refusal = (kind) => kind === "network" ? Promise.reject(new TypeError("Failed to fetch"))
  : String(kind).startsWith("unreadable:") ? Promise.reject(Object.assign(new Error("unreadable 2xx"), { status: Number(kind.split(":")[1]), bodyUnreadable: true }))
  : Promise.reject(Object.assign(new Error(`HTTP ${kind}`), { status: Number(String(kind).split(":")[0]), code: String(kind).split(":")[1] || "UNKNOWN_ERROR" }));

const ROLES = [["PATIENT", "Paziente"], ["RECEPTION", "Reception"], ["DOCTOR", "Medico"], ["NURSE", "Infermiere"],
  ["HEALTH_MANAGER", "Direzione sanitaria"], ["AUDITOR", "Auditor"], ["SYSADMIN", "Amministratore"]];
const roleName = Object.fromEntries(ROLES);

export function accounts() {
  const account = (id, status, role, extra = {}) => ({ public_id: id, display_name: `Persona ${id}`, email: `${id}@demo.example.com`, employee_code: `QA-${id}`, status,
    version: 1, created_at: "2026-09-12T10:00:00Z", updated_at: "2026-11-08T09:00:00Z", last_access_at: null, active_session_count: 0, invitation: null,
    assignment: { role_code: role, role_name: roleName[role], organization: "Organizzazione demo", organization_code: "ORG", organization_public_id: "org1", location: null, location_code: null, location_public_id: null }, ...extra });
  return [account("u-admin", "ACTIVE", "SYSADMIN", { active_session_count: 1 }), account("u-active", "ACTIVE", "RECEPTION", { active_session_count: 2 }),
    account("u-suspended", "SUSPENDED", "DOCTOR"), account("u-locked", "LOCKED", "NURSE"), account("u-disabled", "DISABLED", "RECEPTION"),
    account("u-invited", "INVITED", "RECEPTION", { invitation: { status: "ISSUED", expires_at: "2099-01-01T10:00:00Z" } }),
    account("u-expired", "INVITED", "DOCTOR", { invitation: { status: "EXPIRED", expires_at: "2026-12-01T10:00:00Z" } }),
    account("u-invited-admin", "INVITED", "SYSADMIN", { invitation: { status: "EXPIRED", expires_at: "2026-12-01T10:00:00Z" } })];
}

export function events() {
  const event = (id, code, outcome, extra = {}) => ({ public_id: id, occurred_at: "2026-12-10T09:15:00Z", event_code: code, outcome, actor_public_id: "u-admin",
    active_role_code: "SYSADMIN", target_type: "User", target_public_id: "u-active", request_id: `request-${id}`, metadata: {}, schema_version: 1, ...extra });
  return [event("e1", "USER_SUSPENDED", "SUCCESS", { metadata: { reason_code: "ADMIN_REQUEST" } }),
    event("e2", "ACCESS_DENIED", "DENIED", { target_type: "Patient", target_public_id: "hidden-patient-id", active_role_code: "RECEPTION", metadata: { reason_code: "OUT_OF_SCOPE" } }),
    event("e3", "LOGIN_FAILED", "FAILURE", { target_type: null, target_public_id: null, active_role_code: null, actor_public_id: null, metadata: { reason_code: "Testo libero su una persona" } }),
    event("e4", "INVITATION_USED", "SUCCESS", { actor_public_id: "u-invited" }),
    ...Array.from({ length: 30 }, (_, i) => event(`e${i + 5}`, "LOGIN_SUCCESS", "SUCCESS", { actor_public_id: "u-active", target_type: null, target_public_id: null }))];
}

/** Mount one administration view.
 * options.path = the address (with its query) set before mounting; options.id = the account of the detail views;
 * options.fail = { method: kind } rejects every call; options.sequence = { method: [null | kind, ..] } rejects the n-th one;
 * options.totals = { "status=ACTIVE": value } replaces the total of a count; options.failQuery = { "role_code=DOCTOR": kind }.
 * window.__hold(method) parks the next calls of a method until window.__free(method). */
export async function mountAdministration(view, options = {}) {
  const shells = await import("/js/shells.mjs");
  const pages = await import("/js/administration-pages.mjs");
  const security = ["overview", "security"].includes(view) ? await import("/js/administration-security.mjs") : null;
  history.replaceState(null, "", options.path || "/administration/users");
  window.__calls = []; window.__navigated = null; window.__loggedOut = 0;
  const state = window.__state = { accounts: accounts(), events: options.events || events() };
  const held = {};
  window.__hold = (method) => { held[method] = held[method] || []; };
  window.__free = (method, { latestFirst = false } = {}) => { const waiting = held[method] || []; delete held[method]; if (latestFirst) waiting.reverse(); waiting.forEach((go) => go()); };
  const rec = (name, impl) => async (...args) => {
    window.__calls.push(JSON.parse(JSON.stringify([name, ...args])));
    const nth = window.__calls.filter((c) => c[0] === name).length - 1;
    const kind = options.sequence?.[name]?.[nth] || options.fail?.[name];
    if (held[name]) await new Promise((go) => held[name].push(go));
    return kind ? refusal(kind) : impl(...args);
  };
  const page = (items, number, size) => ({ payload: { items: items.slice((number - 1) * size, number * size), page: number, page_size: size, total: items.length,
    links: { next: number * size < items.length ? "next" : null, prev: number > 1 ? "prev" : null } }, headers: new Headers() });
  const find = (id) => state.accounts.find((row) => row.public_id === id);
  const etag = (row) => new Headers({ ETag: `"user:${row.public_id}:${row.version}"` });
  const roles = ROLES.map(([code, display_name]) => ({ public_id: `role-${code}`, code, display_name }));
  const api = window.__api = {
    listAdminRoles: rec("listAdminRoles", async () => ({ payload: { items: roles } })),
    listAdminUsers: rec("listAdminUsers", async (query = {}) => {
      const key = ["status", "role_code"].filter((name) => query[name]).map((name) => `${name}=${query[name]}`).join("&");
      if (options.failQuery?.[key]) return refusal(options.failQuery[key]);
      const rows = state.accounts.filter((row) => (!query.status || row.status === query.status) && (!query.role_code || row.assignment.role_code === query.role_code)
        && (!query.q || `${row.display_name} ${row.email}`.toLowerCase().includes(query.q.toLowerCase())));
      const result = page(rows, Number(query.page), Number(query.page_size));
      if (options.totals && key in options.totals) result.payload.total = options.totals[key];
      return result;
    }),
    getAdminUser: rec("getAdminUser", async (id) => { const row = find(id); return { payload: { data: JSON.parse(JSON.stringify(row)) }, headers: etag(row) }; }),
    listAdminUserSessions: rec("listAdminUserSessions", async (id) => page(Array.from({ length: find(id).active_session_count }, (_, i) => ({ public_id: `s${i}`, last_seen_at: "2026-12-10T10:30:00Z", idle_expires_at: "2026-12-10T11:30:00Z" })), 1, 25)),
    getProvisioningOptions: rec("getProvisioningOptions", async () => ({ roles: roles.filter((row) => !["PATIENT", "SYSADMIN"].includes(row.code)),
      organizations: [{ public_id: "org1", name: "Organizzazione demo", code: "ORG" }], locations: [{ public_id: "loc1", organization_public_id: "org1", name: "Sede demo", code: "S1" }] })),
    provisionStaffAccount: rec("provisionStaffAccount", async (body) => { const row = state.accounts.find((item) => item.email === body.email);
      if (row) row.invitation = { status: "ISSUED", expires_at: "2099-02-01T10:00:00Z" };
      return { public_id: row?.public_id || "u-created", status: "INVITED", delivery_succeeded: options.delivered !== false, reissued: Boolean(row) }; }),
    changeAdminUserStatus: rec("changeAdminUserStatus", async (id, body) => { const row = find(id); Object.assign(row, { status: body.status, version: row.version + 1, active_session_count: 0 });
      return { payload: { data: row }, headers: etag(row) }; }),
    reassignAdminUser: rec("reassignAdminUser", async (id, body) => { const row = find(id); row.version += 1; row.assignment.role_code = body.role_code; return { payload: { data: {} }, headers: etag(row) }; }),
    revokeAdminUserSessions: rec("revokeAdminUserSessions", async (id) => { const row = find(id); const count = row.active_session_count; row.active_session_count = 0; return { payload: { data: { revoked: count } }, headers: new Headers() }; }),
    resetAdminUserMfa: rec("resetAdminUserMfa", async () => ({ payload: { data: {} }, headers: new Headers() })),
    listAuditEvents: rec("listAuditEvents", async (query = {}) => page(state.events.filter((row) => (!query.event_code || row.event_code === query.event_code) && (!query.outcome || row.outcome === query.outcome)
      && (!query.target_public_id || row.target_public_id === query.target_public_id) && (!query.actor_public_id || row.actor_public_id === query.actor_public_id)), Number(query.page || 1), Number(query.page_size || 25))),
  };
  const capabilities = options.capabilities || ["identity.user.read", "identity.user.manage", "identity.role.read", "identity.user_role.manage", "identity.session.manage", "audit.read.security"];
  const store = { hasCapability: (code) => capabilities.includes(code) };
  const session = { account_context: "ADMINISTRATION", capabilities, active_role: { role_code: "SYSADMIN", role_display_name: "Amministratore" },
    principal: { public_id: "u-admin", display_name: "Amministrazione QA", email: "u-admin@demo.example.com" } };
  const logout = () => { window.__loggedOut += 1; };
  const shared = { api, store, session, logout, navigate: (path) => { window.__navigated = path; }, setLeaveGuard: () => {}, signal: new AbortController().signal, id: options.id };
  const factory = { overview: security?.administrationOverview, security: security?.administrationSecurity, users: pages.administrationUsers, detail: pages.administrationUserDetail,
    new: pages.administrationNewAccount, assignment: pages.administrationAssignment, roles: pages.administrationRoles }[view];
  document.querySelector("#app").replaceChildren(shells.administrationShell({ session, store, api, path: location.pathname, logout, content: factory(shared) }));
  await new Promise((resolve) => setTimeout(resolve, 0));
}
