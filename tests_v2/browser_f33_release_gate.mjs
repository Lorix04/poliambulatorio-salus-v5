import {
  alertBox, confirmationDialog, dataTable, h, pageHeader, pagination,
  patientSafetyBanner, statusBadge, summaryList,
} from "../frontend/v2/js/components.mjs";
import { authShell, patientShell, staffShell } from "../frontend/v2/js/shells.mjs";
import { loginPage } from "../frontend/v2/js/auth-pages.mjs";

const roleNames = {
  RECEPTION: "Reception", DOCTOR: "Medico", NURSE: "Infermiere",
  AUDITOR: "Auditor", HEALTH_MANAGER: "Health Manager", SYSADMIN: "System Administrator",
};

const api = {
  listNotifications: async () => ({ payload: { page: 1, page_size: 25, total: 1, items: [{ public_id: "notification-1", title: "Promemoria operativo", state: "UNREAD", version: 1 }], links: { next: null } } }),
  markNotificationRead: async () => undefined,
};
const store = { hasCapability: () => true };
const encounter = {
  patient: { display_name: "Paziente Sintetico", date_of_birth: "1980-01-02" },
  appointment: { service_name: "Visita sintetica", starts_at: "2026-09-19T10:00:00Z" },
  status: "IN_PROGRESS", task_scope: "VITAL_SIGNS",
};

function contentFor(role) {
  const main = h("main", { id: "main-content", className: "page-main", tabindex: "-1" });
  const title = role === "SYSADMIN" ? "Utenti" : role === "AUDITOR" ? "Registro audit" : role === "HEALTH_MANAGER" ? "Organizzazione" : role === "PATIENT" ? "Il tuo spazio Salus" : role === "RECEPTION" ? "Oggi in Reception" : "Attività assegnate";
  main.append(pageHeader(title, "Contenuti sintetici per il gate browser F33."));
  if (["DOCTOR", "NURSE"].includes(role)) main.append(patientSafetyBanner(encounter));
  main.append(
    alertBox(role === "SYSADMIN" ? "Contesto amministrativo separato dai dati clinici." : "Stato operativo verificato.", "success"),
    h("section", { className: "grid grid--2" },
      h("article", { className: "card" }, h("h2", { text: "Riepilogo" }), summaryList([["Ruolo assegnato", roleNames[role] || "Paziente"], ["Stato", statusBadge("ACTIVE")]])),
      h("article", { className: "card" }, h("h2", { text: "Azioni" }), h("form", { className: "stack" }, h("label", { className: "field", for: "search-value" }, "Cerca", h("input", { id: "search-value", name: "q", autocomplete: "off" })), h("button", { className: "button", type: "submit", text: "Applica" }))),
    ),
    h("section", { className: "card stack" }, h("h2", { text: "Elenco" }), dataTable([
      { label: "Voce", key: "name" }, { label: "Stato", render: row => statusBadge(row.status) },
    ], [{ name: "Elemento sintetico", status: "ACTIVE" }]), pagination({ page: 1, hasNext: true, onPrevious: () => {}, onNext: () => {} })),
  );
  return main;
}

function session(role) {
  return {
    principal: { display_name: role === "PATIENT" ? "Laura Rossi" : "Luca Bianchi" },
    active_role: { role_code: role, role_display_name: roleNames[role] || "Paziente" },
    organization: { name: "Centro Salus" }, location: { name: "Sede Centrale" },
  };
}

function mountAuth(context) {
  const path = `/${context}/login`;
  const result = loginPage({ path, identity: { login: async () => ({ active_role: { role_code: "PATIENT" } }) }, navigate: () => {} });
  document.querySelector("#app").replaceChildren(authShell(result.node, result.context));
}

function mountRole(role) {
  const content = contentFor(role);
  const options = { session: session(role), store, api, path: role === "PATIENT" ? "/app/patient/home" : role === "SYSADMIN" ? "/administration/users" : "/app/staff", logout: () => {}, content };
  document.querySelector("#app").replaceChildren(role === "PATIENT" ? patientShell(options) : staffShell(options));
}

export function mountScenario(name) {
  document.querySelector("#overlay-root").replaceChildren();
  if (name.startsWith("auth-")) mountAuth(name.slice(5));
  else mountRole(name);
  return true;
}

export function openConfirmation() {
  const trigger = document.querySelector("button");
  trigger.focus();
  confirmationDialog({ title: "Conferma operazione", message: "Verifica focus e chiusura.", onConfirm: async () => {} });
  return trigger;
}

window.f33 = { mountScenario, openConfirmation };
