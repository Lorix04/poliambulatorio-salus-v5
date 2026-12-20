import { h, mountDialog } from "./components.mjs";
import { icon } from "./icons.mjs";
export const ROUTES = Object.freeze([
  ["/patient/login", "login", "public"], ["/staff/login", "login", "public"], ["/administration/login", "login", "public"],
  ["/:context/activate", "activate", "public"], ["/:context/recovery", "recovery", "public"], ["/:context/reset", "reset", "public"],
  // C02 / ADR-042: verified alternative login (public), second-factor steps of a pending session, own account security.
  ["/:context/login/verified", "login-verified", "public"], ["/:context/mfa", "mfa-challenge", "MFA"], ["/:context/mfa/setup", "mfa-setup", "MFA"],
  ["/app/account/security", "account-security", "ANY"],
  ["/app/reception/today", "reception-today", "RECEPTION"], ["/app/reception/agenda", "reception-agenda", "RECEPTION"],
  ["/app/reception/patients", "reception-patients", "RECEPTION"], ["/app/reception/patients/new", "reception-patient-new", "RECEPTION"],
  ["/app/reception/patients/:id", "reception-patient-detail", "RECEPTION"], ["/app/reception/book", "reception-book", "RECEPTION"],
  ["/app/reception/appointments/:id", "reception-appointment", "RECEPTION"], ["/app/reception/closures", "reception-closures", "RECEPTION"], ["/app/reception/notifications", "notifications", "RECEPTION"],
  ["/app/patient/home", "patient-home", "PATIENT"], ["/app/patient/appointments", "patient-appointments", "PATIENT"],
  ["/app/patient/appointments/:id", "patient-appointment", "PATIENT"], ["/app/patient/book", "patient-book", "PATIENT"],
  ["/app/patient/reports", "patient-reports", "PATIENT"], ["/app/patient/reports/:id", "patient-report", "PATIENT"],
  ["/app/patient/profile", "patient-profile", "PATIENT"], ["/app/patient/privacy", "patient-privacy", "PATIENT"],
  ["/app/patient/notifications", "notifications", "PATIENT"],
  ["/app/doctor/today", "doctor-today", "DOCTOR"], ["/app/doctor/accesses", "doctor-accesses", "DOCTOR"], ["/app/doctor/patients", "doctor-patients", "DOCTOR"], ["/app/doctor/encounters/:id", "doctor-encounter", "DOCTOR"],
  ["/app/doctor/encounters/:id/observations", "doctor-observations", "DOCTOR"], ["/app/doctor/encounters/:id/conditions", "doctor-conditions", "DOCTOR"],
  ["/app/doctor/encounters/:id/report", "doctor-encounter-report", "DOCTOR"], ["/app/doctor/reports", "doctor-reports", "DOCTOR"],
  ["/app/doctor/reports/:id", "doctor-report", "DOCTOR"], ["/app/doctor/reports/:id/amend", "doctor-report-amend", "DOCTOR"], ["/app/doctor/notifications", "notifications", "DOCTOR"],
  ["/app/nurse/today", "nurse-today", "NURSE"], ["/app/nurse/accesses", "nurse-accesses", "NURSE"], ["/app/nurse/activities", "nurse-activities", "NURSE"], ["/app/nurse/encounters/:id", "nurse-encounter", "NURSE"],
  ["/app/nurse/encounters/:id/observations", "nurse-observations", "NURSE"], ["/app/nurse/notifications", "notifications", "NURSE"],
  ["/app/auditor/audit", "auditor-audit", "AUDITOR"], ["/app/auditor/exports", "auditor-exports", "AUDITOR"], ["/app/auditor/notifications", "notifications", "AUDITOR"],
  ["/app/manager/overview", "manager-overview", "HEALTH_MANAGER"], ["/app/manager/organization", "manager-organization", "HEALTH_MANAGER"], ["/app/manager/locations-rooms", "manager-locations-rooms", "HEALTH_MANAGER"], ["/app/manager/staff", "manager-staff", "HEALTH_MANAGER"], ["/app/manager/services", "manager-services", "HEALTH_MANAGER"],
  ["/app/manager/practitioners", "manager-practitioners", "HEALTH_MANAGER"], ["/app/manager/privacy", "manager-privacy", "HEALTH_MANAGER"],
  ["/app/manager/care-relationships", "manager-care-relationships", "HEALTH_MANAGER"],
  ["/app/manager/availability", "manager-availability", "HEALTH_MANAGER"],
  ["/administration/overview", "administration-overview", "SYSADMIN"],
  ["/administration/users", "administration-users", "SYSADMIN"], ["/administration/users/new", "administration-user-new", "SYSADMIN"],
  ["/administration/users/:id", "administration-user", "SYSADMIN"], ["/administration/users/:id/assignment", "administration-user-assignment", "SYSADMIN"],
  ["/administration/roles", "administration-roles", "SYSADMIN"], ["/administration/sessions", "administration-sessions", "SYSADMIN"],
  ["/administration/security", "administration-security", "SYSADMIN"],
  ["/app/staff", "staff-placeholder", "STAFF_ANY"],
  ["/administration", "administration-users", "SYSADMIN"],
]);

export function matchRoute(pathname) {
  const clean = pathname !== "/" ? pathname.replace(/\/$/, "") : pathname;
  for (const [pattern, name, role] of ROUTES) {
    const keys = [];
    const source = pattern.replace(/:[^/]+/g, (part) => { keys.push(part.slice(1)); return "([^/]+)"; });
    const match = clean.match(new RegExp(`^${source}$`));
    if (match) {
      let params;
      try { params = Object.fromEntries(keys.map((key, index) => [key, decodeURIComponent(match[index + 1])])); } catch { return null; }
      if (params.context && !["patient", "staff", "administration"].includes(params.context)) return null;
      if (Object.values(params).some((value) => /[/\\?#]/.test(value))) return null;
      return { pattern, name, role, params };
    }
  }
  return null;
}

export function contextBase(session) {
  if (session?.account_context === "PATIENT") return "/patient";
  if (session?.account_context === "ADMINISTRATION") return "/administration";
  return "/staff";
}

// C02: a pending session (password verified, second factor not yet) has exactly one place to go.
export function isPendingMfa(session) { return Boolean(session?.mfa_state) && session.mfa_state !== "SATISFIED"; }

// After "sign in again" (step-up for factor changes) the user returns to an exact, allow-listed in-app path only.
// C02.1: also the exact page of one account (lower-case UUID), where an administrator signs in again before an MFA reset.
const RETURN_PATHS = Object.freeze(["/app/account/security"]);
const ADMIN_USER_PATH = /^\/administration\/users\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export function safeReturnPath(candidate) { return typeof candidate === "string" && (RETURN_PATHS.includes(candidate) || ADMIN_USER_PATH.test(candidate)) ? candidate : null; }

export function landingPath(session) {
  if (session?.mfa_state === "CHALLENGE") return `${contextBase(session)}/mfa`;
  if (session?.mfa_state === "ENROLLMENT") return `${contextBase(session)}/mfa/setup`;
  const role = session?.active_role?.role_code;
  if (role === "PATIENT") return "/app/patient/home";
  if (role === "RECEPTION") return "/app/reception/today";
  if (role === "DOCTOR") return "/app/doctor/today";
  if (role === "NURSE") return "/app/nurse/today";
  if (role === "AUDITOR") return "/app/auditor/audit";
  if (role === "HEALTH_MANAGER") return "/app/manager/organization";
  if (role === "SYSADMIN") return "/administration/users";
  return "/app/staff";
}

// C10.1 D: /app/staff is not a workspace. A role with its own authorized landing is sent there (the active role is only
// read, never changed); null means no landing is known and the accessible fallback page is shown instead of a loop.
export function staffPlaceholderTarget(session) {
  if (!session) return null;
  const target = landingPath(session);
  return target !== "/app/staff" ? target : null;
}

export function createRouter({ onRoute, windowRef = window }) {
  let controller = null;
  // What the current route would lose: the guard of its unsaved text, and the clinical writes whose outcome is not known yet
  // (C08, R01-BL-19). Both belong to one route: the next one starts from nothing.
  let isDirty = () => false;
  let holds = new Set();
  let index = 0;
  let restoring = false;
  let confirmedHistoryIndex = null;
  let pendingLeaveDialog = null;
  windowRef.history.replaceState({ ...windowRef.history.state, salusIndex: index }, "", windowRef.location.pathname + (windowRef.location.search || "") + (windowRef.location.hash || ""));
  // The browser's native beforeunload prompt is required for reload/exit.
  // Only SPA navigation gets a branded <dialog>; no state is discarded until confirmation.
  const canLeave = () => !holds.size && !isDirty();
  // Leaving never cancels what was sent: the question says so, and it never names a patient.
  const leaveQuestion = () => {
    const lost = isDirty();
    if (!holds.size) return { title: "Modifiche non salvate", text: "Se lasci questa pagina perderai le modifiche.", plain: "Sono presenti modifiche non salvate. Vuoi uscire e perderle?" };
    // A hold may bring its own sentence when the generic one would be untrue for it (C09: an export has no history to check).
    const own = [...holds].find((item) => item.text)?.text;
    const text = `${own || "L’esito dell’invio non è ancora arrivato. Uscire non annulla la richiesta: i dati potrebbero essere registrati comunque e qui non ne vedresti l’esito. Prima di ripetere l’operazione controlla lo storico."}${lost ? " Il testo non ancora salvato andrà perso." : ""}${[...holds].map((item) => (item.note ? ` ${item.note}` : "")).join("")}`;
    return { title: "Registrazione in corso", text, plain: `${text} Vuoi uscire?` };
  };
  let leaveAction = null;
  const requestLeave = (continueNavigation, { replace = false } = {}) => {
    // RV8-3: «Esci» chosen while a question is already open (expiry warning above it) is what the question is now about.
    if (pendingLeaveDialog) { if (replace) leaveAction = continueNavigation; return; }
    leaveAction = continueNavigation;
    const doc = windowRef.document;
    // Preserve lightweight, non-DOM router consumers (unit tests/embedders).
    if (!doc?.createElement || !doc.querySelector?.("#overlay-root")) {
      if (windowRef.confirm?.(leaveQuestion().plain)) continueNavigation();
      return;
    }
    const { title, text } = leaveQuestion();
    const stay = h("button", { type: "button", className: "button", text: "Resta qui" });
    const leave = h("button", { type: "button", className: "button button--danger-outline", text: "Lascia pagina" });
    const close = h("button", { type: "button", className: "icon-button state-dialog__close", "aria-label": "Chiudi finestra" }, icon("x"));
    const dialog = h("dialog", { className: "state-dialog state-dialog--unsaved", "aria-labelledby": "salus-unsaved-title", "aria-describedby": "salus-unsaved-description" },
      close,
      h("div", { className: "dialog__body" },
        h("span", { className: "state-dialog__icon", "aria-hidden": "true" }, icon("triangle-alert")),
        h("h2", { id: "salus-unsaved-title", text: title }),
        h("p", { id: "salus-unsaved-description", role: "status", text })),
      h("div", { className: "dialog__actions" }, stay, leave));
    pendingLeaveDialog = dialog;
    const clearPending = () => { if (pendingLeaveDialog === dialog) pendingLeaveDialog = null; };
    stay.addEventListener("click", () => { clearPending(); dialog.close(); });
    close.addEventListener("click", () => { clearPending(); dialog.close(); });
    leave.addEventListener("click", () => {
      if (!dialog.open) return;
      clearPending(); dialog.close();
      leaveAction();
    });
    // The native 'close' event is asynchronous: clear state synchronously on Escape
    // so an immediate second navigation can still present a new confirmation.
    dialog.addEventListener("cancel", clearPending, { once: true });
    dialog.addEventListener("close", clearPending, { once: true });
    mountDialog(dialog, doc.activeElement);
    stay.focus();
  };
  /** A clinical write starts: until the returned function is called, leaving this route is asked (`note`: what else is lost).
   * The outcome, whatever it is, belongs to the page: a question still open is corrected once the page has taken it, neither
   * closed under the pointer of the user nor turned into a claim that the data were recorded (RV5-2). */
  const holder = (signal) => {
    const mine = holds;
    return (note = "", text = "") => {
      if (signal.aborted) return () => {};
      const token = { note, text }; mine.add(token);
      return () => {
        if (!mine.delete(token) || mine.size || mine !== holds || !pendingLeaveDialog) return;
        const dialog = pendingLeaveDialog;
        setTimeout(() => {
          if (pendingLeaveDialog !== dialog || mine !== holds || mine.size) return;
          dialog.querySelector("#salus-unsaved-title").textContent = "Invio terminato";
          dialog.querySelector("#salus-unsaved-description").textContent = `Resta qui per leggere l’esito.${isDirty() ? " Se lasci questa pagina perderai le modifiche non salvate." : ""}`;
        }, 0);
      };
    };
  };
  /** Runs `action` now, or after the user has accepted to leave. */
  const confirmLeave = (action, options) => { if (canLeave()) action(); else requestLeave(action, options); };
  const dispatch = async ({ focus = true } = {}) => {
    controller?.abort();
    controller = new AbortController();
    isDirty = () => false; holds = new Set();
    const signal = controller.signal;
    await onRoute(matchRoute(windowRef.location.pathname), { signal, focus, setLeaveGuard: (guard) => { if (!signal.aborted) isDirty = guard; }, holdLeave: holder(signal) });
  };
  const navigate = (path, { replace = false, force = false } = {}) => {
    if (!force && !canLeave()) {
      // Keep existing content and form values visible until user explicitly leaves.
      requestLeave(() => navigate(path, { replace, force: true }));
      return false;
    }
    if (path === windowRef.location.pathname) return dispatch();
    if (!replace) index += 1;
    windowRef.history[replace ? "replaceState" : "pushState"]({ salusIndex: index }, "", path);
    return dispatch();
  };
  const popstate = (event) => {
    if (restoring) { restoring = false; return; }
    const nextIndex = event?.state?.salusIndex ?? index;
    if (confirmedHistoryIndex === nextIndex) {
      confirmedHistoryIndex = null;
      index = nextIndex;
      return dispatch();
    }
    if (!canLeave()) {
      // Return to the dirty page before showing the asynchronous application dialog.
      const delta = nextIndex - index;
      restoring = true;
      windowRef.history.go(-delta);
      requestLeave(() => {
        confirmedHistoryIndex = nextIndex;
        windowRef.history.go(delta);
      });
      return;
    }
    index = nextIndex;
    return dispatch();
  };
  const beforeunload = (event) => { if (!canLeave()) { event.preventDefault(); event.returnValue = ""; } };
  const click = (event) => {
    const anchor = event.target.closest?.("a[data-route]");
    if (!anchor || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (anchor.origin !== windowRef.location.origin || anchor.target || anchor.hasAttribute("download")) return;
    event.preventDefault();
    navigate(anchor.pathname + anchor.search + anchor.hash);
  };
  windowRef.addEventListener("popstate", popstate);
  windowRef.addEventListener("beforeunload", beforeunload);
  windowRef.document.addEventListener("click", click);
  return { start: dispatch, navigate, canLeave, confirmLeave, abort: () => { isDirty = () => false; holds = new Set(); controller?.abort(); }, destroy: () => {
    pendingLeaveDialog?.close?.(); pendingLeaveDialog = null;
    isDirty = () => false; holds = new Set(); controller?.abort(); windowRef.removeEventListener("popstate", popstate); windowRef.removeEventListener("beforeunload", beforeunload); windowRef.document.removeEventListener("click", click);
  } };
}

/** R01-BL-25: a later reading can replace the whole page with a service error (retry, reload after a write): as long as the
 * page has no h1, the heading of that error is the title. Nothing is announced: the error is an alert. */
export function keepPageHeading({ root, signal, Observer = globalThis.MutationObserver, document = globalThis.document }) {
  if (!Observer || signal?.aborted) return;
  const observer = new Observer(() => { if (!signal?.aborted && !root.querySelector("h1")) errorAsTitle(root, document); });
  observer.observe(root, { childList: true, subtree: true });
  signal?.addEventListener("abort", () => observer.disconnect(), { once: true });
}

function errorAsTitle(root, document) {
  const errorHeading = root.querySelector(".service-error h2");
  if (!errorHeading) return null;
  const heading = document.createElement("h1");
  heading.className = errorHeading.className;
  heading.textContent = errorHeading.textContent;
  errorHeading.replaceWith(heading);
  return heading;
}

/** C04-F12 / C04.1 F48: a page that renders its h1 after loading data is announced when that h1 appears (once, while the
 * route lives). The tab title no longer depends on it (static per route, route-titles.mjs). F55b/F74: when the page shows
 * only a service error, that error's heading becomes the page h1, so every route ends up with one h1 and one announcement.
 * Returns true while it waits (the caller then leaves the route announcement to onHeading). */
export function followLateHeading({ root, signal, onHeading, Observer = globalThis.MutationObserver, document = globalThis.document }) {
  if (root.querySelector("h1") || !Observer || signal?.aborted) return false;
  const observer = new Observer(() => {
    if (signal?.aborted) { observer.disconnect(); return; }
    const heading = root.querySelector("h1") || errorAsTitle(root, document);
    if (heading) { observer.disconnect(); onHeading(heading.textContent.trim()); }
  });
  observer.observe(root, { childList: true, subtree: true });
  signal?.addEventListener("abort", () => observer.disconnect(), { once: true });
  return true;
}
