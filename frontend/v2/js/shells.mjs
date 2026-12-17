import { icon } from "./icons.mjs";
import { alertBox, brand, displayName, formatDate, h, initials, loadingState, mountDialog, setBusy } from "./components.mjs";
import { normalizePage } from "./pagination-state.mjs";
import { NOTIFICATIONS_CHANGED } from "./audit-notifications.mjs";
import { receptionHeaderContext } from "./reception-logic.mjs";

const ROLE_NAV = Object.freeze({
  RECEPTION: [
    ["/app/reception/today", "house", "Panoramica", "appointment.manage"],
    ["/app/reception/agenda", "calendar-days", "Agenda", "appointment.manage"],
    ["/app/reception/patients", "users", "Pazienti", "patient.read.demographics"],
    ["/app/reception/book", "calendar-plus", "Prenotazioni", "appointment.create"],
    ["/app/reception/notifications", "bell", "Notifiche", "notification.read"],
  ],
  DOCTOR: [
    ["/app/doctor/today", "house", "Oggi", "clinical.dossier.read"],
    ["/app/doctor/accesses", "calendar-days", "Accessi", "encounter.manage"],
    ["/app/doctor/patients", "users", "Pazienti assegnati", "clinical.dossier.read"],
    ["/app/doctor/reports", "file-text", "Referti", "report.read"],
    ["/app/doctor/notifications", "bell", "Notifiche", "notification.read"],
  ],
  NURSE: [
    ["/app/nurse/today", "house", "Oggi", "clinical.dossier.read"],
    ["/app/nurse/accesses", "calendar-days", "Accessi assegnati", "clinical.dossier.read"],
    ["/app/nurse/activities", "file-text", "Attività", "observation.create"],
    ["/app/nurse/notifications", "bell", "Notifiche", "notification.read"],
  ],
  AUDITOR: [
    ["/app/auditor/audit", "file-text", "Registro audit", "audit.read"],
    ["/app/auditor/exports", "download", "Esportazioni", "audit.export"],
    ["/app/auditor/notifications", "bell", "Notifiche", "notification.read"],
  ],
  HEALTH_MANAGER: [
    ["/app/manager/overview", "house", "Panoramica", "organization.read"],
    ["/app/manager/organization", "building", "Organizzazione", "organization.read"],
    ["/app/manager/locations-rooms", "building", "Sedi e stanze", "organization.read"],
    ["/app/manager/services", "file-text", "Prestazioni", "catalog.read"],
    ["/app/manager/staff", "users", "Staff", "staff.read"],
    ["/app/manager/practitioners", "user-round", "Professionisti", "staff.read"],
    ["/app/manager/availability", "calendar-days", "Disponibilità", "organization.manage"],
    ["/app/manager/privacy", "shield", "Privacy", "privacy.notice.manage"],
    ["/app/manager/care-relationships", "arrow-left-right", "Relazioni assistenziali", "care_relationship.manage"],
  ],
  SYSADMIN: [
    ["/administration/overview", "house", "Panoramica", "identity.user.read"],
    ["/administration/users", "users", "Utenti", "identity.user.read"],
    ["/administration/roles", "shield", "Ruoli", "identity.role.read"],
    ["/administration/sessions", "clock", "Sessioni", "identity.session.manage"],
    ["/administration/security", "shield-check", "Sicurezza", "audit.read.security"],
  ],
});

const PATIENT_NAV = Object.freeze([
  ["/app/patient/home", "house", "Home"],
  ["/app/patient/appointments", "calendar-days", "Appuntamenti"],
  ["/app/patient/reports", "file-text", "Referti"],
  ["/app/patient/profile", "user-round", "Profilo"],
]);

function patientNavIsCurrent(path, href) {
  if (href === "/app/patient/profile" && path === "/app/patient/privacy") return true;
  return path === href || path.startsWith(`${href}/`);
}

function staffNavIsCurrent(role, path, href) {
  if (role === "NURSE" && /^\/app\/nurse\/encounters\/[^/]+/.test(path)) return href === "/app/nurse/activities";
  if (role === "DOCTOR") {
    const encounter = /^\/app\/doctor\/encounters\/[^/]+(?:\/(observations|conditions|report))?$/.exec(path);
    if (href === "/app/doctor/today" && encounter && encounter[1] !== "report") return true;
    if (href === "/app/doctor/reports" && (path.startsWith("/app/doctor/reports") || (encounter && encounter[1] === "report"))) return true;
  }
  return path === href || path.startsWith(`${href}/`);
}

const NOTIFICATION_ROUTES = Object.freeze({
  RECEPTION: "/app/reception/notifications",
  DOCTOR: "/app/doctor/notifications",
  NURSE: "/app/nurse/notifications",
  AUDITOR: "/app/auditor/notifications",
});

let accountMenuSequence = 0;

function shellFooter(kind = "staff") {
  const legal = h("div", { className: "app-footer__legal" }, h("span", { text: "© 2026 Salus." }), h("span", { text: kind === "patient" ? "Un’organizzazione più sana, insieme." : "Tutti i diritti riservati." }));
  const meta = h("div", { className: "app-footer__links" });
  // Only supported routes are interactive; informational copy is not a fake link list.
  if (kind === "patient") meta.append(h("a", { href: "/app/patient/privacy", "data-route": true, text: "Privacy" }));
  meta.append(h("span", { className: "app-footer__information", text: "Informazioni su accessibilità e assistenza" }));
  return h("footer", { className: `app-footer app-footer--${kind}` }, legal, meta);
}

function accountMenu(session, logout, { signal, showHeaderRole = true, compactHeaderName = false, avatarOnly = false, profileHref } = {}) {
  // C03-F01 / ADR-043 D5: Reception shows the staff name from the session workplace (other roles: backlog).
  const roleCode = session.active_role?.role_code;
  const name = (roleCode === "RECEPTION" && receptionHeaderContext(session).name) || displayName(session);
  const triggerName = compactHeaderName ? (name.trim().split(/\s+/)[0] || name) : name;
  const role = session.active_role.role_display_name || session.active_role.role_code;
  const avatarText = initials(name);
  const visibleLabel = avatarOnly ? avatarText : [avatarText, triggerName, showHeaderRole ? role : ""].filter(Boolean).join(" ");
  const menuLabel = !avatarOnly && triggerName === name ? "Apri menu account" : `Apri menu account di ${name}`;
  const organization = session.organization?.name;
  const id = `account-menu-${++accountMenuSequence}`;
  const wrapper = h("div", { className: "account-menu" });
  const copy = h("span", { className: "app-header__account-copy" }, h("span", { className: "profile-name", text: triggerName }));
  if (showHeaderRole) copy.append(" ", h("span", { className: "profile-role", text: role }));
  const button = h("button", {
    className: "account-menu__button",
    type: "button",
    "aria-expanded": "false",
    "aria-controls": id,
    "aria-label": `${visibleLabel} · ${menuLabel}`,
  }, h("span", { className: "avatar", text: avatarText }), avatarOnly ? null : [" ", copy], icon("chevron-down"));
  const popover = h("div", { className: "account-menu__popover", id, hidden: true, "aria-label": "Account" },
    h("div", { className: "account-menu__identity" },
      h("span", { className: "avatar avatar--large", text: initials(name) }),
      h("div", { className: "account-menu__identity-copy" }, h("strong", { text: name }), h("span", { className: "profile-role", text: role }), organization ? h("span", { className: "profile-role", text: organization }) : null)
    ),
    h("div", { className: "account-menu__actions" },
      profileHref ? h("a", { className: "account-menu__action", href: profileHref, "data-route": true }, icon("user-round"), h("span", { text: "Il mio profilo" })) : null,
      h("a", { className: "account-menu__action", href: "/app/account/security", "data-route": true, onClick: () => close() }, icon("shield-check"), h("span", { text: "Sicurezza account" })),
      h("button", { className: "account-menu__action", type: "button", onClick: () => { close(); logout(); } }, icon("log-out"), h("span", { text: "Esci" }))
    )
  );
  const close = ({ restoreFocus = false } = {}) => {
    if (popover.hidden) return;
    popover.hidden = true;
    button.setAttribute("aria-expanded", "false");
    if (restoreFocus) button.focus();
  };
  const open = ({ fromKeyboard = false } = {}) => {
    popover.hidden = false;
    button.setAttribute("aria-expanded", "true");
    // Keyboard users enter the available action; pointer users retain their pointer context.
    if (fromKeyboard) popover.querySelector(".account-menu__action")?.focus();
  };
  button.addEventListener("click", (event) => popover.hidden ? open({ fromKeyboard: event.detail === 0 }) : close());
  wrapper.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !popover.hidden) {
      event.preventDefault();
      close({ restoreFocus: true });
    }
  });
  if (signal) document.addEventListener("pointerdown", (event) => { if (!popover.hidden && !wrapper.contains(event.target)) close(); }, { signal });
  wrapper.append(button, popover);
  return wrapper;
}

function notificationIcon(row) {
  if (String(row?.type || "").startsWith("REPORT_")) return "file-text";
  if (String(row?.type || "").startsWith("APPOINTMENT_")) return "calendar-days";
  return "bell";
}

function notificationTime(row) {
  if (!row?.created_at) return "";
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(row.created_at).getTime()) / 1000));
  if (Number.isFinite(seconds)) {
    if (seconds < 60) return "adesso";
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min fa`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} ore fa`;
    if (seconds < 172800) return "ieri";
    if (seconds < 7 * 86400) return `${Math.floor(seconds / 86400)} giorni fa`;
  }
  return formatDate(row.created_at, { dateStyle: "short", timeStyle: "short" });
}

/** C03.1 F26: bounded unread-badge refresh. One page_size=1 request per minute while the tab is visible, one at once
 * when the tab becomes visible again; the route signal (aborted on navigation) stops it. No signal, no timer.
 * SEC-C031-01: scheduled refreshes are unattended, so `refresh` receives `{ background: true }` and the request must
 * not extend the idle session expiry. */
export function scheduleBadgeRefresh(refresh, { signal, intervalMs = 60000, doc = globalThis.document, setTimer = setInterval, clearTimer = clearInterval } = {}) {
  if (!signal || signal.aborted) return null;
  const visibleRefresh = () => { if (doc.visibilityState === "visible") refresh({ background: true }); };
  const timer = setTimer(visibleRefresh, intervalMs);
  doc.addEventListener("visibilitychange", visibleRefresh, { signal });
  signal.addEventListener("abort", () => clearTimer(timer), { once: true });
  return timer;
}

function notificationButton(api, { allHref, showCount = false, signal } = {}) {
  const trigger = h("button", { className: "icon-button notification-trigger", type: "button", "aria-label": "Apri notifiche" }, icon("bell"));
  const countBadge = h("span", { className: "notification-trigger__count", hidden: true, "aria-hidden": "true" });
  trigger.append(countBadge);
  let countGeneration = 0;
  const refreshCount = async ({ background = false } = {}) => {
    if (!showCount) return;
    const current = ++countGeneration;
    let unread;
    try {
      const { payload } = await api.listNotifications({ state: "UNREAD", page: 1, page_size: 1 }, { background });
      unread = Number(payload.total ?? payload.items?.length ?? 0);
    } catch { return; /* Keep the last known count until a successful refresh. */ }
    if (current !== countGeneration) return;
    countBadge.textContent = unread > 9 ? "9+" : String(unread);
    countBadge.hidden = !unread;
    trigger.setAttribute("aria-label", unread ? `Apri notifiche, ${countBadge.textContent} da leggere` : "Apri notifiche");
  };
  document.addEventListener(NOTIFICATIONS_CHANGED, refreshCount, { signal });
  refreshCount();
  if (showCount) scheduleBadgeRefresh(refreshCount, { signal });
  trigger.onclick = async () => {
    const body = h("div", { className: "drawer__body" }, loadingState("Caricamento notifiche…"));
    const markAll = h("button", { className: "notification-drawer__mark-all", type: "button", text: "Segna tutte come lette", disabled: true });
    const drawer = h("dialog", { className: "drawer notification-drawer", "aria-labelledby": "notification-drawer-title" },
      h("header", { className: "drawer__header" }, h("h2", { id: "notification-drawer-title", text: "Notifiche" }), markAll, h("button", { className: "icon-button", type: "button", "aria-label": "Chiudi notifiche", onClick: () => drawer.close() }, icon("x"))),
      body
    );
    drawer.addEventListener("click", (event) => { if (event.target === drawer) drawer.close(); });
    if (allHref) drawer.append(h("footer", { className: "drawer__footer" }, h("a", { className: "button button--block", href: allHref, "data-route": true }, h("span", { text: "Vedi tutte" }), icon("arrow-right"))));
    mountDialog(drawer, trigger);
    const seen = new Set();
    // ETag writes for a row and for the entire drawer must not overlap.
    let bulkBusy = false;
    let individualPending = 0;
    const syncRowActions = () => {
      body.querySelectorAll(".notification-item__action").forEach(button => {
        button.disabled = bulkBusy;
      });
    };
    const syncMarkAll = async () => {
      if (bulkBusy || individualPending) { markAll.disabled = true; return; }
      // The current page may contain only READ items while later pages contain UNREAD.
      // Query the authoritative unread projection instead of guessing from visible rows.
      if (body.querySelector(".notification-item--unread")) { markAll.disabled = false; return; }
      markAll.disabled = true;
      try {
        const unreadPage = await api.listNotifications({ state: "UNREAD", page: 1, page_size: 1 });
        if (drawer.open && !bulkBusy && !individualPending) markAll.disabled = Number(unreadPage.payload.total ?? unreadPage.payload.items?.length ?? 0) <= 0;
      } catch { /* Keep action disabled when unread count cannot be established. */ }
    };
    markAll.onclick = async () => {
      if (markAll.disabled || bulkBusy || individualPending) return;
      bulkBusy = true;
      syncRowActions();
      setBusy(markAll, true, "Aggiornamento…");
      try {
        await api.markAllNotificationsRead();
        document.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
        seen.clear();
        await load(1);
      } catch {
        body.prepend(alertBox("Impossibile confermare l’aggiornamento. Riprova.", "danger"));
      }
      finally {
        bulkBusy = false;
        setBusy(markAll, false);
        syncRowActions();
        await syncMarkAll();
      }
    };
    const load = async (page = 1) => {
      const result = await api.listNotifications({ page, page_size: 25 });
      if (!drawer.open) return;
      const data = normalizePage(result.payload, page);
      const list = page === 1 ? h("div", { className: "notification-list" }) : body.querySelector(".notification-list");
      if (page === 1) body.replaceChildren(list);
      for (const row of data.items) {
        if (seen.has(row.public_id)) continue;
        seen.add(row.public_id);
        const article = h("article", { className: `notification-item${row.state === "UNREAD" ? " notification-item--unread" : ""}` },
          row.state === "UNREAD" ? h("span", { className: "notification-item__dot", "aria-hidden": "true" }) : h("span", { className: "notification-item__dot notification-item__dot--read", "aria-hidden": "true" }),
          h("span", { className: "notification-item__icon", "aria-hidden": "true" }, icon(notificationIcon(row))),
          h("div", { className: "notification-item__content" },
            h("div", { className: "notification-item__heading" }, h("strong", { text: row.title }), row.created_at ? h("time", { datetime: row.created_at, text: notificationTime(row) }) : null),
            row.message ? h("p", { text: row.message }) : null,
            h("span", { className: "sr-only", text: row.state === "UNREAD" ? "Non letta" : "Letta" })
          )
        );
        if (row.state === "UNREAD") article.querySelector(".notification-item__content").append(h("button", { className: "notification-item__action", type: "button", text: "Segna come letta", onClick: async (event) => {
          const button = event.currentTarget;
          if (bulkBusy || button.disabled) return;
          individualPending++;
          markAll.disabled = true;
          setBusy(button, true, "Aggiornamento…");
          try {
            await api.markNotificationRead(row.public_id, `"notification:${row.public_id}:${row.version}"`);
            article.classList.remove("notification-item--unread");
            article.querySelector(".notification-item__dot")?.classList.add("notification-item__dot--read");
            article.querySelector(".sr-only").textContent = "Letta";
            button.remove(); document.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
          } catch {
            article.querySelector(".alert")?.remove();
            article.querySelector(".notification-item__content").append(alertBox("Aggiornamento non riuscito. Riprova.", "danger"));
          } finally {
            individualPending--;
            if (button.isConnected) setBusy(button, false);
            await syncMarkAll();
          }
        }}));
        list.append(article);
      }
      list.querySelector("[data-load-more]")?.remove();
      if (!list.childElementCount) list.append(h("div", { className: "notification-empty" }, icon("bell"), h("strong", { text: "Nessuna notifica" }), h("p", { text: "Non ci sono nuove comunicazioni." })));
      await syncMarkAll();
      if (data.hasNext) list.append(h("button", { className: "button button--secondary button--block", type: "button", dataset: { loadMore: "true" }, text: "Carica altre", onClick: async (event) => {
        const button = event.currentTarget;
        setBusy(button, true);
        try { await load(data.page + 1); } finally { if (button.isConnected) setBusy(button, false); }
      } }));
    };
    const loadWithRecovery = async () => {
      try { await load(1); }
      catch { if (drawer.open) body.replaceChildren(h("div", { role: "alert", className: "notification-drawer__error" }, h("p", { text: "Notifiche non disponibili." }), h("button", { className: "button button--secondary", type: "button", text: "Riprova", onClick: loadWithRecovery }))); }
    };
    await loadWithRecovery();
  };
  return trigger;
}

function sidebarHelp() {
  return h("div", { className: "sidebar__help" }, icon("circle-help"), h("div", {}, h("strong", { text: "Supporto" }), h("p", { text: "Hai bisogno di aiuto?" })));
}

function staffContext(session) {
  const role = session.active_role.role_code;
  // C03-F01: for Reception the header shows the real organization and site (or every site) of the active role.
  const reception = role === "RECEPTION" ? receptionHeaderContext(session) : null;
  const primary = reception?.primary || session.organization?.name || "Centro Salus";
  const secondary = reception?.secondary || session.location?.name || (role === "HEALTH_MANAGER" ? "Governance organizzativa" : role === "RECEPTION" ? "Poliambulatorio" : role === "DOCTOR" ? "Poliambulatorio Salus" : "Workspace staff");
  return h("div", { className: "app-header__context" }, icon(role === "HEALTH_MANAGER" || role === "RECEPTION" || role === "DOCTOR" || role === "NURSE" ? "map-pin" : "building"), h("div", {}, h("strong", { text: primary }), h("span", { className: "profile-role", text: secondary })));
}

function administrationBrand() {
  return h("div", { className: "app-header__administration-brand" }, brand(), h("span", { className: "app-header__administration-label", text: "Administration" }));
}

export function staffShell({ session, store, api, signal, path, logout, content }) {
  const role = session.active_role.role_code;
  const isAdmin = role === "SYSADMIN";
  // C03.1 C031-A1 (axe landmark-unique): the complementary landmark keeps a name when the drawer is closed.
  const SIDEBAR_LABEL = "Barra laterale";
  const sidebar = h("aside", { className: "sidebar", id: "staff-navigation", "data-open": "false", "aria-label": SIDEBAR_LABEL });
  const list = h("ul", { className: "nav-list" });
  const navigation = ROLE_NAV[role] || [];
  for (const [href, iconName, label, capability] of navigation.filter((item) => store.hasCapability(item[3]))) {
    list.append(h("li", {}, h("a", { className: "nav-link", href, "data-route": true, "aria-current": staffNavIsCurrent(role, path, href) ? "page" : undefined }, icon(iconName), h("span", { text: label }))));
  }
  sidebar.append(h("nav", { "aria-label": isAdmin ? "Administration" : "Area staff" }, list), sidebarHelp());

  const menuButton = h("button", { className: "icon-button mobile-menu-button", type: "button", "aria-controls": "staff-navigation", "aria-expanded": "false", "aria-label": "Apri navigazione" }, icon("menu"));
  const backdrop = h("button", { className: "sidebar-backdrop", type: "button", tabindex: "-1", hidden: true, "aria-label": "Chiudi navigazione", "aria-hidden": "true" });
  const closeButton = h("button", { className: "sidebar__close mobile-menu-button", type: "button", onClick: () => toggle(false) }, icon("x"), h("span", { text: "Chiudi" }));
  const media = matchMedia("(max-width: 63.99rem)");
  const skipLink = document.querySelector(".skip-link");
  sidebar.inert = media.matches;
  sidebar.prepend(closeButton);

  const toggle = (open) => {
    const wasOpen = sidebar.dataset.open === "true";
    const active = document.activeElement;
    sidebar.dataset.open = String(open);
    backdrop.hidden = !open;
    menuButton.setAttribute("aria-expanded", String(open));
    sidebar.inert = media.matches && !open;
    header.inert = open;
    contentColumn.inert = open;
    if (skipLink) skipLink.inert = open;

    if (open) {
      sidebar.setAttribute("role", "dialog");
      sidebar.setAttribute("aria-modal", "true");
      sidebar.setAttribute("aria-label", "Navigazione");
      document.addEventListener("keydown", handleDrawerKeydown);
      closeButton.focus();
    } else {
      sidebar.removeAttribute("role");
      sidebar.removeAttribute("aria-modal");
      sidebar.setAttribute("aria-label", SIDEBAR_LABEL);
      document.removeEventListener("keydown", handleDrawerKeydown);
      if (wasOpen && menuButton.isConnected && !signal?.aborted) {
        if (media.matches) menuButton.focus();
        else if (!list.contains(active)) {
          (list.querySelector('[aria-current="page"]') || list.querySelector("a[href]") || content).focus();
        }
      }
    }
  };
  menuButton.onclick = () => toggle(sidebar.dataset.open !== "true");
  backdrop.onclick = () => toggle(false);

  function handleDrawerKeydown(event) {
    // A native modal can open above the drawer, for example the session warning.
    if (event.defaultPrevented || document.querySelector("dialog:modal")) return;
    if (event.key === "Escape") {
      event.preventDefault();
      toggle(false);
    } else if (event.key === "Tab") {
      const last = list.querySelector("li:last-child a[href]") || closeButton;
      const active = document.activeElement;
      const wrap = !sidebar.contains(active) || active === (event.shiftKey ? closeButton : last);
      if (wrap) {
        event.preventDefault();
        (event.shiftKey ? last : closeButton).focus();
      }
    }
  }
  media.addEventListener("change", () => toggle(false), signal ? { signal } : {});
  signal?.addEventListener("abort", () => toggle(false), { once: true });

  const notificationHref = NOTIFICATION_ROUTES[role];
  const header = h("header", { className: `app-header${isAdmin ? " app-header--administration" : ""}` },
    menuButton,
    isAdmin ? administrationBrand() : brand(),
    isAdmin ? h("div", { className: "app-header__context app-header__context--administration" }, icon("settings"), h("div", {}, h("strong", { text: "Contesto amministrativo" }), h("span", { className: "profile-role", text: session.organization?.name || "Gestione utenti e sicurezza" }))) : staffContext(session),
    h("div", { className: "app-header__actions" },
      store.hasCapability("notification.read") ? notificationButton(api, { allHref: notificationHref, showCount: role === "RECEPTION" || role === "DOCTOR" || role === "NURSE", signal }) : null,
      accountMenu(session, logout, { signal })
    )
  );
  const contentColumn = h("div", { className: "app-content-column" }, content, shellFooter("staff"));
  return h("div", { className: `app-shell ${isAdmin ? "administration-shell" : `staff-shell${role === "RECEPTION" ? " staff-shell--reception" : role === "DOCTOR" ? " staff-shell--doctor" : role === "NURSE" ? " staff-shell--nurse" : ""}`}` }, header, h("div", { className: "staff-layout" }, sidebar, backdrop, contentColumn));
}

export const administrationShell = staffShell;

function patientBrand() {
  return h("div", { className: "patient-brand-lockup" }, brand(), h("span", { className: "patient-brand-lockup__tagline", text: "Cura oggi, benessere domani" }));
}

export function patientShell({ session, store, api, signal, path, logout, content }) {
  const isHome = path === "/app/patient/home";
  const isAppointmentDetail = /^\/app\/patient\/appointments\/[^/]+$/.test(path);
  const isProfile = path === "/app/patient/profile";
  const nav = h("nav", { className: "patient-nav", "aria-label": "Portale Paziente" }, h("ul", { className: "nav-list" }, ...PATIENT_NAV.map(([href, iconName, label]) => h("li", {}, h("a", { className: "nav-link", href, "data-route": true, "aria-current": patientNavIsCurrent(path, href) ? "page" : undefined }, icon(iconName), h("span", { text: label }))))));
  if (isAppointmentDetail) nav.classList.add("patient-nav--iconic");
  const brandNode = patientBrand();
  const header = h("header", { className: `patient-header${isHome ? " patient-header--home" : ""}` }, brandNode, nav,
    h("div", { className: "patient-header__account" },
      // C04.1: the bell on every Patient page (one shared unread count); «Vedi tutte» opens the full page.
      store.hasCapability("notification.read") ? notificationButton(api, { allHref: "/app/patient/notifications", showCount: true, signal }) : null,
      accountMenu(session, logout, {
        signal, showHeaderRole: false, compactHeaderName: true, avatarOnly: isHome,
        profileHref: isHome ? "/app/patient/profile" : undefined,
      })
    ));
  const footer = isProfile
    ? h("footer", { className: "app-footer app-footer--patient patient-profile-footer" },
        h("div", { className: "patient-profile-footer__brand" }, h("strong", { text: "Salus" }), h("span", { "aria-hidden": "true", text: "|" }), h("span", { text: "Sistema informativo sanitario" })),
        h("span", { text: "Cura oggi, benessere domani." }))
    : shellFooter("patient");
  const contentColumn = h("div", { className: "patient-content-column" }, content, footer);
  const shellNode = h("div", { className: `app-shell patient-shell${isHome ? " patient-shell--home" : ""}${isAppointmentDetail ? " patient-shell--appointment-detail" : ""}${isProfile ? " patient-shell--profile" : ""}` }, header, contentColumn);
  // C04.1 F65: on phones the navigation is the bottom bar, so it follows the page in the DOM (header controls, page,
  // navigation); from 64rem it is the header's central menu again. One element, moved on breakpoint change.
  const compactNav = window.matchMedia("(max-width: 63.99rem)");
  const placeNav = () => { if (compactNav.matches) contentColumn.after(nav); else brandNode.after(nav); };
  placeNav();
  compactNav.addEventListener("change", placeNav, signal ? { signal } : {});
  return shellNode;
}

function authStory(context, variant) {
  if (variant === "login" && context === "patient") {
    return h("aside", { className: "auth-story auth-story--patient", "aria-label": "Servizi del Portale Paziente" },
      h("div", { className: "auth-story__content" },
        h("span", { className: "auth-story__rule", "aria-hidden": "true" }),
        h("h2", { text: "Il tuo percorso di cura, in un unico posto" }),
        h("p", { text: "Gestisci i tuoi appuntamenti, consulta i referti e rimani sempre aggiornato sulla tua salute, in modo semplice e sicuro." }),
        h("ul", { className: "auth-feature-list" },
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("calendar-days")), h("span", { text: "Prenota e gestisci le tue visite" })),
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("file-text")), h("span", { text: "Accedi ai tuoi referti in qualsiasi momento" })),
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("bell")), h("span", { text: "Ricevi comunicazioni importanti" }))
        ),
        h("p", { className: "auth-story__closing", text: "La tua salute. Sempre con te." })
      ),
      h("img", { className: "auth-story__patient-shapes", src: "/assets/illustrations/auth-patient-organic-shapes.png", alt: "", "aria-hidden": "true" }),
      h("img", { className: "auth-story__patient-scene", src: "/assets/illustrations/auth-patient-landscape.png", alt: "", "aria-hidden": "true" })
    );
  }
  if (variant === "login" && context === "staff") {
    return h("aside", { className: "auth-story auth-story--staff", "aria-label": "Workspace staff" },
      h("img", { className: "auth-story__staff-arcs", src: "/assets/illustrations/auth-staff-arcs.png", alt: "", "aria-hidden": "true" }),
      h("div", { className: "auth-story__content" },
        h("h2", { text: "Insieme per una sanità più vicina." }),
        h("span", { className: "auth-story__rule", "aria-hidden": "true" }),
        h("ul", { className: "auth-feature-list" },
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("users")), h("span", { text: "Professionisti" })),
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("settings")), h("span", { text: "Organizzazione" })),
          h("li", {}, h("span", { className: "auth-feature-list__icon" }, icon("shield-check")), h("span", { text: "Qualità delle cure" }))
        )
      )
    );
  }
  if (variant === "login" && context === "administration") {
    return h("aside", { className: "auth-story auth-story--administration", "aria-label": "Salus Administration" },
      h("div", { className: "auth-story__content" },
        h("h2", { text: "Sistemi sicuri per una sanità più efficiente." }),
        h("span", { className: "auth-story__rule", "aria-hidden": "true" }),
        h("p", { text: "Gestione, controllo e continuità operativa a supporto della cura." }),
        h("img", { className: "auth-story__shield", src: "/assets/illustrations/auth-admin-shield-gear.png", alt: "", "aria-hidden": "true" }),
        h("p", { className: "auth-story__closing", text: "Tecnologia responsabile per persone e comunità." })
      )
    );
  }
  if (variant === "activate") {
    return h("aside", { className: "auth-story auth-story--action", "aria-hidden": "true" },
      h("div", { className: "auth-story__content" },
        h("span", { className: "auth-story__rule" }),
        h("h2", { text: "Insieme per una sanità più vicina." })
      )
    );
  }
  return h("aside", { className: "auth-story auth-story--decorative", "aria-hidden": "true" });
}
function authArtwork(context, variant) {
  if (variant === "login" && context === "staff") return h("div", { className: "auth-artwork auth-artwork--staff", "aria-hidden": "true" }, h("img", { src: "/assets/illustrations/auth-staff-campus.png", alt: "" }), h("div", { className: "auth-campus-brand" }, brand()));
  if (variant === "login" && context === "administration") return h("div", { className: "auth-artwork auth-artwork--administration", "aria-hidden": "true" }, h("img", { src: "/assets/illustrations/auth-admin-geometric-bg.png", alt: "" }), h("p", { text: "Infrastrutture sicure per una sanità che cresce." }));
  if (variant === "activate") return h("div", { className: "auth-artwork auth-artwork--activation", "aria-hidden": "true" }, h("img", { src: "/assets/illustrations/auth-activation-geometric-leaves.png", alt: "" }));
  return h("div", { className: "auth-artwork auth-artwork--actions", "aria-hidden": "true" });
}
function authBrandHeader(context, variant) {
  const lockupKind = context === "staff" && variant === "login" ? "staff" : context === "administration" && variant === "login" ? "administration" : "standard";
  const lockup = h("div", { className: `auth-header__brand auth-header__brand--${lockupKind}` }, brand());
  if (lockupKind === "administration") lockup.append(h("span", { className: "auth-header__tagline", text: "Amministrazione" }));
  else if (lockupKind === "staff") lockup.append(h("span", { className: "auth-header__descriptor", text: "Sistema integrato per la sanità territoriale" }));
  else lockup.append(h("span", { className: "auth-header__tagline", text: "Cura oggi, benessere domani" }));
  return lockup;
}
export function authShell(content, context = "staff", variant = "login") {
  const motto = context === "administration" && variant === "login" ? "Affidabilità oggi. Una sanità migliore domani." : context === "patient" && variant === "login" ? "Un futuro più sano, insieme." : variant === "login" ? "Persone, cure, comunità." : "Persone, salute, comunità.";
  const footerMeta = h("span", { className: "auth-footer__meta" },
    h("span", { className: "auth-footer__links", text: "Informazioni su privacy, accessibilità e assistenza" }));
  // The portal has no alternate locale: do not suggest a non-existent dropdown.
  if (context === "patient" && variant === "login") footerMeta.append(h("span", { className: "auth-footer__locale", text: "Lingua: Italiano" }));
  return h("div", { className: `auth-shell auth-shell--${context} auth-shell--${variant}${context === "administration" ? " administration-auth" : ""}` },
    h("header", { className: "auth-header" }, authBrandHeader(context, variant), h("div", { className: "auth-header__motto" }, h("span", { text: motto }), h("span", { className: "auth-header__line", "aria-hidden": "true" }))),
    h("div", { className: "auth-stage" }, authStory(context, variant), h("main", { className: "auth-main", id: "main-content", tabindex: "-1" }, content), authArtwork(context, variant)),
    h("footer", { className: "auth-footer" }, h("span", { text: "© 2026 Salus. Tutti i diritti riservati." }), footerMeta));
}
