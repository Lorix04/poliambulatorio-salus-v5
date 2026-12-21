/** C05.1 FE-50: no header at all without a key (the server keeps its unchanged non-idempotent behaviour). */
const idempotencyHeaders = (key) => (key ? { "Idempotency-Key": key } : {});

export class ApiError extends Error {
  constructor(status, payload) {
    super(payload?.message ?? "Request failed");
    this.status = status;
    this.code = payload?.code ?? "UNKNOWN_ERROR";
    this.details = payload?.details ?? {};
  }
}

export function createApiClient({ fetchImpl = fetch, getCsrfToken, onUnauthorized = () => {}, routeSignal }) {
  const requestSignal = () => {
    const timeout = globalThis.AbortSignal?.timeout?.(15000);
    return routeSignal && timeout && globalThis.AbortSignal?.any ? AbortSignal.any([routeSignal, timeout]) : routeSignal ?? timeout;
  };
  async function request(path, {
    method = "GET", body, authenticated = false, extraHeaders = {}, unwrap = true,
  } = {}) {
    const headers = { Accept: "application/json", ...extraHeaders };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (authenticated && method !== "GET") {
      const csrf = getCsrfToken();
      if (!csrf) throw new Error("Missing in-memory CSRF token");
      headers["X-CSRF-Token"] = csrf;
    }
    const signal = requestSignal();
    const response = await fetchImpl(path, {
      method,
      headers,
      credentials: "include",
      cache: "no-store",
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    let payload = null;
    if (response.status !== 204) {
      // C02: a proxy error page (502/504 HTML) is not JSON; it must surface as an ApiError, never as a SyntaxError.
      // C05.1 EXT-C05-01: a 2xx whose body cannot be read is still a confirmed outcome: keep its status for the caller.
      try { payload = await response.json(); } catch (error) {
        if (response.ok) { signal?.throwIfAborted(); const unreadable = new ApiError(response.status, null); unreadable.bodyUnreadable = true; throw unreadable; }
        payload = null;
      }
    }
    // Some transports finish parsing despite cancellation. Never publish stale data.
    signal?.throwIfAborted();
    if (!response.ok) {
      if (response.status === 401 && !path.startsWith("/api/v2/auth/")) onUnauthorized(payload?.code);
      throw new ApiError(response.status, payload);
    }
    if (!unwrap) return { payload, headers: response.headers };
    return payload?.data ?? null;
  }

  // C05.1 FE-69: an array value becomes a repeated parameter (status=A&status=B), as FastAPI list queries expect.
  const query = (values) => new URLSearchParams(
    Object.entries(values).filter(([, value]) => value !== undefined && value !== null)
      .flatMap(([key, value]) => (Array.isArray(value) ? value.map((item) => [key, item]) : [[key, value]])),
  ).toString();

  return {
    setRouteSignal: (signal) => { routeSignal = signal; },
    forRoute: (signal) => createApiClient({ fetchImpl, getCsrfToken, onUnauthorized, routeSignal: signal }),
    getCurrentPrivacyNotice: () => request("/api/v2/privacy/notices/current"),
    // C03.1 F34: Reception read of a patient's consent state and history (audited server-side).
    getPatientConsents: (patientPublicId, historyPage = 1, historyPageSize = 25) => request(`/api/v2/patients/${patientPublicId}/consents?history_page=${historyPage}&history_page_size=${historyPageSize}`),
    listOwnConsents: (page = 1, pageSize = 25) => request(`/api/v2/patients/me/consents?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listOwnAccessLog: (page = 1, pageSize = 25, actor = "staff") => request(`/api/v2/patients/me/access-log?page=${page}&page_size=${pageSize}&actor=${encodeURIComponent(actor)}`, { unwrap: false }),
    listAuditEvents: (values = {}) => request(`/api/v2/audit-events?${query(values)}`, { unwrap: false }),
    exportAuditEvents: (body) => request("/api/v2/audit-exports", { method: "POST", body, authenticated: true }),
    // C03.1 SEC-C031-01: `background` marks an unattended refresh that must not extend the idle session expiry.
    listNotifications: (values = {}, { background = false } = {}) => request(`/api/v2/notifications?${query(values)}`, {
      unwrap: false, extraHeaders: background ? { "X-Salus-Background": "1" } : {},
    }),
    markAllNotificationsRead: () => request("/api/v2/notifications/read-all", { method: "POST", authenticated: true }),
    markNotificationRead: (id, etag) => request(`/api/v2/notifications/${id}/read`, {
      method: "POST", authenticated: true, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    listReports: (page = 1, pageSize = 25, encounterPublicId = null, status = null) => request(`/api/v2/reports?${query({ page, page_size: pageSize, encounter_public_id: encounterPublicId, status })}`, { unwrap: false }),
    getReport: (id) => request(`/api/v2/reports/${id}`, { unwrap: false }),
    // C05.1 FE-50: the clinical creates take an optional Idempotency-Key (one per logical operation, see doctor-logic).
    createReport: (encounter, body, idempotencyKey) => request(`/api/v2/encounters/${encounter}/reports`, { method:"POST", body, authenticated:true, unwrap:false, extraHeaders: idempotencyHeaders(idempotencyKey) }),
    changeReport: (id, action, body, etag) => request(`/api/v2/reports/${id}/${action}`, { method:action === "draft" ? "PATCH" : "POST", body, authenticated:true, unwrap:false, extraHeaders:{"If-Match":etag} }),
    async uploadDocument(form, idempotencyKey) {
      const signal = requestSignal();
      const response = await fetchImpl("/api/v2/documents", { method:"POST", credentials:"include", cache:"no-store", headers:{"X-CSRF-Token":getCsrfToken(), ...idempotencyHeaders(idempotencyKey)}, body:form, signal });
      // C05 D-19: a proxy refusal (e.g. nginx 413) has no JSON body; its status still decides the message.
      const payload = await response.json().catch(() => (response.ok ? null : {}));
      if (response.ok && payload === null) { const unreadable = new ApiError(response.status, {}); unreadable.bodyUnreadable = true; throw unreadable; }
      signal?.throwIfAborted();
      if (response.status === 401) onUnauthorized();
      if (!response.ok) throw new ApiError(response.status, payload);
      return payload.data;
    },
    async downloadDocument(id, { acknowledgeInvalidated = false } = {}) {
      const signal = requestSignal();
      // Lotto 2 / MB-15: the historical consultation of an invalidated report's attachment is an explicit request.
      const path = `/api/v2/documents/${id}/content${acknowledgeInvalidated ? "?acknowledge_invalidated=true" : ""}`;
      const response = await fetchImpl(path, { credentials:"include", cache:"no-store", signal });
      signal?.throwIfAborted();
      if (response.status === 401) onUnauthorized();
      if (!response.ok) throw new ApiError(response.status, await response.json());
      const blob = await response.blob();
      signal?.throwIfAborted();
      return blob;
    },
    login: (payload) => request("/api/v2/auth/login", { method: "POST", body: payload }),
    // C02 / ADR-042: second factor of a pending session, factor management and the verified alternative login.
    mfaVerify: (method, code) => request("/api/v2/auth/mfa/verify", { method: "POST", authenticated: true, body: { method, code } }),
    totpEnroll: (label) => request("/api/v2/auth/mfa/totp/enroll", { method: "POST", authenticated: true, body: { label } }),
    totpConfirm: (factorPublicId, code) => request("/api/v2/auth/mfa/totp/confirm", {
      method: "POST", authenticated: true, body: { factor_public_id: factorPublicId, code },
    }),
    webauthnRegistrationOptions: () => request("/api/v2/auth/mfa/webauthn/registration/options", { method: "POST", authenticated: true, body: {} }),
    webauthnRegister: (credential, label) => request("/api/v2/auth/mfa/webauthn/registration/verify", {
      method: "POST", authenticated: true, body: { credential, label },
    }),
    webauthnAuthenticationOptions: () => request("/api/v2/auth/mfa/webauthn/authentication/options", { method: "POST", authenticated: true, body: {} }),
    webauthnVerify: (credential) => request("/api/v2/auth/mfa/webauthn/authentication/verify", {
      method: "POST", authenticated: true, body: { credential },
    }),
    listMfaFactors: () => request("/api/v2/auth/mfa/factors"),
    revokeMfaFactor: (factorPublicId) => request(`/api/v2/auth/mfa/factors/${encodeURIComponent(factorPublicId)}`, { method: "DELETE", authenticated: true }),
    // C04.1 F09: own password change (rotates the session: the caller adopts the returned session) and own sessions.
    changePassword: (currentPassword, newPassword) => request("/api/v2/auth/password/change", {
      method: "POST", authenticated: true, body: { current_password: currentPassword, new_password: newPassword },
    }),
    listOwnSessions: () => request("/api/v2/auth/sessions"),
    revokeOwnSession: (publicId) => request(`/api/v2/auth/sessions/${encodeURIComponent(publicId)}`, { method: "DELETE", authenticated: true }),
    revokeOtherSessions: () => request("/api/v2/auth/sessions/revoke-others", { method: "POST", authenticated: true }),
    regenerateRecoveryCodes: () => request("/api/v2/auth/mfa/recovery-codes", { method: "POST", authenticated: true, body: {} }),
    verifiedLoginOptions: () => request("/api/v2/auth/login/verified/options", { method: "POST", body: {} }),
    verifiedLogin: (payload) => request("/api/v2/auth/login/verified", { method: "POST", body: payload }),
    restore: () => request("/api/v2/auth/session"),
    logout: () => request("/api/v2/auth/logout", { method: "POST", authenticated: true }),
    activate: (token, newPassword) => request("/api/v2/auth/invitations/activate", {
      method: "POST", body: { token, new_password: newPassword },
    }),
    recover: (email) => request("/api/v2/auth/password-recovery", {
      method: "POST", body: { email },
    }),
    resetPassword: (token, newPassword) => request("/api/v2/auth/password-reset", {
      method: "POST", body: { token, new_password: newPassword },
    }),
    searchAvailability: (values) => request(`/api/v2/availability?${query(values)}`, { unwrap: false }),
    listServices: (page = 1, pageSize = 100) => request(`/api/v2/services?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listLocations: (page = 1, pageSize = 100) => request(`/api/v2/locations?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listRooms: (page = 1, pageSize = 100) => request(`/api/v2/rooms?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listPractitioners: (page = 1, pageSize = 100) => request(`/api/v2/practitioners?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listSpecialties: (page = 1, pageSize = 25) => request(`/api/v2/specialties?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listStaff: (page = 1, pageSize = 25, filters = {}) => request(`/api/v2/staff?${query({ page, page_size: pageSize, ...filters })}`, { unwrap: false }),
    // C11 calendar: the days with at least one free slot (dates only), one call per month view
    availabilityDays: (values) => request(`/api/v2/availability/days?${query(values)}`, { unwrap: false }),
    firstAvailable: (values) => request(`/api/v2/availability/first?${query(values)}`),
    // C04.1 F61: across the offering sites (no location); not unwrapped, the response also states the searched range
    firstAvailableAcross: (values) => request(`/api/v2/availability/first?${query(values)}`, { unwrap: false }),
    availabilityLocations: (servicePublicId) => request(`/api/v2/availability/locations?${query({ service_public_id: servicePublicId })}`, { unwrap: false }),
    listAppointments: (values = {}) => request(`/api/v2/appointments?${query(values)}`, { unwrap: false }),
    listReceptionAgenda: (values = {}) => request(`/api/v2/appointments/agenda?${query(values)}`, { unwrap: false }),
    // C10.2.1 EXT-C102-01 (D-C1021-01): as listNotifications, `background` marks an unattended re-read (the Patient detail's timer
    // and tab return) that must not extend the idle session expiry. Default: a normal read (first load, «Aggiorna», other callers).
    getAppointment: (publicId, { background = false } = {}) => request(`/api/v2/appointments/${publicId}`, {
      unwrap: false, extraHeaders: background ? { "X-Salus-Background": "1" } : {},
    }),
    createAppointment: (body, idempotencyKey) => request("/api/v2/appointments", {
      method: "POST", authenticated: true, body, unwrap: false,
      extraHeaders: { "Idempotency-Key": idempotencyKey },
    }),
    rescheduleAppointment: (publicId, body, etag) => request(`/api/v2/appointments/${publicId}/reschedule`, {
      method: "POST", authenticated: true, body, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    cancelAppointment: (publicId, reasonCode, etag) => request(`/api/v2/appointments/${publicId}/cancel`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    markNoShow: (publicId, reasonCode, etag) => request(`/api/v2/appointments/${publicId}/no-show`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    // MB-03 / ADR-043 D3: Reception closes an invalidated started visit (status and slot are kept).
    closeAppointmentAdministratively: (publicId, reasonCode, etag) => request(`/api/v2/appointments/${publicId}/administrative-closure`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    // C03.1 F10 / ADR-044: Reception rectifies a check-in registered by mistake (never the clinical invalidation endpoint).
    rectifyCheckIn: (publicId, body, etag) => request(`/api/v2/appointments/${publicId}/check-in-rectification`, {
      method: "POST", authenticated: true, body, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    checkInAppointment: (publicId, etag) => request(`/api/v2/appointments/${publicId}/check-in`, {
      method: "POST", authenticated: true, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    listEncounters: (page = 1, pageSize = 25, filters = {}) => request(`/api/v2/encounters?${query({ page, page_size: pageSize, ...filters })}`, { unwrap: false }),
    getEncounter: (publicId) => request(`/api/v2/encounters/${publicId}`, { unwrap: false }),
    listNurseOptions: (id, page, pageSize) => request(`/api/v2/encounters/${id}/participant-options?${query({ page, page_size: pageSize })}`, { unwrap: false }),
    listNurseAssignments: (id, page, pageSize) => request(`/api/v2/encounters/${id}/participants?${query({ page, page_size: pageSize })}`, { unwrap: false }),
    // C05.2-final ADR-049: server-issued operation tokens (the key is the Idempotency-Key of ONE logical create; memory only).
    issueOperation: (body) => request("/api/v2/operations", { method: "POST", authenticated: true, body }),
    pendingOperations: async (targetPublicId) => (await request(`/api/v2/operations?${query({ target_public_id: targetPublicId })}`, { unwrap: false }))?.payload?.items ?? [],
    cancelOperation: (id) => request(`/api/v2/operations/${id}/cancel`, { method: "POST", authenticated: true }),
    acknowledgeOperation: (id) => request(`/api/v2/operations/${id}/acknowledge`, { method: "POST", authenticated: true }),
    assignNurse: (id, body, idempotencyKey) => request(`/api/v2/encounters/${id}/participants`, { method: "POST", authenticated: true, body, extraHeaders: idempotencyHeaders(idempotencyKey) }),
    endNurseAssignment: (id, etag) => request(`/api/v2/encounter-participants/${id}/end`, {
      method: "POST", authenticated: true, extraHeaders: { "If-Match": etag },
    }),
    startEncounter: (publicId, etag) => request(`/api/v2/encounters/${publicId}/start`, {
      method: "POST", authenticated: true, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    completeEncounter: (publicId, etag) => request(`/api/v2/encounters/${publicId}/complete`, {
      method: "POST", authenticated: true, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    // C05 FE-42 (ADR-037, D-C05-01): invalidation and correction take a reason from the closed lists in doctor-logic.mjs.
    enterEncounterInError: (publicId, reasonCode, etag) => request(`/api/v2/encounters/${publicId}/entered-in-error`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    correctObservation: (publicId, body, etag) => request(`/api/v2/observations/${publicId}`, {
      method: "PATCH", authenticated: true, body, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    enterObservationInError: (publicId, reasonCode, etag) => request(`/api/v2/observations/${publicId}/entered-in-error`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    getDossier: (patientPublicId) => request(`/api/v2/patients/${patientPublicId}/dossier`),
    createObservation: (encounterPublicId, body, idempotencyKey) => request(`/api/v2/encounters/${encounterPublicId}/observations`, {
      method: "POST", authenticated: true, body, unwrap: false, extraHeaders: idempotencyHeaders(idempotencyKey),
    }),
    createClinicalAssertion: (encounterPublicId, kind, body, idempotencyKey) => request(`/api/v2/encounters/${encounterPublicId}/${kind}`, { method: "POST", authenticated: true, body, unwrap: false, extraHeaders: idempotencyHeaders(idempotencyKey) }),
    // C05.2 ADR-048: assertion lifecycle (verification | correction | entered-in-error | resolution), If-Match of the version read.
    assessAssertion: (encounterPublicId, kind, publicId, action, body, etag) => request(`/api/v2/encounters/${encounterPublicId}/assertions/${kind}/${publicId}/${action}`, { method: "POST", authenticated: true, body, unwrap: false, extraHeaders: { "If-Match": etag } }),
    listClinicalCodes: (page = 1, pageSize = 100) => request(`/api/v2/clinical-codes?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    governanceOrganization: () => request("/api/v2/governance/organization"),
    governanceLocations: (page = 1) => request(`/api/v2/governance/locations?page=${page}`, { unwrap: false }),
    governanceRooms: (page = 1) => request(`/api/v2/governance/rooms?page=${page}`, { unwrap: false }),
    governanceServices: (page = 1, filters = {}) => request(`/api/v2/governance/services?${query({ page, ...filters })}`, { unwrap: false }),
    governancePractitioners: (page = 1, filters = {}) => request(`/api/v2/governance/practitioners?${query({ page, ...filters })}`, { unwrap: false }),
    createAvailabilityTemplate: (body) => request("/api/v2/admin/availability-templates", { method: "POST", authenticated: true, body }),
    createAvailabilityException: (body) => request("/api/v2/admin/availability-exceptions", { method: "POST", authenticated: true, body }),
    createClosureDay: (body) => request("/api/v2/admin/closure-days", { method: "POST", authenticated: true, body }),
    createScheduleBlock: (body) => request("/api/v2/admin/schedule-blocks", { method: "POST", authenticated: true, body }),
    listAvailabilityRules: (filters) => request(`/api/v2/governance/availability-rules?${query(filters)}`, { unwrap: false }),
    // C07 DEC-C07-05: conflict preview (counts only, ETag) and deactivation confirmed against the previewed count.
    availabilityRuleImpact: (kind, id) => request(`/api/v2/governance/availability-rules/${kind}/${id}/impact`, { unwrap: false }),
    deactivateAvailabilityRule: (kind, id, etag, body) => request(`/api/v2/governance/availability-rules/${kind}/${id}/deactivate`, { method: "POST", authenticated: true, unwrap: false, extraHeaders: { "If-Match": etag }, body }),
    // C07 DEC-C07-06: counts-only preview, then the lifecycle transition with the ETag of the preview.
    lifecycleImpact: (resource, id) => request(`/api/v2/admin/lifecycle/${resource}/${id}/impact`, { unwrap: false }),
    changeLifecycle: (resource, id, action, etag, body) => request(`/api/v2/admin/lifecycle/${resource}/${id}/${action}`, { method: "POST", authenticated: true, unwrap: false, extraHeaders: { "If-Match": etag }, body }),
    // C08-E: creation of the structure and activation of a draft service (existing contracts).
    createLocation: (body) => request("/api/v2/admin/locations", { method: "POST", authenticated: true, body }),
    createRoom: (body) => request("/api/v2/admin/rooms", { method: "POST", authenticated: true, body }),
    createService: (body) => request("/api/v2/admin/services", { method: "POST", authenticated: true, body }),
    changeServiceStatus: (id, etag, status) => request(`/api/v2/admin/services/${id}/status`, { method: "PATCH", authenticated: true, unwrap: false, extraHeaders: { "If-Match": etag }, body: { status } }),
    governancePrivacyNotices: (page = 1) => request(`/api/v2/governance/privacy-notices?page=${page}`, { unwrap: false }),
    governanceCareRelationships: (page = 1) => request(`/api/v2/governance/care-relationships?page=${page}`, { unwrap: false }),
    // C07 DEC-C07-17: server-side aggregates (counts only).
    governanceAppointmentCounts: (localDate, locationId) => request(`/api/v2/governance/appointment-counts?${query({ local_date: localDate, location_public_id: locationId || undefined })}`),
    // C07 final EXT-C07-05: credential categories and structure totals as server-side counts (no practitioner list is paged).
    governanceCredentialCounts: () => request("/api/v2/governance/credential-counts"),
    governanceStructureCounts: () => request("/api/v2/governance/structure-counts"),
    governanceCareRelationshipCounts: (locationId) => request(`/api/v2/governance/care-relationship-counts${locationId ? `?${query({ location_public_id: locationId })}` : ""}`),
    createCareRelationship: (body) => request("/api/v2/care-relationships/longitudinal", {
      method: "POST", authenticated: true, body,
    }),
    revokeCareRelationship: (id, reasonCode, version) => request(`/api/v2/care-relationships/${id}/revoke`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode },
      extraHeaders: { "If-Match": `"care-relationship:${id}:${version}"` },
    }),
    createPrivacyNotice: (body) => request("/api/v2/privacy/notices", { method: "POST", authenticated: true, body, unwrap: false }),
    // C07 DEC-C07-16: the publication names the notice the operator saw in force when confirming (null = none).
    publishPrivacyNotice: (id, etag, expectedCurrentId) => request(`/api/v2/privacy/notices/${id}/publish`, { method: "POST", authenticated: true, unwrap: false, extraHeaders: { "If-Match": etag }, body: { expected_current_public_id: expectedCurrentId ?? null } }),
    listAdminUsers: (values = {}) => request(`/api/v2/admin/users?${query(values)}`, { unwrap: false }),
    getAdminUser: (id) => request(`/api/v2/admin/users/${id}`, { unwrap: false }),
    listAdminUserSessions: (id, page = 1, pageSize = 25) => request(`/api/v2/admin/users/${id}/sessions?page=${page}&page_size=${pageSize}`, { unwrap: false }),
    listAdminRoles: () => request("/api/v2/admin/roles?page_size=100", { unwrap: false }),
    getProvisioningOptions: () => request("/api/v2/admin/provisioning-options"),
    provisionStaffAccount: (body) => request("/api/v2/admin/staff-accounts", { method: "POST", authenticated: true, body }),
    changeAdminUserStatus: (id, body, etag) => request(`/api/v2/admin/users/${id}/status`, { method: "PATCH", authenticated: true, body, unwrap: false, extraHeaders: { "If-Match": etag } }),
    reassignAdminUser: (id, body, etag) => request(`/api/v2/admin/users/${id}/roles`, { method: "POST", authenticated: true, body, unwrap: false, extraHeaders: { "If-Match": etag } }),
    // C02.1: the administrator attests the out-of-band identity check (identity_verified must be true server-side).
    resetAdminUserMfa: (id, { reasonCode, identityVerified }) => request(`/api/v2/admin/users/${id}/mfa/reset`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode, identity_verified: identityVerified }, unwrap: false,
    }),
    revokeAdminUserSessions: (id) => request(`/api/v2/admin/users/${id}/sessions/revoke`, { method: "POST", authenticated: true, unwrap: false }),
    listPatients: (values = {}) => request(`/api/v2/patients?${query(values)}`, { unwrap: false }),
    getPatient: (publicId) => request(`/api/v2/patients/${publicId}`, { unwrap: false }),
    createPatient: (body) => request("/api/v2/patients", {
      method: "POST", authenticated: true, body, unwrap: false,
    }),
    updatePatient: (publicId, body, etag) => request(`/api/v2/patients/${publicId}`, {
      method: "PATCH", authenticated: true, body, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
    invitePatientPortal: (publicId, reasonCode) => request(`/api/v2/patients/${publicId}/portal-invitations`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
    }),
    revokePatientPortal: (publicId, reasonCode) => request(`/api/v2/patients/${publicId}/portal-link/revoke`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
    }),
    // C04.2 F34 / ADR-046: relink the patient's own previous portal account (202, token to the registered e-mail).
    relinkPatientPortal: (publicId, reasonCode) => request(`/api/v2/patients/${publicId}/portal-link/relink`, {
      method: "POST", authenticated: true, body: { reason_code: reasonCode }, unwrap: false,
    }),
    getOwnPatient: () => request("/api/v2/patients/me", { unwrap: false }),
    updateOwnPatient: (body, etag) => request("/api/v2/patients/me", {
      method: "PATCH", authenticated: true, body, unwrap: false,
      extraHeaders: { "If-Match": etag },
    }),
  };
}
