export const NOTIFICATIONS_CHANGED = "salus:notifications-changed";

/** C04 D7 (C04-F21): route of the resource a notification is about, for the role that reads it; null when that role
 * has no page for it (the row then offers no «Apri»). Reception keeps its C03 mapping. */
export function notificationTarget(row, roleCode) {
  const type = String(row?.resource_type || "").toUpperCase();
  const id = row?.resource_public_id;
  if (!id) return null;
  if (roleCode === "PATIENT") {
    if (type === "APPOINTMENT") return `/app/patient/appointments/${id}`;
    if (type === "REPORT") return `/app/patient/reports/${id}`;
    return null;
  }
  if (roleCode === "RECEPTION") {
    if (type.includes("APPOINTMENT")) return `/app/reception/appointments/${id}`;
    if (type.includes("PATIENT")) return `/app/reception/patients/${id}`;
  }
  return null;
}

export function createAuditNotificationsController({ api }) {
  return {
    listAudit: (filters = {}) => api.listAuditEvents(filters),
    exportAudit: (filters, reasonCode) => api.exportAuditEvents({ ...filters, reason_code: reasonCode }),
    listNotifications: (state) => api.listNotifications(state ? { state } : {}),
    markRead: (row) => api.markNotificationRead(
      row.public_id,
      `"notification:${row.public_id}:${row.version}"`,
    ),
  };
}

export function mountAuditNotifications({ api, store, auditRoot, notificationRoot, message }) {
  const controller = createAuditNotificationsController({ api });
  const auditList = auditRoot.querySelector("[data-audit-list]");
  const notificationList = notificationRoot.querySelector("[data-notification-list]");
  const auditFilters = (form) => Object.fromEntries(
    [...new FormData(form)]
      .filter(([, value]) => value)
      .map(([name, value]) => [
        name,
        ["occurred_from", "occurred_to"].includes(name)
          ? new Date(value).toISOString()
          : value,
      ]),
  );

  async function loadAudit() {
    const form = auditRoot.querySelector("form");
    const values = auditFilters(form);
    delete values.reason_code;
    const result = await controller.listAudit(values);
    auditList.textContent = JSON.stringify(result.payload.items, null, 2);
  }

  async function loadNotifications() {
    const state = notificationRoot.querySelector("select").value || undefined;
    const result = await controller.listNotifications(state);
    notificationList.replaceChildren(...result.payload.items.map((row) => {
      const item = document.createElement("article");
      const text = document.createElement("p");
      text.textContent = `${row.title} — ${row.message}`;
      item.append(text);
      if (row.state === "UNREAD") {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = "Segna come letta";
        button.onclick = async () => {
          button.disabled = true;
          try { await controller.markRead(row); await loadNotifications(); }
          catch (error) { message(error.message); button.disabled = false; }
        };
        item.append(button);
      }
      return item;
    }));
  }

  auditRoot.querySelector("form").onsubmit = (event) => {
    event.preventDefault();
    loadAudit().catch((error) => message(error.message));
  };
  auditRoot.querySelector("[data-audit-export]").onclick = () => {
    const form = auditRoot.querySelector("form");
    const values = auditFilters(form);
    const reason = values.reason_code;
    delete values.reason_code;
    if (!reason) { message("Indica un motivo per l'export audit."); return; }
    controller.exportAudit(values, reason).then((data) => {
      auditList.textContent = JSON.stringify(data.manifest, null, 2);
    }).catch((error) => message(error.message));
  };
  notificationRoot.querySelector("[data-notification-reload]").onclick = () => loadNotifications().catch((error) => message(error.message));
  store.subscribe(({ session }) => {
    auditRoot.hidden = !session || !(store.hasCapability("audit.read") || store.hasCapability("audit.read.security"));
    notificationRoot.hidden = !session || !store.hasCapability("notification.read");
    auditRoot.querySelector("[data-audit-export]").hidden = !store.hasCapability("audit.export");
    auditRoot.querySelector("[data-audit-export-reason]").hidden = !store.hasCapability("audit.export");
    auditList.textContent = "";
    notificationList.replaceChildren();
    if (!notificationRoot.hidden) loadNotifications().catch((error) => message(error.message));
  });
  return controller;
}
