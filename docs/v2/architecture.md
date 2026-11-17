# Architettura backend

## Baseline verificata e trasformazione

La V1 usa router FastAPI che accedono direttamente a SQLAlchemy e, in più punti, incorporano validazione e `commit`. La configurazione SQLite è hard-coded, gli istanti sono `datetime` naive e `create_all` sostituisce le migrazioni. Questa struttura è adeguata al prototipo ma incompatibile con concorrenza, autorizzazione e audit V2. La V2 conserva FastAPI, SQLAlchemy e Pydantic, sostituendo database, confini e policy senza riscrivere il prodotto come microservizi.

## Modular Monolith

Un processo applicativo e un database PostgreSQL ospitano moduli coesi. Ogni modulo possiede modelli, policy e servizi applicativi; espone contratti Python e API, non query sulle proprie tabelle.

La collocazione runtime concreta introdotta in FASE 1 è `app/v2/`: è un namespace
del medesimo Modular Monolith e non un microservizio o un secondo prodotto. La
Platform risiede nei package `platform`, `shared`, `operations` e `api`; i moduli
di dominio della tabella seguente saranno aggiunti soltanto dalle rispettive fasi.

Da FASE 17 il deployable è materializzato da una singola immagine applicativa
Python 3.12 usata con comandi distinti per migration one-shot, API ASGI e worker
Outbox. Il frontend statico è servito da un reverse proxy non privilegiato; API e
worker condividono codice e database e non diventano microservizi. PostgreSQL e
document storage sono volumi persistenti sulla rete backend interna.

| Modulo | Responsabilità | Può dipendere da |
|---|---|---|
| `shared` | Clock, ID pubblici, errori, pagination, UoW, primitives | nessuno |
| `identity` | User, ruoli, sessioni, inviti, reset, CSRF, throttle | shared, audit write contract |
| `organization` | Organization, Location, Room, Specialty, Service, staff/qualifiche | shared, identity contracts |
| `patients` | anagrafica, account link, privacy/consent | shared, identity contracts, audit port |
| `scheduling` | template, eccezioni, chiusure, blocchi, slot calcolati | shared, organization contracts |
| `appointments` | booking, state/history, idempotency, occupancy | shared, patients, organization, scheduling, audit/outbox ports |
| `clinical` | CareRelationship, Encounter, dossier/observations | shared, patients, organization, appointments contracts, audit port |
| `reports` | Report/ReportVersion e finalizzazione | shared, clinical, documents contract, audit/outbox ports |
| `documents` | metadata, upload/download autorizzato, storage | shared, patients/clinical authorization contracts, audit port |
| `notifications` | Outbox consumer e notifiche in-app | shared, identity contracts |
| `audit_privacy` | AuditEvent append-only (foundation persistente F2), query/governance F12, ConsentRecord | shared, identity context |
| `operations` | health, readiness, build info, maintenance jobs | contratti read-only degli altri moduli |

Le dipendenze inverse verso audit, outbox e storage usano porte applicative definite dal chiamante e adapter in-process. Sono vietati cicli, import di router da servizi, query cross-module non dichiarate e accesso diretto del frontend al database.

La FASE 2 crea soltanto Identity account foundation e il minimo adapter persistente AuditEvent necessario al fail-closed. PatientAccountLink resta nel modulo `patients` ed è implementato in FASE 8; Organization, Patient master, StaffMember/Practitioner e scope organizzativi arrivano in FASE 4. CareRelationship resource-aware arriva in FASE 9. La FASE 12 amplia Audit con query/governance ma non ricrea la tabella.

## Strati interni

Ogni modulo usa `domain` (entità, value object, policy pure), `application` (command/query handler, autorizzazione, UoW), `infrastructure` (SQLAlchemy, storage, worker) e `api` (Pydantic, mapping HTTP). I router validano protocollo, costruiscono il principal e invocano un handler; non contengono business logic né `commit`.

## Confini transazionali

Una richiesta mutativa Core corrisponde a un command e a una transaction PostgreSQL:

1. autenticazione, CSRF e parsing precedono la transaction;
2. dentro la transaction si rivalutano autorizzazione/resource scope e precondizioni correnti;
3. si acquisiscono lock/advisory lock quando previsti, si mutano aggregate e history;
4. AuditEvent e gli eventuali OutboxEvent sono inseriti nella stessa transaction;
5. un solo Unit of Work effettua commit o rollback; il router non committa;
6. side effect esterni avvengono solo dopo commit tramite worker outbox.

Booking include idempotency record, appointment, occupancy, history, audit e outbox. Check-in include appointment, encounter, CareRelationship/history e audit. Encounter completion include encounter, appointment fulfillment, history e audit. Report finalization include nuova ReportVersion, stato report, audit e outbox. Se una parte fallisce, tutto il command viene annullato.

Le query sono transaction read-only e applicano autorizzazione prima della serializzazione. Una lettura clinica sensibile registra audit sincrono in una transaction breve separata ma obbligatoria; se l'audit non può essere persistito, il contenuto non è restituito.

## Persistenza e concorrenza

PostgreSQL è l'unico runtime V2; Alembic è l'unico meccanismo schema. PK interne `bigint` non sono esposte; ogni risorsa API usa `public_id UUID v4` immutabile e unique. Timestamp persistiti sono `timestamptz` UTC; date e orari ricorrenti locali sono tipizzati separatamente. Aggregate mutabili critici hanno `version bigint` incrementale e `If-Match` API.

L'esclusione degli overlap usa una proiezione tecnica `ResourceOccupancy` e constraint GiST descritti in [scheduling-policy.md](scheduling-policy.md). È necessaria perché `Appointment` e `ScheduleBlock` sono tabelle diverse ma competono per le stesse risorse.

## Configurazione e dipendenze

La FASE 1 implementa una configurazione tipizzata con `pydantic-settings` o equivalente coerente con la combinazione FastAPI/Pydantic adottata. La configurazione viene validata interamente prima di creare Engine/Session factory o avviare il server.

### Contratto runtime congelato

| Variabile | Obbligo e valori |
|---|---|
| `APP_ENV` | obbligatoria, senza default; esclusivamente `development`, `test`, `demo`, `production_like` |
| `DATABASE_URL` | obbligatoria, senza default; DSN `postgresql+psycopg://...` |
| `ORGANIZATION_TIMEZONE` | default progettuale `Europe/Rome`; deve essere una timezone IANA valida e coincidere col Core |
| `TRUSTED_ORIGINS` (da FASE 2) | allowlist esatta di origin browser; nessun wildcard con credential e nessun origin deployment hardcoded |

`production` non è un valore Core. `APP_ENV` mancante o invalido e `DATABASE_URL` mancante/incompatibile producono **fail fast** prima di qualsiasi connessione. Non esiste fallback SQLite o verso un database alternativo: SQLite V1 è soltanto fonte legacy read-only per la futura migrazione.

Formato canonico:

```text
postgresql+psycopg://USER:PASSWORD@HOST:PORT/DATABASE
```

Esempio esclusivamente documentale con credenziali sintetiche:

```text
postgresql+psycopg://salus:example@localhost:5432/salus_dev
```

Lo scheme deve identificare PostgreSQL con psycopg; `sqlite://` e `sqlite:///` sono rifiutati. Gli errori di startup possono indicare environment, driver/scheme, host redatto e database name, ma non password, DSN completa o altri secret.

### Precedenza e file locali

Precedenza: (1) process environment, (2) `.env` locale quando consentito, (3) nessun default per `APP_ENV`/`DATABASE_URL`. In `development`, `test` e `demo`, `.env` è una convenienza locale. Se `APP_ENV` manca nel process environment, il loader può leggere da `.env` soltanto un valore locale fra questi tre; un `.env` che dichiara `production_like` è rifiutato. In `production_like`, `APP_ENV`, `DATABASE_URL` e secret arrivano da process environment/secret injection e il runtime non dipende da `.env`.

Un `.env` reale non è versionato. `.env.example` è versionato senza secret reali. La strategia tecnica scelta in FASE 1 deve rispettare e testare questa precedenza.

### Test database guard

Prima di migration, schema setup o fixture mutative devono essere vere tutte le condizioni:

```text
APP_ENV == test
SALUS_TEST_DATABASE == 1 (stringa esatta)
DATABASE_URL usa PostgreSQL + psycopg
database name è `salus_test` o `salus_test_<suffix>` conforme alla grammatica sicura
```

`true`, `yes` e `on` non equivalgono a `1`. Una sola condizione falsa causa refusal prima di ogni scrittura. In `development`, `demo` o `production_like`, `SALUS_TEST_DATABASE=1` è incoerente e non abilita mai operazioni di test mutative.

Convenzione database del progetto: `salus_dev`, `salus_test`/`salus_test_<suffix>`, `salus_demo`, `salus_production_like`; host e credenziali non sono hard-coded. Solo il full-match della grammatica test è abilitante per i test mutativi.

Il nome ammesso dal guard è esattamente `salus_test` oppure
`salus_test_<suffix>`, con suffix non vuoto formato da segmenti lowercase
alfanumerici separati da underscore. Esempi validi: `salus_test`,
`salus_test_ci`, `salus_test_auth`, `salus_test_123`. Sono rifiutati anche falsi
prefissi come `salus_testproduction` e nomi con trattino come `salus_test-demo`,
oltre a `salus`, `salus_dev`, `salus_demo`, `salus_production_like`, `postgres`.

Segreti, cookie/security config, trusted origins, document root, limiti upload, retention e build version restano configurazione validata per ambiente. Dipendenze runtime devono essere pinning compatibile e vulnerability-scanned; l'introduzione esatta è parte della FASE 1/CI, non della FASE 0. La decisione completa è in [ADR-019](adr/ADR-019-runtime-configuration-and-test-database-safety.md).

### Support matrix Core congelata

| Componente | Linea supportata |
|---|---|
| Python | `3.12.x` |
| PostgreSQL | `17.x` |
| Estensione PostgreSQL | `btree_gist` |
| SQLAlchemy | `2.0.x` |
| Driver PostgreSQL | `psycopg 3.x` |
| Alembic | linea compatibile con SQLAlchemy 2.0 |
| FastAPI/Pydantic | combinazione compatibile con V1 e Python 3.12, senza cambi major non necessari |

Major e minor runtime sono congelati. FASE 1 sceglie e blocca le versioni esatte, usando l'ultima patch security/bugfix disponibile della linea adottata; ogni release registra le versioni effettive nella release evidence. Questa decisione non installa dipendenze in FASE 0.

La risoluzione FASE 1 usa Python `3.12.13`, PostgreSQL image `postgres:17.11`,
SQLAlchemy `2.0.36`, psycopg `3.3.4`, Alembic `1.19.1`, FastAPI `0.115.6`,
Pydantic `2.10.4`, pydantic-settings `2.15.0` e tzdata `2026.3`.

### Readiness locale FASE 1 (non architetturale)

La FASE 1 usa CPython 3.12.13 in `.venv-v2`; la `.venv` V1 resta Python
3.11.9 e non viene modificata. Docker Desktop espone un engine Linux e avvia le
due istanze PostgreSQL 17.11 previste. `psql` host-side non è installato né
richiesto: le verifiche amministrative usano il client incluso nel container.

## HTTP e protezioni

- CORS/`TRUSTED_ORIGINS` sono allowlist esatte per ambiente; mai wildcard con credential e nessun origin deploy hardcoded.
- Cookie sessione: `HttpOnly`, `SameSite=Lax`, `Path=/`, Domain omesso; `salus_session`/Secure false in development/test, `__Host-salus_session`/Secure true in demo/production_like.
- Le mutazioni autenticate richiedono exact-origin e Synchronizer CSRF da 32 byte nella Session, restituito in JSON e mantenuto dalla SPA solo in memoria. Login/recovery/reset/activation sono JSON-only e usano Origin esatto, Referer fallback fail-closed e Fetch Metadata.
- Session token opaco da 32 byte CSPRNG; soltanto SHA-256 `BYTEA UNIQUE NOT NULL` nel DB. Cambio amministrativo chiude assegnazione, crea nuova riga, revoca tutte Session e audita atomicamente; nuovo login (ADR-021).
- Security headers, body/upload limit, rate limit su login/reset/inviti.
- Errori normalizzati senza stack trace o dettagli DB.
- `/health` prova il processo. `/ready` riflette soltanto le capability installate nella release corrente: da FASE 1 valida configurazione backend, raggiungibilità PostgreSQL e revision Alembic attesa; da FASE 11 aggiunge read/write probe del document storage; da FASE 12 aggiunge lo stato worker/outbox quando applicabile.

## Mappa V1 → V2

| V1 reale | Componente V2 | Preservare | Sostituire/aggiungere |
|---|---|---|---|
| `Specialita` | `Specialty` | nome/descrizione | public ID, lifecycle, services |
| `Medico` | `StaffMember` + `Practitioner` + qualifiche | identità professionale, albo, specialità | account separato, credential e service assignment |
| `Paziente` | `Patient` + legacy `ConsentRecord` | anagrafica e consenso storico | account link su invito, version/lifecycle |
| `Visita` | `Appointment`; se effettuata anche `Encounter` | persone, motivo, istante, stato storico | room/service snapshot, history, occupancy, concurrency |
| `Referto` | `Report` + `ReportVersion FINAL` | diagnosi/data/provenienza | immutabilità e versioning |
| SQLite/`create_all` | PostgreSQL/Alembic | dati tramite migrazione provata | schema e transazioni runtime |
| API root + ID interni | `/api/v2` + public IDs | semantica Core utile | contratti, pagination, errori, auth |
| selettore ruolo UI V1 (storico) | ruolo unico assegnato + contesto verificato | nessun selettore/switch; cambio amministrativo | backend security, revoca e audit |
| slot fissi da visita | disponibilità + slot calcolati | durata V1 come dato legacy | servizi, buffer, horizon, room, constraint |
| script globali | ES Modules progressivi | UI responsive/accessibile V1 | router, state, API client, pages/components |

## Incompatibilità rilevate

Non esiste una decisione della roadmap incompatibile con dati che debbano restare runtime V1. Esistono gap intenzionali: timestamp naive, stati accorpati, assenza di room/service/account e autorizzazione cosmetica. Sono trattati come trasformazioni esplicite in [migration-plan.md](migration-plan.md), non come conversioni in-place. La proiezione `ResourceOccupancy` è un raffinamento tecnico necessario a far rispettare al DB overlap tra appointment e block; non altera la regola di business della roadmap.
