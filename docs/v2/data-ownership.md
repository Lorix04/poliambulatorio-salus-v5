# Data ownership e confini di accesso

## Ownership tecnica

| Modulo proprietario | Tabelle/aggregate | Unici writer | Lettori tramite contratto |
|---|---|---|---|
| identity | User, Role, Permission/RolePermission schema, UserRole, Session, Invitation/Reset, AuthThrottle | identity handlers; FASE 2 | authorization principal/capability service FASE 3 |
| organization | Organization, Location, Room, Service, Staff, Practitioner, qualification | organization handlers | scheduling, appointments, clinical |
| patients | Patient master (F4), PatientAccountLink (F8) | patient handlers; link command coordinato con identity | appointments, clinical, privacy policy |
| audit_privacy | AuditEvent foundation write-only F2; query/governance F12; PrivacyNoticeVersion/ConsentRecord F13 | audit append services; privacy services | Identity writers; Patient; Auditor query contract F12 |
| scheduling | availability, closure, block, occupancy | scheduling handlers per owner; solo trigger/funzione DB scrive occupancy, invocato indirettamente dai command owner | availability query |
| appointments | Appointment, AppointmentHistory, IdempotencyRecord | appointment command handlers | clinical, portal/worklists |
| clinical | CareRelationship, Encounter, Participant, dossier | clinical handlers | reports/documents via authorized DTO |
| reports | Report, ReportVersion | report handlers | patient portal, documents |
| documents | Document, DocumentLink | document handlers/storage adapter | authorized streaming service |
| notifications | OutboxEvent, Notification | producer port/worker | inbox query |
| migration | MigrationBatch, LegacyProvenance | controlled offline importer F21 | operations/reconciliation only; nessun grant runtime |

Un modulo non importa repository/ORM di un altro. Le transazioni cross-module invocano application service nello stesso Unit of Work e scambiano ID/DTO minimi. Query reportistiche usano read model espliciti, mai ownership implicita.

## Ownership dell'interessato

Il Patient è soggetto dei propri dati, non proprietario tecnico delle evidenze cliniche. Può esercitare accesso e rettifica secondo policy, ma non sovrascrive report finali, audit o provenance. Rettifiche creano versioni/eventi. Staff e Practitioner non possiedono copie personali dei dati; l'Organization è custode operativo secondo governance approvata.

## Data minimization

Ogni command dichiara i campi necessari. ID pubblici sostituiscono PK nei log/contratti. Search e list proiettano summary; detail clinico richiede azione separata e audit. Notification contiene tipo, resource public ID e testo non clinico. Outbox contiene riferimenti e template data minimizzati. Audit non contiene report/observation body, token, password hash, cookie, document bytes o query libera.

## Export e analytics

Export clinici seguono la stessa autorizzazione del dettaglio e generano audit. Metriche operative sono aggregate e prive di identificatori diretti. Dataset di performance/UAT è sintetico; la copia di produzione in ambienti non-prod è vietata senza procedura approvata e trasformazione verificabile.

## Account separation post-RC1

[ADR-021](adr/ADR-021-single-role-account-contexts.md): UserRole conserva scope/storia;
nessun Person globale o matching account. PatientAccountLink del solo account
PATIENT, mai del User staff per corrispondenza anagrafica. Qualsiasi collisione
User durante Patient redemption nega riuso. Proiezioni UI sono contratti del
modulo owner, minimizzati e autorizzati, non join arbitrari del browser.
