import { hasUnsentNurseValues, nurseTodayPage } from "./nurse-pages.mjs";
import { createApiClient } from "./api-client.mjs";
import { accountActionPage, loginPage } from "./auth-pages.mjs";
import { createIdentityController } from "./identity-controller.mjs";
import { createPatientPortalController } from "./patient-portal.mjs";
import { createReceptionController } from "./reception.mjs";
import { createRouter, followLateHeading, isPendingMfa, keepPageHeading, landingPath, staffPlaceholderTarget } from "./router.mjs";
import { routeTitle } from "./route-titles.mjs";
import { sessionNotice } from "./auth-errors.mjs";
import { accountSecurityPage, mfaChallengePage, mfaSetupPage, verifiedLoginPage } from "./mfa-pages.mjs";
import { createSchedulingController } from "./scheduling-appointments.mjs";
import { createSessionStore } from "./session-store.mjs";
import { authShell, patientShell, staffShell } from "./shells.mjs";
import { alertBox, closeOverlays, emptyState, h, loadingState, revealMessage, sessionExpiringDialog } from "./components.mjs";
import { receptionClosures, receptionPatientDetail, receptionPatientNew, receptionToday } from "./reception-pages.mjs";
import { patientBook, patientHome, patientProfile, patientReport } from "./patient-pages.mjs";
import { notificationsPage, patientAppointment, patientAppointments, patientPrivacy, patientReports, receptionAgenda, receptionAppointment, receptionBook, receptionPatients } from "./workflow-pages.mjs";
import { clinicalEncounter, clinicalToday, doctorAccesses, doctorPatients, doctorReportDetail, doctorReports } from "./clinical-pages.mjs";
import { auditorExports, auditorRegistry, governanceCareRelationships, governanceLocationsRooms, governanceOverview, governanceOrganization, governancePractitioners, governancePrivacy, governanceServices, governanceStaff, managerPageGuard } from "./governance-pages.mjs";
import { governanceAvailability } from "./governance-availability.mjs";
import { administrationAssignment, administrationNewAccount, administrationRoles, administrationSessions, administrationUserDetail, administrationUsers } from "./administration-pages.mjs";
import { administrationOverview, administrationSecurity } from "./administration-security.mjs";

// Fixed entry contexts are entry points, never role controls.
const LOGIN_CONTEXTS = {
  "/patient/login": ["PATIENT"],
  "/staff/login": ["STAFF"],
  "/administration/login": ["ADMINISTRATION"],
};
void LOGIN_CONTEXTS;
const store = createSessionStore();
const api = createApiClient({
  getCsrfToken: () => store.csrfToken(),
  onUnauthorized: (code) => {
    // C06.1 closure (BQ-06; review R11 F2): values typed in a Nurse editor and not recorded are not kept; whether there are
    // any is read once, now, before any asynchronous step, so the login page can say so.
    const unsent = hasUnsentNurseValues();
    // C02: a pending session (second factor not yet verified) goes back to its MFA step, never to an app page.
    if (code === "MFA_REQUIRED") {
      identity.restore().then(() => {
        const restored = store.snapshot().session;
        // only a pending session goes back to its MFA step; anything else ends here (no navigation loop)
        if (isPendingMfa(restored)) { router?.navigate(landingPath(restored), { replace: true, force: true }); return; }
        store.clearAll(); sessionNotice.remember(unsent ? "expiredUnsent" : "expired");
        router?.navigate(loginForSession(restored), { replace: true, force: true });
      }).catch(() => { store.clearAll(); router?.navigate("/staff/login", { replace: true, force: true }); });
      return;
    }
    const target = loginForSession(store.snapshot().session);
    store.clearAll();
    sessionNotice.remember(unsent ? "expiredUnsent" : "expired");
    router?.navigate(target, { replace: true, force: true });
  },
});
const identity = createIdentityController({ api, store });
const root = document.querySelector("#app");
let router;

function announceRoute(title) {
  const status = document.querySelector("#route-status");
  if (status) status.textContent = `Pagina ${title || "Salus"}`;
}

function loginForSession(session) {
  if (session?.account_context === "PATIENT") return "/patient/login";
  if (session?.account_context === "ADMINISTRATION") return "/administration/login";
  return "/staff/login";
}
function roleCanOpen(route, session) { return route.role === "public" || route.role === "ANY" || route.role === session?.active_role?.role_code || (route.role === "STAFF_ANY" && session?.account_context === "STAFF" && session?.active_role?.role_code !== "RECEPTION"); }
/** «Esci» asks like any other exit (it was a silent no-op with unsaved work); expiry and revocation never ask (onUnauthorized). */
function logout() { router.confirmLeave(endSession, { replace: true }); }
async function endSession() {
  const target = loginForSession(store.snapshot().session);
  router.abort(); closeOverlays();
  // The logout command has its own lifetime and captures CSRF before clearing memory.
  const pending = identity.logout();
  store.clearAll();
  root.replaceChildren(loadingState("Uscita in corso…"));
  let failed = false;
  try { await pending; } catch { failed = true; }
  await router.navigate(target, { replace: true });
  if (failed) root.prepend(alertBox("La chiusura della sessione sul server non è confermata. Riprova a uscire prima di lasciare il dispositivo.", "danger"), h("button", { type: "button", className: "button", text: "Riprova uscita", onClick: async () => { await identity.restore(); await endSession(); } }));
}
function unsupportedStaff(session) { return h("main", { className: "page-main", id: "main-content", tabindex: "-1" }, h("h1", { text: "Area del personale" }), emptyState("Area non inclusa in questa fase", `Il ruolo assegnato ${session.active_role.role_display_name || session.active_role.role_code} resta invariato. Il relativo workspace sarà ridisegnato nella fase prevista.`, h("button", { className: "button", type: "button", text: "Esci", onClick: logout }))); }
function renderContent(route, session, routeApi, signal, { setLeaveGuard, holdLeave }) {
  // Controllers and sensitive selections belong to one route, never to the app lifetime.
  const shared = { api: routeApi, store, session, identity, signal, setLeaveGuard, holdLeave, confirmLeave: router.confirmLeave,
    reception: createReceptionController({ api: routeApi }),
    portal: createPatientPortalController({ api: routeApi }),
    scheduling: createSchedulingController({ api: routeApi, assignRoom: session?.active_role?.role_code === "PATIENT" }),
    navigate: (...args) => { if (!signal.aborted) return router.navigate(...args); } };
  switch (route.name) {
    case "reception-today": return receptionToday(shared);
    case "reception-agenda": return receptionAgenda(shared);
    case "reception-patients": return receptionPatients(shared);
    case "reception-patient-new": return receptionPatientNew(shared);
    case "reception-patient-detail": return receptionPatientDetail({ ...shared, id: route.params.id });
    case "reception-appointment": return receptionAppointment({ ...shared, id: route.params.id });
    case "reception-book": return receptionBook(shared);
    case "reception-closures": return receptionClosures(shared);
    case "notifications": return notificationsPage(shared);
    case "patient-home": return patientHome(shared);
    case "patient-appointments": return patientAppointments(shared);
    case "patient-appointment": return patientAppointment({ ...shared, id: route.params.id });
    case "patient-book": return patientBook(shared);
    case "patient-reports": return patientReports(shared);
    case "patient-report": return patientReport({ ...shared, id: route.params.id });
    case "patient-profile": return patientProfile(shared);
    case "patient-privacy": return patientPrivacy(shared);
    case "doctor-today": case "nurse-today": return clinicalToday(shared);
    case "nurse-accesses": return nurseTodayPage({ ...shared, mode: "accesses" });
    case "nurse-activities": return nurseTodayPage({ ...shared, mode: "activities" });
    case "doctor-accesses": return doctorAccesses(shared);
    case "doctor-patients": return doctorPatients(shared);
    case "doctor-encounter": case "nurse-encounter": return clinicalEncounter({ ...shared, id: route.params.id });
    case "doctor-observations": case "nurse-observations": return clinicalEncounter({ ...shared, id: route.params.id, section: "observations" });
    case "doctor-conditions": return clinicalEncounter({ ...shared, id: route.params.id, section: "conditions" });
    case "doctor-encounter-report": return clinicalEncounter({ ...shared, id: route.params.id, section: "report" });
    case "doctor-reports": return doctorReports(shared);
    case "doctor-report": return doctorReportDetail({ ...shared, id: route.params.id });
    case "doctor-report-amend": return doctorReportDetail({ ...shared, id: route.params.id, amendment: true });
    case "auditor-audit": return auditorRegistry(shared);
    case "auditor-exports": return auditorExports(shared);
    case "manager-overview": return governanceOverview(shared);
    case "manager-organization": return managerPageGuard(route.name, store) || governanceOrganization(shared);
    case "manager-locations-rooms": return managerPageGuard(route.name, store) || governanceLocationsRooms(shared);
    case "manager-staff": return managerPageGuard(route.name, store) || governanceStaff(shared);
    case "manager-services": return managerPageGuard(route.name, store) || governanceServices(shared);
    case "manager-practitioners": return managerPageGuard(route.name, store) || governancePractitioners(shared);
    case "manager-availability": return managerPageGuard(route.name, store) || governanceAvailability(shared);
    case "manager-privacy": return managerPageGuard(route.name, store) || governancePrivacy(shared);
    case "manager-care-relationships": return managerPageGuard(route.name, store) || governanceCareRelationships(shared);
    case "administration-overview": return administrationOverview(shared);
    case "administration-users": return administrationUsers(shared);
    case "administration-user": return administrationUserDetail({ ...shared, id: route.params.id, logout });
    case "account-security": return accountSecurityPage({ ...shared, logout });
    case "administration-user-new": return administrationNewAccount(shared);
    case "administration-user-assignment": return administrationAssignment({ ...shared, id: route.params.id });
    case "administration-roles": return administrationRoles(shared);
    case "administration-sessions": return administrationSessions(shared);
    case "administration-security": return administrationSecurity(shared);
    default: return unsupportedStaff(session);
  }
}
async function handleRoute(route, { signal, focus, setLeaveGuard, holdLeave }) {
  closeOverlays();
  const routeApi = api.forRoute(signal);
  const routeIdentity = createIdentityController({ api: routeApi, store });
  let waitingHeading = false;
  const session = store.snapshot().session;
  if (!route) { await router.navigate(session ? landingPath(session) : "/staff/login", { replace: true }); return; }
  // C02 / ADR-042 D4: a password-only (pending) session reaches nothing but its second-factor step.
  if (session && isPendingMfa(session) && route.role !== "MFA") { await router.navigate(landingPath(session), { replace: true }); return; }
  if (route.role === "MFA") {
    if (!session) { await router.navigate(`/${route.params.context}/login`, { replace: true }); return; }
    if (!isPendingMfa(session) || landingPath(session) !== location.pathname) { await router.navigate(landingPath(session), { replace: true }); return; }
    const navigate = (...args) => { if (!signal.aborted) return router.navigate(...args); };
    const view = (route.name === "mfa-setup" ? mfaSetupPage : mfaChallengePage)({ session, api: routeApi, store, navigate, logout, setLeaveGuard });
    root.replaceChildren(authShell(view.node, view.context, view.variant)); document.title = `${view.title} · Salus`;
  } else if (route.role === "public") {
    if (session && (route.name === "login" || route.name === "login-verified")) { await router.navigate(landingPath(session), { replace: true }); return; }
    const navigate = (...args) => { if (!signal.aborted) return router.navigate(...args); };
    const view = route.name === "login" ? loginPage({ path: route.pattern, identity: routeIdentity, navigate })
      : route.name === "login-verified" ? verifiedLoginPage({ route, api: routeApi, store, navigate })
        : accountActionPage({ route, identity: routeIdentity, navigate });
    root.replaceChildren(authShell(view.node, view.context, view.variant)); document.title = `${view.title} · Salus`;
  } else {
    if (!session) { const login = route.role === "PATIENT" ? "/patient/login" : route.role === "SYSADMIN" ? "/administration/login" : "/staff/login"; await router.navigate(login, { replace: true }); return; }
    const patientArea = route.role === "PATIENT" || (route.role === "ANY" && session.active_role?.role_code === "PATIENT");
    if (!roleCanOpen(route, session)) { await router.navigate(landingPath(session), { replace: true }); return; }
    if (route.name === "staff-placeholder") { const target = staffPlaceholderTarget(session); if (target) { await router.navigate(target, { replace: true }); return; } }
    let shell;
    { const content = renderContent(route, session, routeApi, signal, { setLeaveGuard, holdLeave }); const remaining = new Date(session.idle_expires_at).valueOf() - Date.now(); if (remaining > 0 && remaining <= 300000) content.prepend(alertBox("La sessione sta per scadere. Salva il lavoro e accedi di nuovo quando richiesto.", "warning")); shell = patientArea ? patientShell({ session, store, api: routeApi, signal, path: location.pathname, logout, content }) : route.role === "STAFF_ANY" ? content : staffShell({ session, store, api: routeApi, signal, path: location.pathname, logout, content }); }
    // C04.1 F48: static, data-free tab title per route; the visible h1 and the announcement stay separate
    root.replaceChildren(shell); document.title = `${routeTitle(route)} · Salus`;
    waitingHeading = followLateHeading({ root, signal, onHeading: announceRoute });
    keepPageHeading({ root, signal });
    const idleRemaining = new Date(session.idle_expires_at).getTime() - Date.now();
    if (Number.isFinite(idleRemaining) && idleRemaining > 0) {
      const warn = () => { if (!signal.aborted && !document.querySelector(".state-dialog--session[open]")) sessionExpiringDialog({ api, store, onLogout: logout }); };
      const timer = setTimeout(warn, Math.max(0, idleRemaining - 120000));
      signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
    }
  }
  document.querySelector("#assigned-role").textContent = session?.active_role?.role_display_name || "";
  // review R5a: a page whose h1 arrives later is announced once, by followLateHeading, not first as «Salus»
  if (!waitingHeading) announceRoute(root.querySelector("h1")?.textContent || document.title.replace(/ · Salus$/, ""));
  if (focus) requestAnimationFrame(() => { if (!signal.aborted) root.querySelector("#main-content")?.focus({ preventScroll: true }); });
}

document.addEventListener("focusin", revealMessage);
router = createRouter({ onRoute: handleRoute });
try { await identity.restore(); } catch { store.clearAll(); }
await router.start({ focus: false });
