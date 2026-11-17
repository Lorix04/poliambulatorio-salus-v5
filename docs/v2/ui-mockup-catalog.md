# Catalogo visuale Salus — F29

> **F32 implementation e self-audit: PASS.** Vedi
> [evidence F32](evidence/f32-clinical-governance-admin.md). Lo stato storico
> RC1 nelle tabelle resta tale; la matrice finale F31/F32 è in fondo.

**CURRENT POST-RC1 DESIGN CONTRACT — DESIGN FROZEN**, 2026-09-17.
Inventario esterno osservato nell'audit read-only: `Salus_UI_Mockups_Complete_Updated.zip`,
`manifest_updated.csv`: **53 CURRENT**, distribuiti 6/12/9/8/1/8/3/4/2.
`manifest.csv` e README con conteggio 38 sono metadata precedenti/stale; non prevalgono.
README_FIRST chiarisce menu corretto e drawer estratto. Nessun file del pacchetto
è incorporato nel repository; nessuna istruzione nel pacchetto amplia lo scope utente.
La cartella `99_Obsolete_Do_Not_Use` è esclusa dall'uso implementativo e dall'ispezione visuale.

## Come leggere la matrice

Ogni riga è un file CURRENT, con nome esatto, route proposta, API esistente,
componenti, stati primari, responsive, stato frontend e note. Le route sono un
contratto di destinazione UI futuro, **non route runtime già esistenti**. Non sono
nuovi endpoint backend. `/{contesto}` significa patient/staff/administration.
Il profilo di ogni area assegna actor/shell; capability sono quelle della legenda
API intersecate con il ruolo, scope e field policy, mai l'unione dei privilegi dei
vari attori. Per Governance l'attore è esplicito nella colonna route.

Stati comuni a tutte le pagine: loading/ready/empty/error/denied/session-expired;
a tutti i form: validation/submitting/success/conflict/error. Gli stati per riga
aggiungono quelli specifici. `EXISTING` significa pagina equivalente completa,
`PARTIAL` flusso/controller presente ma UI incompleta, `MISSING` pagina/overlay
assente, `REPLACE` composizione corrente da sostituire. Nessuna pagina è dichiarata
EXISTING solo perché l'API esiste. GAP/PROJECTION NEEDED non è implementazione.

Responsive: **A** auth una colonna; **S** staff off-canvas/table-card; **P** patient
top navigation semplice; **C** staff clinico con safety context persistente;
**D** admin off-canvas distinto senza navigazione clinica; **H** eredita host,
overlay senza occludere focus/contenuti. Tutti: no overflow documento, touch 44px,
keyboard/reflow. Dettagli in [design system](ui-design-system.md).

## API e capability esistenti RC1

Tutti i path seguenti hanno prefisso `/api/v2`; sono famiglie, non promesse che
ogni DTO contenga tutti i campi visuali. I suffissi elencati dopo una risorsa
si applicano a quella risorsa, non alla radice API; le abbreviazioni non definiscono
route aggiuntive. L'[impact plan](ui-redesign-impact-plan.md)
definisce GAP-01..13 e la fase owner. AUTH login/session cambiano contratto in F30.

| Sigla | API esistenti | Permission/capability e controlli |
|---|---|---|
| AUTH | POST /auth/login, GET /auth/session, POST /auth/logout, /auth/password-recovery, /auth/password-reset, /auth/invitations/activate | credenziali/token, Origin; Session/CSRF per mutation autenticata; contesto single-role futuro |
| CAT | GET /services, /services/{id}, /specialties, /locations, /practitioners, /clinical-codes | catalog.read; catalogo publishable/scoped |
| PAT | GET/POST /patients; GET/PATCH /patients/{id}; POST /patients/{id}/portal-invitations, /portal-link/revoke | patient.read.demographics/create/update/portal.invite; scope Reception |
| OWN | GET/PATCH /patients/me | patient.read.own / patient.update.own; PatientAccountLink ACTIVE |
| BOOK | GET /availability, /availability/first; GET/POST /appointments; GET /appointments/{id}; POST cancel/reschedule/check-in/no-show su appointment | appointment.search/create/manage/check_in secondo azione; ownership/scope, If-Match e idempotency |
| CLIN | GET /encounters, /encounters/{id}, /patients/{id}/dossier; POST start/complete/entered-in-error, observations/allergies/problems/medications su encounter; PATCH /observations/{id} | clinical.dossier.read, encounter.manage, observation.create; relazione, participant/task e stato |
| REP | GET /reports, /reports/{id}; POST /encounters/{id}/reports; PATCH /reports/{id}/draft; POST finalize/amendments/entered-in-error; POST /documents, GET /documents/{id}/content | report.read/manage, document.read/upload; own/relazione/task, versioni e body allowlist |
| NOTE | GET /notifications; POST /notifications/{id}/read | notification.read, own-only, If-Match |
| AUD | GET /audit-events; POST /audit-exports | audit.read / audit.export; metadata, JSON max1000; SYSADMIN solo audit.read.security senza export |
| ORG | GET /organizations, /locations, /rooms, /staff, /services, /specialties, /practitioners; POST /admin/organizations, /locations, /rooms, /staff, /services, /specialties, /practitioners, /practitioner-roles, /credentials, /practitioner-services; lifecycle canonico | organization.read/manage, catalog.read/manage, staff.read/manage secondo route; nessun nuovo grant SYSADMIN |
| PRIV | GET /privacy/notices/current; POST /privacy/notices, /privacy/notices/{id}/publish; GET /patients/me/consents, /patients/me/access-log | privacy.notice.manage per HM; privacy.read.own per Patient; own log minimizzato |
| CARE | POST /care-relationships/longitudinal, /care-relationships/{id}/revoke | care_relationship.manage; Health Manager scoped, nessun dossier |
| ADMIN | GET /admin/users, /admin/users/{id}, /admin/roles; PATCH /admin/users/{id}/status; POST /admin/users/{id}/roles, /sessions/revoke; POST /admin/staff-accounts | identity.user.read/manage, identity.role.read, identity.user_role.manage, identity.session.manage; staff-accounts ammette identity.user.manage o staff.manage |

`/admin/users/{id}/roles` è assegnazione additiva HISTORICAL RC1, da sostituire
semanticamente col command amministrativo single-role in F30; il path finale è
parte del contratto runtime F30. Non esiste qui una API inventata per le proiezioni.

## Authentication

Profilo: **AUTH / anonimo; contesto Patient, Staff o Administration secondo pagina**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `01_Authentication/01_Patient_Portal_Login.png` | `/patient/login` | AUTH | AuthForm | credenziali/deny/429 | A | IMPLEMENTED F37 | Accesso Patient distinto; nessun role control. |
| `01_Authentication/02_Staff_Workspace_Login.png` | `/staff/login` | AUTH | AuthForm | credenziali/deny/429 | A | IMPLEMENTED F37 | Workspace Staff distinto; nessuna selezione ruolo. |
| `01_Authentication/03_Administration_Login.png` | `/administration/login` | AUTH | AuthForm | credenziali/deny/429 | A | IMPLEMENTED F37 | SYSADMIN dedicato e segregato dai contenuti clinici. |
| `01_Authentication/04_Account_Activation.png` | `/{contesto}/activate` | AUTH | AuthForm, Alert | token valido/scaduto/usato | A | IMPLEMENTED F37 | Token esplicito preservato; niente auto-login/e-mail invitata inventata. |
| `01_Authentication/05_Password_Recovery.png` | `/{contesto}/recovery` | AUTH | AuthForm, ConfirmationPanel | submit/202 generico | A | IMPLEMENTED F37 | Stato success mostrato solo dopo risposta generica. |
| `01_Authentication/06_Password_Reset.png` | `/{contesto}/reset` | AUTH | AuthForm, ConfirmationPanel | token/validazione/successo | A | IMPLEMENTED F37 | Token + 15–128 preservati; success solo dopo commit. |

## Reception

Profilo: **RECEPTION / StaffShell**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `02_Reception/01_Dashboard_Agenda_Oggi_Variant_A.png` | `/app/reception/today` | BOOK, PAT | Worklist, DataTable, Card | giorno/empty | S | PARTIAL | Variante A stessa pagina di B; GAP-08; waitlist esclusa. |
| `02_Reception/02_Dashboard_Agenda_Oggi_Variant_B.png` | `/app/reception/today` | BOOK, PAT | Worklist, DataTable, Card | giorno/empty | S | PARTIAL | Variante B stessa pagina di A; GAP-08. |
| `02_Reception/03_Agenda_Completa.png` | `/app/reception/agenda` | BOOK, CAT | Filters, DataTable | giorno/filtri | S | PARTIAL | GAP-08: filtri/contatori solo contrattuali. |
| `02_Reception/04_Ricerca_Lista_Pazienti.png` | `/app/reception/patients` | PAT | Search, DataTable, Pagination | query/empty | S | PARTIAL | GAP-09: stato portale non nel DTO lista. |
| `02_Reception/05_Dettaglio_Paziente.png` | `/app/reception/patients/:id` | PAT, BOOK | SummaryList, Card | detail/edit/invite | S | PARTIAL | GAP-09: storico consensi Reception non disponibile come nel visual. |
| `02_Reception/06_Nuovo_Paziente_Form.png` | `/app/reception/patients/new` | PAT | FormControls, ErrorSummary | invalid/submitting/created | S | PARTIAL | Creazione e invito distinti, nessun autosubmit invito. |
| `02_Reception/07_Prenotazione_Step_1_2.png` | `/app/reception/book` | PAT, CAT | BookingWizard, Search | patient/service | S | PARTIAL | Selezioni autorizzate; no UUID da digitare normalmente. |
| `02_Reception/08_Prenotazione_Disponibilita.png` | `/app/reception/book (step availability)` | BOOK, CAT | BookingWizard, SlotList | slots/empty/conflict | S | PARTIAL | Disponibilità non è prenotazione; prezzo/room solo da DTO. |
| `02_Reception/09_Dettaglio_Appuntamento.png` | `/app/reception/appointments/:id` | BOOK, PAT, CAT | SummaryList, Modal | BOOKED/CHECKED_IN/CANCELLED/NO_SHOW/FULFILLED | S | PARTIAL | GAP-08: timeline non esposta; late derivato. |
| `02_Reception/10_Conferma_Prenotazione.png` | `/app/reception/book/review` | BOOK | ConfirmationPanel | review/submitting/confirmed | S | PARTIAL | GAP-08: nota visuale non è nuovo campo API; successo solo post-commit. |
| `02_Reception/11_Notifiche_Completa.png` | `/app/reception/notifications` | NOTE | NotificationList, Filters | UNREAD/READ/empty | S | PARTIAL | GAP-11: niente bulk-read o eventi extra impliciti. |
| `02_Reception/12_Checkin_Registrato.png` | `/app/reception/appointments/:id (check-in success)` | BOOK | Alert, SummaryList | CHECKED_IN | S | PARTIAL | Stato della pagina, non nuovo workflow; niente accesso dossier. |

## Patient Portal

Profilo: **PATIENT / PatientShell**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `03_Patient_Portal/01_Home.png` | `/app/patient/home` | OWN, BOOK, REP, NOTE | Card, SummaryList | own ready/empty | P | MISSING | Composizione nuova; controller esistenti. Nessuna dashboard API inventata. |
| `03_Patient_Portal/02_I_Miei_Appuntamenti.png` | `/app/patient/appointments` | BOOK | CardList, Pagination | upcoming/past/empty | P | PARTIAL | Ownership backend; policy 24h per azioni. |
| `03_Patient_Portal/03_Prenota_Visita.png` | `/app/patient/book` | CAT, BOOK | BookingWizard, SlotList | service/slots/conflict | P | PARTIAL | Patient dal binding, nessun selettore Patient. |
| `03_Patient_Portal/04_Referti.png` | `/app/patient/reports` | REP | CardList, Filters | available/empty | P | PARTIAL | GAP-08: anno/tipo solo se supportati; no draft. |
| `03_Patient_Portal/05_Dettaglio_Referto.png` | `/app/patient/reports/:id` | REP | SummaryList, VersionList, DocumentList | FINAL/AMENDED/unavailable | P | PARTIAL | Versioni/documenti secondo field policy, nessun PDF generato implicito. |
| `03_Patient_Portal/06_Privacy.png` | `/app/patient/privacy` | PRIV | SummaryList, DataTable | notice/consents/access-log/empty | P | PARTIAL | Sola storia propria; nessuna modifica consensi implicita, access-log minimizzato. |
| `03_Patient_Portal/07_Conferma_Prenotazione.png` | `/app/patient/book/review` | BOOK | ConfirmationPanel | review/submitting/confirmed | P | PARTIAL | Stessa famiglia Reception, idempotency stabile. |
| `03_Patient_Portal/08_Profilo.png` | `/app/patient/profile` | OWN | SummaryList, FormControls, ErrorSummary | edit/invalid/saved/412 | P | PARTIAL | Solo contatti; GAP-12 per cambia password. |
| `03_Patient_Portal/09_Dettaglio_Appuntamento.png` | `/app/patient/appointments/:id` | BOOK, CAT | SummaryList, Modal | BOOKED/CANCELLED/NO_SHOW/CHECKED_IN/FULFILLED | P | PARTIAL | GAP-13: room non esposta al Patient; azioni backend-authorized. |

## Doctor

Profilo: **DOCTOR / StaffShell clinica**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `04_Doctor/01_Oggi_Variant_A.png` | `/app/doctor/today` | CLIN, REP | Worklist, DataTable, Card | assigned/draft/empty | C | PARTIAL | Variante A; GAP-01, niente query Appointment bypass. |
| `04_Doctor/02_Oggi_Variant_B.png` | `/app/doctor/today` | CLIN, REP | Worklist, DataTable, Card | assigned/draft/empty | C | PARTIAL | Variante B stessa pagina; GAP-01. |
| `04_Doctor/03_Encounter_Workspace.png` | `/app/doctor/encounters/:id` | CLIN | PatientSafetyBanner, Tabs, SummaryList | PLANNED/IN_PROGRESS/COMPLETED/ENTERED_IN_ERROR | C | PARTIAL | GAP-01: binding backend necessario prima delle mutation. |
| `04_Doctor/04_Parametri_Osservazioni.png` | `/app/doctor/encounters/:id/observations` | CLIN, CAT | PatientSafetyBanner, DataTable, FormControls | typed/FINAL/correction | C | PARTIAL | GAP-01; unità/codici autorevoli, niente valori inventati. |
| `04_Doctor/05_Problemi_Allergie.png` | `/app/doctor/encounters/:id/conditions` | CLIN, CAT | PatientSafetyBanner, AssertionForm | UNKNOWN/KNOWN_ABSENT/present | C | PARTIAL | GAP-01; farmaci dichiarati, non nuove prescrizioni. |
| `04_Doctor/06_Editor_Referto.png` | `/app/doctor/encounters/:id/report` | REP, CLIN | PatientSafetyBanner, ReportEditor, Modal | DRAFT/saving/412/finalizing | C | PARTIAL | GAP-01; no autosave/rich text presunto. |
| `04_Doctor/07_Referto_Finalizzato_Versioni.png` | `/app/doctor/reports/:id` | REP, CLIN | PatientSafetyBanner, VersionList, DocumentList | FINAL/AMENDED/ENTERED_IN_ERROR | C | PARTIAL | GAP-01; versioni immutabili, download gated. |
| `04_Doctor/08_Correzione_Referto.png` | `/app/doctor/reports/:id/amend` | REP, CLIN | PatientSafetyBanner, ReportEditor, ConfirmationPanel | base/reason/submit/conflict | C | PARTIAL | GAP-01; niente messaggistica; correzione crea versione. |

## Nurse

Profilo: **NURSE / StaffShell clinica**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `05_Nurse/01_Attivita_Oggi.png` | `/app/nurse/today; /app/nurse/encounters/:id` | CLIN, CAT | Worklist, PatientSafetyBanner, FormControls | assigned/in-progress/revoked/empty | C | PARTIAL | GAP-01; task scope Participant, nessuna nuova entità Task; no report write. |

## Governance & Audit

Profilo: **AUDITOR o HEALTH_MANAGER / StaffShell; attore per riga**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `06_Governance_Audit/01_Registro_Audit_Variant_A.png` | `AUDITOR: /app/auditor/audit` | AUD | Filters, DataTable, Pagination | results/empty/denied | S | PARTIAL | Variante A; Cambio ruolo è solo eventuale storico RC1. |
| `06_Governance_Audit/02_Registro_Audit_Variant_B.png` | `AUDITOR: /app/auditor/audit` | AUD | Filters, DataTable, Pagination | results/empty/denied | S | PARTIAL | Variante B stessa pagina; nessun clinical body. |
| `06_Governance_Audit/03_Health_Manager_Organizzazione.png` | `HEALTH_MANAGER: /app/manager/organization` | ORG | DataTable, SummaryList, FormControls | master/empty/lifecycle | S | MISSING | GAP-13: attributi non disponibili; governance non Administration. |
| `06_Governance_Audit/04_Audit_Export.png` | `AUDITOR: /app/auditor/audit (export overlay)` | AUD | Modal, ConfirmationPanel | reason/exporting/success/limit | S | PARTIAL | GAP-10: JSON canonico, CSV visuale non approvato. |
| `06_Governance_Audit/05_Health_Manager_Prestazioni.png` | `HEALTH_MANAGER: /app/manager/services` | CAT, ORG | DataTable, SummaryList, Pagination | catalog/active/inactive | S | MISSING | GAP-08/13: catalogo operativo non inventario lifecycle completo. |
| `06_Governance_Audit/06_Health_Manager_Professionisti.png` | `HEALTH_MANAGER: /app/manager/practitioners` | ORG, CAT | DataTable, SummaryList | qualified/expired/revoked | S | MISSING | GAP-05: projection governance credenziali. |
| `06_Governance_Audit/07_Health_Manager_Privacy.png` | `HEALTH_MANAGER: /app/manager/privacy` | PRIV | VersionList, FormControls, ConfirmationPanel | DRAFT/PUBLISHED/RETIRED | S | MISSING | GAP-06: lista storica mancante; current/create/publish esistono. |
| `06_Governance_Audit/08_Health_Manager_Relazioni_Assistenziali.png` | `HEALTH_MANAGER: /app/manager/care-relationships` | CARE | DataTable, SummaryList, Modal | active/expired/revoked | S | MISSING | GAP-07: lista mancante; no clinical body o estensione accesso personale. |

## Administration

Profilo: **SYSADMIN / AdministrationShell**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `07_Administration/01_Utenti.png` | `/administration/users` | ADMIN | DataTable, Filters, Pagination | list/empty/denied | D | MISSING | GAP-03: campi/filtri non disponibili. |
| `07_Administration/02_Dettaglio_Account.png` | `/administration/users/:id` | ADMIN | SummaryList, ConfirmationPanel, Modal | INVITED/ACTIVE/LOCKED/SUSPENDED/DISABLED | D | MISSING | GAP-03: Aggiungi ruolo obsoleto; riassegnazione, no device/session list inventata. |
| `07_Administration/03_Nuovo_Account.png` | `/administration/users/new` | ADMIN | FormControls, ErrorSummary, ConfirmationPanel | invalid/invited/delivery-failed | D | MISSING | GAP-04: lookup scope minimo; provisioning staff già esiste, SYSADMIN escluso dal normale staff. |

## Global components

Profilo: **Attore/shell della pagina host; capability e scope host**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `08_Global_Components/01_Notification_Drawer.png` | `overlay / notifiche della shell host` | NOTE | Drawer, NotificationList | loading/UNREAD/READ/empty | H | MISSING | Estratto corrente valido; GAP-11 per bulk-read. |
| `08_Global_Components/02_Stati_Critici_Modali.png` | `overlay/stato della route host` | AUTH + API host | Modal, Alert, ServiceError | expiry/unsaved/confirm/conflict/denied/unavailable | H | PARTIAL | Nessun nuovo endpoint keepalive; conferme non sovrascrivono policy. |
| `08_Global_Components/03_Staff_Account_Menu_Corretto.png` | `account overlay StaffShell` | AUTH | Header, AccountMenu | closed/open/logout | H | REPLACE | Menu corretto canonico; label ruolo passiva; GAP-02/12. |
| `08_Global_Components/04_Application_States.png` | `stato della route host` | API host | Skeleton, EmptyState, ErrorSummary, ServiceError | loading/empty/validation/error | H | PARTIAL | Non rende editabili dati readonly; chevron/ruoli accidentali non normativi. |

## Responsive

Profilo: **PATIENT, RECEPTION, DOCTOR / rispettive shell**.

| Mockup ID/nome esatto | Route proposta / pagina o overlay | API | Componenti | Stati specifici | Responsive | Stato frontend RC1 | Note/discrepanze |
|---|---|---|---|---|---|---|---|
| `09_Responsive/01_Mobile_Validation_Variant_A.png` | `/app/patient/home; /app/reception/agenda; /app/doctor/encounters/:id` | OWN, BOOK, CLIN, REP | Shell, CardList, PatientSafetyBanner | mobile ready/alert | P/S/C | REPLACE | Variante A; GAP-01; board di verifica, non tre nuove pagine. |
| `09_Responsive/02_Mobile_Validation_Variant_B.png` | `stesse route del board A` | OWN, BOOK, CLIN, REP | Shell, CardList, PatientSafetyBanner | mobile ready/alert | P/S/C | REPLACE | Variante B; eventuali chevron ruolo non sono controlli di selezione. |

## Stato implementativo F31/F32

| Area CURRENT | Stato corrente | Copertura e limite |
|---|---|---|
| `01_Authentication/*` | IMPLEMENTED | tre login, activation, recovery e reset contestuali; nessun role control |
| `02_Reception/*` | IMPLEMENTED / PARTIAL BY CONTRACT | agenda, pazienti, booking, dettaglio/check-in e notifiche; timeline/contatori/campi GAP-08/09 omessi; new Patient disabilitato senza scope GAP-02 |
| `03_Patient_Portal/*` | IMPLEMENTED | home own, booking, appuntamenti, referti finali, profilo contatti e privacy own |
| `08_Global_Components/*` | IMPLEMENTED FOR F31 | drawer, dialog, account menu corretto e stati; settings/password-change non inventati |
| `04_Doctor/*` | IMPLEMENTED F41 | Doctor-specific worklist, safety context, dossier tabs, osservazioni, problemi/allergie, report draft/final/amend, versioni/documenti; Variant A canonica |
| `05_Nurse/*` | IMPLEMENTED F32 | worklist/task scope, safety context e osservazioni; nessun referto |
| `06_Governance_Audit/*` | IMPLEMENTED F32 | audit/export JSON e proiezioni Health Manager minimizzate |
| `07_Administration/*` | IMPLEMENTED F32 | account, stato, riassegnazione single-role, sessioni e provisioning |
| `09_Responsive/*` | IMPLEMENTED F31/F32; FINAL GATE F33 | off-canvas, reflow e safety banner; verifica completa resta F33 |

Lo stato storico nelle tabelle sopra resta etichettato `Stato frontend RC1` e non
viene riscritto retroattivamente. Questa sezione registra il delta runtime delle
fasi successive, incluso F41 per Doctor.

## Concetti obsoleti e limitazioni visuali

- Vecchia «Selezione ruolo»: DELETED / NON NORMATIVE, nessuna route futura.
- Vecchio Staff Account Menu con role switching: OBSOLETE; non usare il board in 99.
- `08_Global_Components/03_Staff_Account_Menu_Corretto.png`: menu canonico;
  ruolo passivo. `01_Notification_Drawer.png`: estratto CURRENT separato valido.
- Anche CURRENT può contenere dettagli incompatibili: «Aggiungi ruolo» nel dettaglio
  account non autorizza ruoli simultanei; i chevron accanto al ruolo non sono switcher.
- Audit «Cambio ruolo» può rappresentare soltanto eventi storici RC1 o un cambio
  amministrativo correttamente distinto, non un'azione dell'utente.
- CSV audit, waitlist, messaggistica, reminder, nuovo Task engine, nuovi stati
  persistiti e nuovi consensi/profilo editabile non sono dedotti dalle immagini.
- «In attesa», «confermato» e altre etichette non creano enum nuovi; mappare ai soli
  stati canonici e distinguere stato Appointment, Encounter e Report.
- Varianti A/B sono composizioni equivalenti: una sola pagina per workflow,
  componenti condivisi. Responsive board verifica pagine già censite.
- La palette e il contratto [UI](ui-design-system.md) prevalgono su gradienti,
  dettagli generati, copy, dati identificativi ed elementi decorativi accidentali.

## Stato post-RC2 — F39 Patient Portal

I nove mockup CURRENT `03_Patient_Portal/*` sono ora il reference visuale
implementato per il contenuto Patient: Home, lista Appuntamenti, Prenota visita,
Referti, Dettaglio referto, Privacy, Conferma prenotazione, Profilo e Dettaglio
appuntamento. Le discrepanze di contratto restano risolte a favore del runtime
canonico: nessun campo/ruolo/stato/contatto viene inventato quando non esiste nel
DTO o nell'API. La shell/header/navigation/footer resta di proprietà F38.
