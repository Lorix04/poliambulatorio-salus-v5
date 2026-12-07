# Domain model V2

Delta V5 autorizzato: [ADR-036](adr/ADR-036-care-relationship-site-snapshot.md)
aggiunge a CareRelationship `scope_level` (LOCATION/ORGANIZATION/UNRESOLVED) e
`location_id` con FK composita nell'organizzazione. Le nuove grant automatiche
e manuali sono LOCATION; le manuali storiche senza provenienza non autorizzano
letture cliniche. Migration `20261029_0016`, solo ambienti test autorizzati.

**CURRENT POST-RC1 IMPLEMENTATION:** [ADR-021](adr/ADR-021-single-role-account-contexts.md), F30.
User→UserRole nel diagramma rappresenta storia, non ruoli simultanei. Account/e-mail
distinti per contesto, normalized_email globalmente UNIQUE; corrente unico, una
assegnazione utilizzabile per account utilizzabile. Scope sull'assegnazione.
PractitionerRole e EncounterParticipant.role_code restano concetti clinici.
Le tabelle F2 con constraint originari sono **HISTORICAL RC1**; la revision F30
applica lo schema concreto corrente.

## Diagramma ER

```mermaid
erDiagram
  USER ||--o{ USER_ROLE : has
  ROLE ||--o{ USER_ROLE : assigns
  ROLE ||--o{ ROLE_PERMISSION : grants
  PERMISSION ||--o{ ROLE_PERMISSION : contains
  USER ||--o{ SESSION : opens
  USER o|--o{ INVITATION : issues_when_authenticated
  USER o|--o{ INVITATION : receives_when_known
  USER ||--o{ PASSWORD_RESET_TOKEN : receives
  USER o|--o{ AUTH_THROTTLE : may_match_after_auth
  USER o|--o{ PATIENT_ACCOUNT_LINK : historical_binding
  PATIENT ||--o{ PATIENT_ACCOUNT_LINK : portal_history
  PATIENT_ACCOUNT_LINK o|--o{ INVITATION : portal_invites
  USER o|--o| STAFF_MEMBER : authenticates
  STAFF_MEMBER ||--o| PRACTITIONER : clinical_identity

  ORGANIZATION ||--o{ LOCATION : owns
  LOCATION ||--o{ ROOM : contains
  ORGANIZATION ||--o{ STAFF_MEMBER : employs
  SPECIALTY ||--o{ HEALTHCARE_SERVICE : classifies
  CLINICAL_CODE ||--o{ OBSERVATION : codes
  CLINICAL_CODE o|--o{ ALLERGY : codes
  CLINICAL_CODE o|--o{ MEDICATION_STATEMENT : codes
  CLINICAL_CODE o|--o{ PROBLEM : codes
  PRACTITIONER ||--o{ PRACTITIONER_ROLE : holds
  PRACTITIONER ||--o{ PROFESSIONAL_CREDENTIAL : proves
  PRACTITIONER ||--o{ PRACTITIONER_SERVICE : offers
  HEALTHCARE_SERVICE ||--o{ PRACTITIONER_SERVICE : qualifies

  PATIENT ||--o{ CONSENT_RECORD : grants
  PRIVACY_NOTICE_VERSION ||--o{ CONSENT_RECORD : governs
  PRACTITIONER ||--o{ AVAILABILITY_TEMPLATE : schedules
  PRACTITIONER ||--o{ AVAILABILITY_EXCEPTION : adjusts
  LOCATION ||--o{ CLOSURE_DAY : closes
  PRACTITIONER o|--o{ SCHEDULE_BLOCK : blocks
  ROOM o|--o{ SCHEDULE_BLOCK : blocks

  PATIENT ||--o{ APPOINTMENT : books
  PRACTITIONER ||--o{ APPOINTMENT : provides
  ROOM ||--o{ APPOINTMENT : hosts
  HEALTHCARE_SERVICE ||--o{ APPOINTMENT : snapshots
  APPOINTMENT ||--o{ APPOINTMENT_HISTORY : records
  APPOINTMENT ||--o| RESOURCE_OCCUPANCY : reserves
  SCHEDULE_BLOCK ||--o| RESOURCE_OCCUPANCY : reserves
  USER ||--o{ IDEMPOTENCY_RECORD : scopes

  PATIENT ||--o{ CARE_RELATIONSHIP : subject
  PRACTITIONER ||--o{ CARE_RELATIONSHIP : caregiver
  APPOINTMENT o|--o{ CARE_RELATIONSHIP : sources
  APPOINTMENT ||--o| ENCOUNTER : creates
  PATIENT ||--o{ ENCOUNTER : receives
  ENCOUNTER ||--o{ ENCOUNTER_PARTICIPANT : assigns
  STAFF_MEMBER ||--o{ ENCOUNTER_PARTICIPANT : participates
  ENCOUNTER ||--o{ OBSERVATION : contains
  PATIENT ||--o{ ALLERGY : has
  PATIENT ||--o{ MEDICATION_STATEMENT : has
  PATIENT ||--o{ PROBLEM : has

  ENCOUNTER ||--o{ REPORT : produces
  REPORT ||--o{ REPORT_VERSION : versions
  DOCUMENT ||--o{ DOCUMENT_LINK : attaches
  PATIENT o|--o{ DOCUMENT_LINK : owns
  ENCOUNTER o|--o{ DOCUMENT_LINK : contextualizes
  REPORT_VERSION o|--o{ DOCUMENT_LINK : supports

  USER o|--o{ AUDIT_EVENT : acts_when_identified
  USER ||--o{ NOTIFICATION : receives
  OUTBOX_EVENT ||--o{ NOTIFICATION : materializes
```

## Convenzioni

PK interne sono `bigint` identity. Ogni aggregate/API resource ha `public_id UUID v4 NOT NULL UNIQUE`, mai riutilizzato. Pure associazioni possono non avere public ID e sono indirizzate dalla chiave composta indicata. FK storiche usano `RESTRICT`; archive/disability sostituisce il delete. `created_at`/`updated_at` sono `timestamptz`; `version bigint` parte da 1 per aggregate ottimistici.

## Identity e access control

Il diagramma rappresenta il modello Core finale, non una singola migration. La FASE 2 crea esclusivamente le righe marcate F2 nella tabella seguente; `PatientAccountLink` è F8, mentre Patient master, `StaffMember`, `Practitioner`, `Organization` e scope organizzativi sono F4. Non esistono FK placeholder verso entità di fasi future.

| Fase | Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|---|
| F2 | User | identità autenticabile | id / UUID | — | `normalized_email UNIQUE`; CHECK password/status | INVITED/ACTIVE/LOCKED/SUSPENDED/DISABLED; version + credential_version | normalized_email, status |
| F2 | Role | ruolo assegnabile | id / UUID | — | code unique; sette Role Core deterministici | active/archive; config version | code |
| F2 | Permission | schema capacità atomica; catalogo F3 | id / UUID | — | code unique | append/config archive | code |
| F2 HISTORICAL RC1 | UserRole | assegnazione User↔Role, senza scope org/location | id / UUID | N:1 User, N:1 Role | `UNIQUE(user_id, role_id)`; `UNIQUE(user_id,id)` target Session | active, valid_from/to | user+active, role |
| F30 CURRENT | UserRole | assegnazione storica scoped con una sola designazione corrente | id / UUID | N:1 User, N:1 Role, Organization/Location secondo contesto | `UNIQUE(user_id) WHERE is_current`; `UNIQUE(user_id,id)` target Session; intervallo valido | is_current distinto da active e valid_from/to | user+current, role, scope |
| F2 | RolePermission | schema mapping; reference data F3 | (role_id, permission_id) / — | N:1 Role, N:1 Permission | PK composta | config lifecycle | permission_id |
| F2 HISTORICAL RC1 | Session | token opaco, CSRF e active role | id / UUID tecnico non esposto | N:1 User; composite FK `(user_id,active_user_role_id)` a UserRole dello stesso User | `token_hash BYTEA UNIQUE NOT NULL`; active_user_role_id NOT NULL | active/revoked/expired; no optimistic | hash, user active, idle/absolute expiry |
| F2 | Invitation | attivazione account | id / UUID | issuer User nullable per bootstrap operator-only; recipient User INVITED | `token_hash BYTEA UNIQUE NOT NULL`; one usable per purpose/subject; source/reason obbligatori se issuer null | ISSUED/USED/EXPIRED/REVOKED | hash, expires, subject |
| F2 | PasswordResetToken | reset monouso | id / UUID | N:1 User | `token_hash BYTEA UNIQUE NOT NULL` | ISSUED/USED/EXPIRED/REVOKED | hash, expires |
| F2 | AuthThrottle | bucket tecnico login senza identifier raw | id / UUID tecnico | nessuna FK necessaria | bucket_hash unique; attempt/window valid | active/cleared/expired opportunistico | bucket_hash, window_end |
| F8 | PatientAccountLink | binding portale con record storici multipli | id / UUID | N:1 Patient obbligatorio; 0..1 User; created/revoked actor | partial unique live/active; CHECK ACTIVE richiede User | PENDING/ACTIVE/REVOKED; REVOKED immutabile | patient+status, user+status, created_at |
| F4 | StaffMember | persona organizzativa | id / UUID | N:1 Organization; 0..1 User | user_id nullable unique; employee code/org | active/inactive/archived; version | org+status, user |

### PatientAccountLink storico

Questa struttura è normativa per la FASE 8 e non compare nella migration Identity FASE 2.

Campi concettuali Core: `id`, `public_id`, `patient_id`, `user_id` nullable, `status`, `created_at`, `created_by`, `activated_at` nullable, `revoked_at` nullable e `revoked_by` nullable. Il database applica semanticamente:

```sql
UNIQUE (patient_id) WHERE status IN ('PENDING', 'ACTIVE')
UNIQUE (user_id) WHERE status = 'ACTIVE' AND user_id IS NOT NULL
CHECK (status <> 'ACTIVE' OR user_id IS NOT NULL)
```

Non esiste `UNIQUE(patient_id)` globale. I record `REVOKED` restano storici e immutabili; i predicate di authorization considerano esclusivamente `ACTIVE`.

### Vincoli User e token FASE 2

`INVITED` richiede password hash null; `ACTIVE`, `LOCKED` e `SUSPENDED` lo richiedono non-null; `DISABLED` ammette entrambi per distinguere account mai attivato da account disabilitato dopo attivazione. La transizione di activation cambia stato e hash nello stesso command. I raw token Session/Invitation/Reset sono 32 byte CSPRNG URL-safe e soltanto il digest SHA-256 è persistito. Il CSRF synchronizer, distinto e non bearer, può essere memorizzato nella Session ed è escluso dalla regola hash-only.

Schema `User` FASE 2 definitivo:

| Campo | Tipo e vincolo |
|---|---|
| `id` | `BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` |
| `public_id` | `UUID NOT NULL UNIQUE`, UUID v4 applicativo |
| `email` | `VARCHAR(320) NOT NULL`, forma canonica display/delivery |
| `normalized_email` | `VARCHAR(320) NOT NULL UNIQUE`, chiave login/lookup |
| `password_hash` | `TEXT NULL` |
| `status` | `VARCHAR(32) NOT NULL CHECK (status IN ('INVITED','ACTIVE','LOCKED','SUSPENDED','DISABLED'))` |
| `credential_version` | `BIGINT NOT NULL DEFAULT 1` |
| `version` | `BIGINT NOT NULL DEFAULT 1` |
| `created_at` | `TIMESTAMPTZ NOT NULL` |
| `updated_at` | `TIMESTAMPTZ NOT NULL` |

Il CHECK password/stato impone `password_hash IS NULL` per `INVITED` e non-null per `ACTIVE`, `LOCKED`, `SUSPENDED`; `DISABLED` ammette entrambi. `version` è la versione ottimistica dell'aggregate e viene incrementata da ogni mutation User applicabile; `credential_version` è distinta e cambia quando la credenziale password cambia o viene materialmente revocata. I timestamp sono aware e derivano da `Clock`. Gli indici sono soltanto `UNIQUE(public_id)`, `UNIQUE(normalized_email)` e `INDEX(status)`; non si aggiungono unique/index case-insensitive su `email` né `citext`.

Le FK interne `UserRole.user_id`, `Session.user_id`, il riferimento User di `Invitation` quando previsto, `PasswordResetToken.user_id` e `AuditEvent.actor_user_id` puntano a `User.id`. Le API espongono soltanto `public_id`, mai la PK interna.

Schema `AuditEvent` FASE 2 definitivo:

| Campo | Tipo e vincolo |
|---|---|
| `id` | `BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` |
| `public_id` | `UUID NOT NULL UNIQUE`, UUID v4 applicativo |
| `occurred_at` | `TIMESTAMPTZ NOT NULL` |
| `event_code` | `VARCHAR(64) NOT NULL`, catalogo applicativo versionato |
| `outcome` | `VARCHAR(16) NOT NULL CHECK (outcome IN ('SUCCESS','FAILURE','DENIED'))` |
| `actor_user_id` | `BIGINT NULL REFERENCES User(id) ON DELETE RESTRICT` |
| `actor_session_id` | `BIGINT NULL REFERENCES Session(id) ON DELETE RESTRICT` |
| `active_role_code` | `VARCHAR(64) NULL`, snapshot |
| `target_type` | `VARCHAR(64) NULL`, snapshot |
| `target_public_id` | `UUID NULL`, snapshot senza FK polimorfica |
| `request_id` | `VARCHAR(128) NULL` |
| `source_ip_hash` | `BYTEA NULL`, mai IP raw |
| `metadata_json` | `JSONB NOT NULL DEFAULT '{}'::jsonb`, allowlist minimizzata |
| `schema_version` | `SMALLINT NOT NULL DEFAULT 1` |

Gli indici minimi sono `UNIQUE(public_id)`, `INDEX(occurred_at)`, `INDEX(event_code, occurred_at)`, `INDEX(actor_user_id, occurred_at)` e `INDEX(actor_session_id)`. Non sono previsti indici JSONB/GiN in FASE 2. Nullability per codice, metadata permessi e grant append-only sono normativi in [audit-policy.md](audit-policy.md).

## Organizzazione e catalogo

| Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|
| Organization | tenant organizzativo Core singolo | id / UUID | — | code | active/archive; version | code |
| Location | sede fisica | id / UUID | N:1 Organization | org+code | active/archive; version | org+active |
| Room | stanza/risorsa | id / UUID | N:1 Location | location+code; capacity>0 | active/archive; version | location+type+active |
| Specialty | classificazione clinica | id / UUID | — | normalized_name | active/archive; version | name, active |
| HealthcareService | servizio prenotabile e tariffa corrente | id / UUID | N:1 Specialty, Organization | org+code; durata>0; buffer≥0; price_amount NUMERIC(10,2) nullable CHECK≥0; price_currency `NOT NULL CHECK='EUR'` | draft/active/inactive/archived; version | specialty+active, room_type |
| ClinicalCode | catalogo controllato per observation/problem/allergy/medication | id / UUID | Organization opz. per codici locali | system+code+version | active/retired; published rows immutable | category+active, system+code |
| Practitioner | identità clinica staff | id / UUID | 1:1 StaffMember | staff_member_id; registration no/scheme | active/inactive/archived; version | active, registration |
| PractitionerRole | funzione clinico-organizzativa, non RBAC | id / UUID | N:1 Practitioner; Specialty/Location opz. | practitioner+code+scope+dates | active/expired/revoked | practitioner+dates |
| ProfessionalCredential | abilitazione verificata | id / UUID | N:1 Practitioner | issuer+credential_no; valid range | pending/valid/expired/revoked | practitioner+valid_until |
| PractitionerService | qualifica per servizio | id / UUID | N:1 Practitioner; N:1 Service | practitioner+service+location+dates | active/expired/revoked | service+active, practitioner |

## Patient, privacy e scheduling

| Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|
| Patient (F4 foundation) | anagrafica sanitaria; account link soltanto F8 | id / UUID | Organization | org+normalized fiscal code quando presente | active/archived/deceased; version | fiscal code, name/dob, status |
| PrivacyNoticeVersion | testo/versione informativa | id / UUID | Organization | org+version_code; una PUBLISHED per org | DRAFT/PUBLISHED/RETIRED; contenuto immutable dopo publish | published_at |
| ConsentRecord | prova append-only di grant/withdraw/correction per purpose | id / UUID | Patient, PrivacyNoticeVersion, actor User opz.; supersedes opz. | public_id; un solo correttivo diretto per evento | GRANTED/WITHDRAWN/CORRECTED; mai update/delete | patient+purpose+recorded_at, notice |

La pubblicazione ritira la versione precedente nella medesima transazione senza
modificarne testo o titolo. `ConsentRecord` non rappresenta un flag corrente
sovrascrivibile: la decisione effettiva si ricostruisce dalla sequenza temporale
degli eventi per purpose e dalle eventuali correzioni.
| ConsentRecord | evento consenso, non flag sovrascritto | id / UUID | N:1 Patient; N:1 Notice; actor User opz. | provenance required | GRANTED/WITHDRAWN/CORRECTED append-only | patient+created_at, notice |
| AvailabilityTemplate | ricorrenza locale | id / UUID | Practitioner, Location, Service opz. | valid range/time valid | active/inactive/archived; version | practitioner+weekday+dates |
| AvailabilityException | variazione datata | id / UUID | Practitioner, Location | interval valid | active/revoked; version | practitioner+date |
| ClosureDay | chiusura gerarchica | id / UUID | Organization; Location/Room opz. | scope+date/range | active/revoked; version | scope+date |
| ScheduleBlock | occupazione esplicita | id / UUID | Practitioner/Room almeno uno; creator User | end>start; reason | active/cancelled; version | resources+starts_at |
| ResourceOccupancy | proiezione tecnica persistita e unica superficie anti-overlap | id / UUID tecnico | XOR Appointment/ScheduleBlock; Practitioner/Room | owner unique; interval nonempty; GiST exclusion; write solo trigger/funzione DB gestita Alembic | active/inactive derivato dall'owner nella stessa tx | GiST practitioner/room range; reconciliation owner/state |

## Appointment e idempotency

| Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|
| Appointment | prenotazione amministrativa + snapshot | id / UUID | Patient, Practitioner, Room, Service, Location | interval; enum; `price_amount_snapshot NUMERIC(10,2)` nullable CHECK≥0; `price_currency_snapshot NOT NULL CHECK='EUR'` | BOOKED/CHECKED_IN/FULFILLED/CANCELLED/NO_SHOW; version | patient/time, practitioner/time, status/time |
| AppointmentHistory | transizione immutable | id / UUID | N:1 Appointment; actor User, nullable soltanto per `LEGACY_IMPORT` | sequence per appointment; CHECK actor/import reason | append-only | appointment+sequence, occurred_at |
| IdempotencyRecord | deduplica command | id / UUID tecnico | N:1 User; result Appointment opz. | user+endpoint+key; fingerprint | IN_PROGRESS/COMPLETED, expire 24h | scope key, expires |

Appointment conserva service name/code, duration, buffer, `price_amount_snapshot` e `price_currency_snapshot` al booking. Gli snapshot non sono ricalcolati: il reschedule dello stesso Appointment conserva il prezzo; cambiare HealthcareService richiede cancellazione e nuovo Appointment. `ServicePrice` non è Core e resta possibile evoluzione Advanced effective-dated.

## Cura e dossier

| Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|
| CareRelationship | policy Patient–Practitioner | id / UUID | Patient, Practitioner; Appointment/Encounter opz. | source reference coerente; interval | ACTIVE/REVOKED/EXPIRED; version | patient+practitioner+scope+time |
| Encounter | episodio clinico | id / UUID | Patient; Appointment obbligatorio; responsible Practitioner | `appointment_id NOT NULL`, un solo Encounter non `CANCELLED` per Appointment (ADR-044) | PLANNED/IN_PROGRESS/COMPLETED/ENTERED_IN_ERROR/CANCELLED; version | patient+time, practitioner+status |
| EncounterParticipant | worklist/partecipazione | id / UUID | Encounter, StaffMember | encounter+staff+role+start | active/ended; version | staff+active, encounter |
| Observation | misurazione/nota strutturata | id / UUID | Encounter, Patient, author Staff | code/value type valid | preliminary/final/corrected/error; version | patient+code+effective_at |
| Allergy | allergy/intolerance con tri-state | id / UUID | Patient, recorder, Encounter opz. | coded item+active uniqueness | UNKNOWN/KNOWN_ABSENT/PRESENT; active/resolved; version | patient+status |
| MedicationStatement | terapia riferita | id / UUID | Patient, recorder, Encounter opz. | period valid | active/completed/error; version | patient+status+period |
| Problem | problema/diagnosi longitudinali | id / UUID | Patient, recorder, Encounter opz. | code/onset consistency | active/resolved/error; version | patient+status |

## Report, documenti, audit e notifiche

| Entità | Responsabilità | PK / public ID | FK e cardinalità | Unique/constraint | Lifecycle/version | Indici rilevanti |
|---|---|---|---|---|---|---|
| Report | aggregate e unica fonte stato corrente | id / UUID | Encounter, Patient, author Practitioner; current_version FK | encounter+type+sequence | DRAFT/FINAL/AMENDED/ENTERED_IN_ERROR; version | patient+date, encounter, status |
| ReportVersion | contenuto/provenance versionata | id / UUID | N:1 Report; base version opz.; agent User nullable soltanto con activity `MIGRATE` | report+version_no; finalized immutable; CHECK migration agent | DRAFT mutable; FINAL prima finalizzata; AMENDED nuova correzione immutable | report+version, finalized_at |
| Document | metadata file controllato | id / UUID | uploader User, Organization | storage_key; sha256+size; kind CLINICAL/ADMINISTRATIVE; category opz. | PENDING_UPLOAD/AVAILABLE/QUARANTINED/ARCHIVED; version | kind+status, sha256, created_at |
| DocumentLink | ownership contestuale | id / UUID | Document e XOR Patient/Encounter/ReportVersion | target+document unique; CHECK XOR | active/revoked | target, document |
| AuditEvent | foundation write-only Identity F2, query/governance F12 | id / UUID | `actor_user_id` e `actor_session_id` FK interne nullable RESTRICT; target snapshot | outcome CHECK; schema version; runtime no U/D/T | append-only | occurred_at; event+time; actor user+time; actor session |
| OutboxEvent | side effect post-commit | id / UUID | aggregate logical reference | event_id; aggregate+type+sequence | PENDING/PROCESSING/PROCESSED/DEAD_LETTER | status+available_at, aggregate |
| Notification | inbox utente | id / UUID | User; source event public ID snapshot senza FK distruttiva obbligatoria | source_event+recipient+type | UNREAD/READ/ARCHIVED; version | recipient+state+created_at |
| MigrationBatch | evidence tecnica import V1 | id / UUID | nessuna FK a dati V1 | source+mapping hash+reference time unique; runtime senza grant | SUCCEEDED, append-only | created_at |
| LegacyProvenance | source key→target public identity senza PHI/body | id / UUID | N:1 MigrationBatch | batch+legacy entity+legacy id unique; target richiesto se MAPPED | append-only | target entity+public UUID |

`AuditEvent.actor_user_id` è nullable per eventi anonimi o con identità non risolta, come `LOGIN_FAILED`; il riferimento logico e i metadata non devono identificare falsamente un actor. `Notification` può conservare un `source_event_public_id`/snapshot senza FK distruttiva verso OutboxEvent.

## Entità volutamente accorpate/non create

- `SecurityEvent` è una categoria/schema di `AuditEvent`, non una tabella duplicata.
- `AppointmentChange` non è una seconda entità: ogni riga tipizzata `AppointmentHistory` rappresenta una transizione/change con snapshot before/after.
- Provenance clinica è composta da author, timestamps, source, based_on e reason sulle entità/versioni; una tabella generica non è introdotta finché non serve cardinalità multipla.
- `Slot` non è un'entità: è un DTO effimero firmato.
- `Late` non è uno stato/record: è una proprietà derivata.
- History non è generica: `AppointmentHistory` è tipizzata; Report usa ReportVersion; Encounter conserva eventi audit e version.
- `ResourceOccupancy` è una proiezione tecnica indispensabile per un constraint cross-owner, non un nuovo concetto di business.
