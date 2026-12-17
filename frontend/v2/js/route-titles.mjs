// C04.1 F48: static browser-tab titles per canonical route (route name from router.mjs ROUTES).
// The tab title ends up in the browser history, bookmarks and screen sharing: it never carries a person's name, a
// service, a report type or any other data. The visible h1 and the route announcement are separate (app.mjs).
export const ROUTE_TITLES = Object.freeze({
  "account-security": "Sicurezza account",
  notifications: "Notifiche",
  // Patient
  "patient-home": "Home",
  "patient-book": "Prenota una visita",
  "patient-appointments": "Appuntamenti",
  "patient-appointment": "Dettaglio appuntamento",
  "patient-reports": "Referti",
  "patient-report": "Dettaglio referto",
  "patient-profile": "Profilo",
  "patient-privacy": "Privacy",
  // Reception
  "reception-today": "Agenda di oggi",
  "reception-agenda": "Agenda",
  "reception-patients": "Pazienti",
  "reception-patient-new": "Nuovo paziente",
  "reception-patient-detail": "Scheda paziente",
  "reception-book": "Nuova prenotazione",
  "reception-appointment": "Dettaglio appuntamento",
  "reception-closures": "Visite da chiudere",
  // Doctor
  "doctor-today": "Oggi",
  "doctor-accesses": "Accessi",
  "doctor-patients": "Pazienti assegnati",
  "doctor-encounter": "Visita",
  "doctor-observations": "Parametri e osservazioni",
  "doctor-conditions": "Problemi e allergie",
  "doctor-encounter-report": "Referto della visita",
  "doctor-reports": "Referti",
  "doctor-report": "Dettaglio referto",
  "doctor-report-amend": "Correzione referto",
  // Nurse
  "nurse-today": "Oggi",
  "nurse-accesses": "Accessi",
  "nurse-activities": "Attività",
  "nurse-encounter": "Visita",
  "nurse-observations": "Parametri e osservazioni",
  // Auditor
  "auditor-audit": "Registro audit",
  "auditor-exports": "Esportazioni audit",
  // Health manager
  "manager-overview": "Panoramica",
  "manager-organization": "Organizzazione",
  "manager-locations-rooms": "Sedi e stanze",
  "manager-staff": "Staff",
  "manager-services": "Prestazioni",
  "manager-practitioners": "Professionisti",
  "manager-privacy": "Privacy",
  "manager-care-relationships": "Relazioni assistenziali",
  "manager-availability": "Disponibilità professionisti",
  // Sysadmin
  "administration-overview": "Panoramica",
  "administration-users": "Utenti",
  "administration-user-new": "Nuovo account",
  "administration-user": "Dettaglio account",
  "administration-user-assignment": "Cambia assegnazione",
  "administration-roles": "Ruoli",
  "administration-sessions": "Sessioni per account",
  "administration-security": "Sicurezza",
  "staff-placeholder": "Area del personale",
});

export function routeTitle(route) {
  return (route && ROUTE_TITLES[route.name]) || "Area riservata";
}
