# Migration plan V1 → V2

## Delta post-RC1 — F30, non eseguito

Modello A approvato in [ADR-021](adr/ADR-021-single-role-account-contexts.md):
UserRole storico, al massimo una assegnazione corrente e una sola per account
utilizzabile; nuova riga per reassignment, scope conservato e riferimenti
audit/sessione preservati. normalized_email resta globalmente unique.
Nessuna modifica alle revision esistenti o FK diretta User→Role in F29.
Il [piano di impatto](ui-redesign-impact-plan.md) definisce censimento, remediation
manuale, constraint temporali/concorrenza da concretizzare, nuova revision,
revoca sessioni, test e strategia rollback. Non scegliere automaticamente il ruolo
fra assegnazioni legacy. Nessun database è stato aperto o migrato per questo freeze.

## HISTORICAL RC1 — piano V1/V2 e revision precedenti

Le sezioni seguenti documentano il percorso RC1; i contratti Identity superseded
non sono istruzioni per ricreare multi-role nel target F30.

## Principi

Alembic è l'unica autorità schema V2. Ogni revision è etichettata `DOWNGRADE_SAFE` o `FORWARD_FIX_ONLY`, documenta lock/duration/data transform e ha test upgrade da zero e dalla revision precedente. `create_all` non è eseguito in runtime V2. La V1 taggata resta immutabile; l'import usa copie controllate.

## Contratti migration Identity FASE 2

La revision Identity successiva a `20260824_0001` è prevista `DOWNGRADE_SAFE` e crea esclusivamente `User`, `Role`, `Permission`, `RolePermission`, `UserRole`, `Session`, `Invitation`, `PasswordResetToken`, `AuditEvent` e `AuthThrottle`. Non crea Patient, PatientAccountLink, StaffMember, Practitioner, Organization, Location o CareRelationship.

`User` segue la matrice field-by-field di [domain-model.md](domain-model.md): PK bigint identity, public UUID v4, e-mail canonica e normalized unique, hash nullable con CHECK stato, `credential_version` e `version` bigint distinte con default 1, timestamp aware e soli indici public ID/normalized e-mail/status. `AuditEvent` segue [audit-policy.md](audit-policy.md): PK/public UUID, timestamp, event code varchar, outcome checked, FK actor interne nullable `RESTRICT`, snapshot ruolo/target, request ID, IP hash, JSONB allowlisted, schema version e indici minimi espliciti. Il runtime ottiene INSERT Audit e soltanto l'eventuale SELECT interno minimo, mai UPDATE/DELETE/TRUNCATE.

La FASE 8 richiede una nuova revision Alembic per `PatientAccountLink` e le sole estensioni Identity necessarie al Patient Portal. La classificazione attesa è `DOWNGRADE_SAFE` salvo incompatibilità concreta rilevata nel relativo DoR; schema definitivo e revision ID appartengono alla FASE 8 e non sono anticipati qui.

## Mapping dati verificato

| V1 | V2 | Regola |
|---|---|---|
| `specialita` (4) | Specialty | preserva nome/descrizione; genera public ID |
| `medici` (5) | StaffMember + Practitioner + Specialty link | preserva identity/email/albo/active; nessun User; albo resta `V1-LEGACY-UNVERIFIED` su Practitioner e provenance. Non viene creata una ProfessionalCredential perché V1 non fornisce validità/verifica e inventarle sarebbe abilitante |
| `pazienti` (9) | Patient | preserva campi; nessun account link automatico |
| `consenso_privacy/data_consenso` | ConsentRecord legacy | true→GRANTED alla data disponibile; false→nessun grant attivo, import marker se necessario; notice `V1-LEGACY` |
| `visite` (29) PRENOTATA futura | Appointment BOOKED | importabile solo con service/room mapping esplicito e vincoli soddisfatti |
| `visite` PRENOTATA già passata | staging | `NEEDS_REMEDIATION`; non importare come BOOKED attivo |
| `visite` ANNULLATA | Appointment CANCELLED | history import con timestamp/provenance legacy |
| `visite` EFFETTUATA | Appointment FULFILLED + Encounter COMPLETED | istanti completion mancanti marcati legacy/unknown secondo schema, non `now` |
| `referti` (10) | Report + ReportVersion FINAL | body/data/author via visita; versione immutable, provenance import |

Lo stato SQLite verificato è 11 PRENOTATA, 15 EFFETTUATA, 3 ANNULLATA. Il mapping non implica che l'import sia eseguito in FASE 0.

## Dati mancanti e remediation

V1 non ha Organization, Location, Room, HealthcareService, buffer, account, role, CareRelationship, Encounter timestamps completi o timezone offset. Prima dell'import si approva un mapping file versionato e sintetico/configurativo per organization/location/service/room. Ogni visita senza mapping resta in staging `NEEDS_REMEDIATION`; non viene caricata con FK fittizie. Timestamp V1 sono interpretati come wall time Europe/Rome solo dopo check DST; ambigui/nonexistent sono elencati per decisione manuale.

Le e-mail duplicate normalizzate, codici fiscali invalidi, FK orfane, referti senza visita e overlap storici producono report di qualità e stop se superano le soglie. Nessun account, password o invitation è derivato dai dati V1. Nessun conflitto necessario ai constraint viene “corretto” silenziosamente.

## Matrice field-by-field dei gap V1

| Concetto/campo V2 | Fonte V1 | Regola import | Remediation/gate |
|---|---|---|---|
| User/UserRole/Session | assente | non inventare | provisioning separato post-import |
| AvailabilityTemplate/Exception/Closure | assente | non inventare | configurazione manuale obbligatoria prima di nuovi booking V2 |
| Room | assente | solo mapping approvato | `NEEDS_REMEDIATION` se non ricostruibile |
| HealthcareService | motivo/specialità non sono mapping certo | solo mapping esplicito | `NEEDS_REMEDIATION` se non ricostruibile |
| ProfessionalCredential verified | numero albo legacy | importare identifier/provenance | stato non verificato e non abilitante finché validazione manuale |
| CareRelationship LONGITUDINAL/ACTIVE_CARE | assente | non inventare | nessuna relazione |
| CareRelationship PRE_VISIT | Appointment futuro validamente importato | derivare solo dopo mapping/validation | nessuna derivazione da visita passata/cancellata |
| Appointment BOOKED futuro | visita PRENOTATA futura | importare se integralmente mappabile | altrimenti `NEEDS_REMEDIATION` |
| Appointment BOOKED passato | visita PRENOTATA passata | non importare come bookable | `NEEDS_REMEDIATION` |
| price snapshot | assente | `price_amount_snapshot=NULL` (unknown) e currency `EUR` solo se business policy lo consente | altrimenti remediation, mai prezzo corrente inventato |
| occupancy FULFILLED storico | visita EFFETTUATA mappata | active con intervallo/buffer originari ricostruibili | conflitto/missing interval → remediation |
| occupancy CANCELLED/NO_SHOW | stato legacy mappato | inactive | nessuna liberazione retroattiva di FULFILLED |
| occupancy BOOKED futuro | visita futura mappata | active | constraint conflict → remediation |

Il mapping file è approvato e versionato; valori tecnici di staging sono marcati come tali. Nessun default clinico od organizzativo silenzioso entra negli aggregate V2.

## Procedura di import

1. verifica tag/hash V1 e working tree; congela scritture se si tratta di cutover;
2. backup coerente SQLite V1 e checksum; crea database PostgreSQL vuoto isolato;
3. `alembic upgrade head`; readiness schema;
4. extract SQLite **read-only e immutable** da una copia esterna verificata, con source PK/hash e batch ID;
5. validate/count/reconcile e produrre mapping/remediation report;
6. transform/load idempotente per source table+PK dentro batch transaction per aggregate;
7. verificare conteggi, FK, state, occupancy projection/reconciliation, report version, checksum e authorization defaults;
8. creare ruoli/account soltanto tramite provisioning separato approvato;
9. smoke test read-only e poi mutativo esclusivamente nell'ambiente V2 temporaneo;
10. approvazione cutover e archiviazione evidence/manifest.

Lo script import non chiama `seed.py`, non scrive SQLite e non usa il database V1 runtime. Dry-run è obbligatorio. Rilancio con stesso batch non duplica righe.

## Implementazione FASE 21

La revision `20260914_0014` aggiunge `MigrationBatch` e
`LegacyProvenance`, entrambi sottratti ai grant del runtime. La chiave di batch
è deterministica su hash sorgente, hash mapping e reference time; la provenance
è unica per batch, tabella e PK legacy e conserva soltanto tipo/ID tecnico,
tipo/public UUID target, outcome e reason code. Non conserva body clinico o
campi anagrafici. La revision è `FORWARD_FIX_ONLY` dopo un import: il rollback
operativo di dati importati usa restore, non downgrade distruttivo.

`scripts/migrate_v1_to_v2.py` accetta esclusivamente una copia esterna al
repository, un SHA-256 atteso, un mapping JSON esplicito e un reference time
timezone-aware. Il target deve essere `APP_ENV=test`, superare ADR-019 e avere
nome `salus_test_migration_<suffix>`. Il comando non crea il database né esegue
Alembic implicitamente. Estrazione e re-hash avvengono in read-only; l'intero
load, provenance e reconciliation sono una singola transazione. Un target non
vuoto è rifiutato, salvo il rerun dell'identico batch già riuscito.

Tre nullability circoscritte rendono possibile l'import senza inventare User:
AppointmentHistory ammette actor nullo soltanto con `LEGACY_IMPORT`, una
PrivacyNoticeVersion senza creator soltanto per `V1-LEGACY`, ReportVersion
senza agent soltanto per activity `MIGRATE`. I normali command restano obbligati
ad avere actor/creator/agent. Nessun User, account link, Availability,
CareRelationship o credential verificata viene creato.

Il dry-run controllato del 2026-09-14 sulla copia con hash
`24e8e695b9463ee08349caeda2ec98c4fc38ef9d4df7dd2add7fd5f453624811`
ha riconciliato 4 specialità, 5 medici, 9 pazienti, 29 visite e 10 referti:
21 Appointment importati (15 FULFILLED, 3 CANCELLED, 3 BOOKED futuri),
15 Encounter COMPLETED, 10 Report con ReportVersion FINAL e 8 consensi
GRANTED. Otto PRENOTATA già passate sono `NEEDS_REMEDIATION`; un Patient senza
grant attivo è skipped con marker. Sono stati creati zero User, account link,
Availability, CareRelationship e ProfessionalCredential. Il target isolato
`salus_test_migration_real_f21` è stato eliminato al termine e l'hash sorgente
è rimasto invariato.

## Gate qualità

- source hash uguale prima/dopo;
- conteggi per tabella/stato riconciliati e differenze spiegate;
- zero FK orfane, zero public ID duplicate, zero report senza version;
- zero User/PatientAccountLink creati implicitamente;
- authorization default deny e body clinico non visibile a Reception/SysAdmin;
- backup/restore e rollback rehearsal completati;
- performance degli indici e constraint provata su volume standard.

Dettaglio operativo del rollback in [rollback-plan.md](rollback-plan.md).

## F30 — cutover single-role post-RC1

La revision `20260918_0015` aggiunge `UserRole.is_current`, rimuove la unique
storica `(user_id, role_id)`, aggiunge la unique parziale su `user_id WHERE
is_current` e il check dell'intervallo. Prima del DDL acquisisce lock esclusivi
sulle tabelle Identity coinvolte e fallisce con `F30_PREFLIGHT_BLOCKED` se trova:
account utilizzabili senza una sola assignment active, più assignment active,
combinazioni PATIENT+Staff o SYSADMIN+altro ruolo, scope incompatibili,
intervalli invertiti o PatientAccountLink non compatibili. Non sceglie mai una
assignment e non modifica dati clinici.

Una sola assignment RC1 active è marcata current anche se temporalmente scaduta:
la migration conserva la storia e il login resta fail-closed. Tutte le Session
ancora aperte vengono revocate al cutover, preservando righe, hash, FK e binding.
La remediation è esterna, esplicita e approvata: corregge il dataset RC1 e poi
riesegue la stessa revision; la migration non contiene euristiche.

La revision è `FORWARD_FIX_ONLY` con qualsiasi User presente. Il downgrade è
ammesso solo su schema identity vuoto per supportare test fresh DDL; dopo dati F30
si procede con forward fix o restore approvato, perché la unique RC1 perderebbe la
possibilità di periodi storici ripetuti dello stesso Role.
