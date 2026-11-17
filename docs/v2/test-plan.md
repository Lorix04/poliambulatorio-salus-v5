# Test strategy

> **F33 implementation e self-audit: PASS.** Vedi
> [evidence F33](evidence/f33-final-validation.md) per la campagna finale,
> browser matrix, performance, migration, continuity e supply chain. Il final
> release gate indipendente resta separato.

## CURRENT POST-RC1 DESIGN CONTRACT — acceptance F30

[ADR-021](adr/ADR-021-single-role-account-contexts.md) richiede:

- corrente unico anche fra writer concorrenti e ripetizioni storiche dello stesso Role;
- login senza scelta, tre contesti compatibili e matrice negativa;
- e-mail globale unique, collisione Patient con QUALSIASI User non enumerativa;
- no auto-link, no conversione account cross-context;
- nuova assegnazione/storia, revoca globale, nuovo login;
- race login/reassignment e mutation/revocation; rollback se audit fallisce;
- status/tempo/corrente distinti, no fallback, no self-escalation;
- SYSADMIN senza body, target scope corrente;
- rimozione client/API switch, aggiornamento OpenAPI insieme al runtime.

F31/F32 verificano safety binding, cleanup cache, idempotency retry stabile,
ETag/componenti, confini di ruolo, scope e minimizzazione. F33 completa il gate
dedicato responsive/accessibilità, fresh clone e candidata RC2. L'acceptance
F30–F33 è registrata nelle rispettive evidence.
Guard DB completo sempre obbligatorio.


## Baseline V1 verificata

Il repository contiene 37 test pytest in cinque file, eseguiti su SQLite in-memory con dependency override, e 112 test Node in otto file `*.test.js` su helper frontend. Coprono booking base/conflitti, stati, referti, update/integrità, responsive helpers, filtri, form, cambio contesto, grafici e privacy. Non coprono autenticazione, PostgreSQL concurrency, migration, idempotency, authorization reale o E2E browser.

Comandi canonici V1:

```powershell
.venv\Scripts\python.exe scripts/run_v1_tests_safely.py
$tests = (Get-ChildItem tests -Filter '*.test.js').FullName
node --test $tests
```

Il backend legacy non deve essere lanciato con pytest direttamente dalla root:
l'import di `app.main` esegue ancora `create_all` sul path SQLite relativo. Il
runner versionato calcola l'hash del DB reale, crea una working directory
temporanea esterna al repository, esegue lì pytest con il repository nel path
di import, verifica nuovamente l'hash e rimuove il temporaneo. Se non può creare
l'isolamento, rifiuta senza avviare pytest.

## Livelli V2

| Livello | Oggetto | Ambiente | Gate |
|---|---|---|---|
| unit | value object, Clock, fingerprint, formatter, field policy pura | process-local | ogni PR |
| domain | FSM, cancellation, relationship, report rules | no DB/FrozenClock | ogni PR |
| integration | handler+PostgreSQL+storage adapter | PostgreSQL reale ephemeral | ogni PR |
| authorization | ruolo/scope/relationship/campo, allow+deny | PostgreSQL matrix fixtures | ogni PR, zero bypass |
| contract | OpenAPI, status/error/DTO/ETag/public ID | ASGI/API live | ogni PR |
| concurrency | overlap, version race, lock ordering | PostgreSQL multi-connection | ogni PR sulle slice critiche |
| idempotency | same/different payload, timeout/crash | PostgreSQL + failure injection | booking gate |
| migration | fresh upgrade, upgrade V-1, safe downgrade, import dry-run | ephemeral DB + V1 copy read-only | ogni revision/release |
| E2E | login single-role/entry-context/portal/reception/clinical/report/document | browser + stack isolato | nightly/release |
| performance | availability/list/booking concorrente | dataset standard | release candidate |
| accessibility | axe/manual keyboard/screen reader smoke/viewport | browser | PR per UI + release |
| UAT | scenari stakeholder | staging sintetico | release approval |
| fresh clone | setup completo da repository | runner pulito | release |
| backup/restore | DB+document manifest | staging temporaneo | release |

SQLite non sostituisce PostgreSQL nei test di constraint, transaction, timezone o migration. Unit test possono usarlo solo per componenti che non dipendono da semantica DB e devono essere etichettati.

## Fixtures e sicurezza dati

Factory deterministiche con public ID noti, `FrozenClock`, timezone Europe/Rome e dataset esclusivamente sintetico. Ogni test mutativo usa database/schema temporaneo; mai `poliambulatorio.db`, backup V1 o `seed.py`. Il guard rifiuta prima della creazione di qualsiasi Engine e quindi prima di migration/schema/fixture se non sono contemporaneamente veri `APP_ENV=test`, `SALUS_TEST_DATABASE=1` come stringa esatta, DSN PostgreSQL/psycopg e dbname `salus_test` o `salus_test_<suffix>` conforme a `^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$`. `true`, `yes`, `on`, ambienti non-test, `salus_testproduction`, nomi con trattino e nomi diversi non abilitano scritture. Storage test usa directory temporanea con teardown verificato.

Il dataset dimostrativo F20 usa inoltre un guard distinto: `demo` può scrivere
soltanto `salus_demo` e non accetta l'acknowledgement test; durante i test è
ammesso esclusivamente un target che supera ADR-019. La suite verifica rifiuto
di development/production-like/database arbitrari, reference time aware,
conteggi e relazioni, idempotenza e identità semantiche uguali dopo rebuild con
lo stesso seed. I byte documento sono piccoli, sintetici e collocati in storage
privato temporaneo.

La suite F21 crea per ogni integration case un database
`salus_test_migration_<suffix>` dedicato, lo porta ad Alembic head e lo elimina
dopo il test. Copre mapping e reconciliation semantica, rerun senza duplicati,
target non vuoto, schema SQLite errato/corrotto, duplicate key, FK legacy rotta,
stato non mappabile, hash/document mismatch e rollback totale su failure DB.
Il gate locale reale copia V1 in temp, verifica hash, apre con
`mode=ro&immutable=1`, migra e riconcilia, esegue read check e distrugge soltanto
il target dal nome esatto. I report contengono counts, reason code, hash e public
batch ID, mai anagrafiche o body clinici.

Fixture post-RC1 con account single-role distinti. Fixture legacy multi-role solo per test espliciti di rifiuto/remediation, mai login normale. Ogni endpoint sensibile ha test: anonimo, ruolo sbagliato, scope sbagliato, relazione assente/scaduta/revocata, campo vietato e happy path. Snapshot response cercano forbidden fields.

## Matrice configurazione FASE 1

| Caso | Esito obbligatorio |
|---|---|
| `APP_ENV` missing | startup/config failure prima della connessione |
| `APP_ENV` invalid | failure |
| `DATABASE_URL` missing | failure |
| `DATABASE_URL=sqlite:///...` | failure, nessun fallback V1 |
| `APP_ENV=test`, acknowledgement missing | mutative DB test refused |
| `APP_ENV=test`, `SALUS_TEST_DATABASE=0` | refused |
| `APP_ENV=test`, `SALUS_TEST_DATABASE=1`, dbname `salus_demo` | refused |
| `APP_ENV=development`, `SALUS_TEST_DATABASE=1` | mutative DB test refused |
| `APP_ENV=demo`, `SALUS_TEST_DATABASE=1` | mutative DB test refused |
| `APP_ENV=production_like`, `SALUS_TEST_DATABASE=1` | mutative DB test refused |
| `APP_ENV=test`, `SALUS_TEST_DATABASE=1`, dbname `salus_test_ci` | allowed |

Test aggiuntivi verificano precedenza process environment→`.env`, rifiuto di `.env` per `production_like`, redazione della password/DSN negli errori e default `ORGANIZATION_TIMEZONE=Europe/Rome`. Nessun caso usa SQLite V1.

Suite Platform reale:

```powershell
$env:APP_ENV = 'test'
$env:SALUS_TEST_DATABASE = '1'
$env:DATABASE_URL = 'postgresql+psycopg://<owner>@localhost:5433/salus_test'
$env:SALUS_TEST_RUNTIME_DATABASE_URL = 'postgresql+psycopg://<runtime>@localhost:5433/salus_test'
.venv-v2\Scripts\python.exe -m pytest tests_v2 -q -p no:cacheprovider
```

Le credenziali sono iniettate localmente e non versionate. `tests_v2` è
separata dal `tests/conftest.py` V1, così l'import V2 non apre SQLite. Con
`APP_ENV=test`, sia il bootstrap applicativo sia la factory Engine applicano il
guard prima di `create_engine`; sentinel separati coprono `salus_demo`,
`salus_dev` e `salus_testproduction` anche durante `import app.v2.main`.

I test PostgreSQL verificano inoltre tutti i flag non privilegiati del runtime,
lettura ma nessun DML/TRUNCATE su `alembic_version`, revision missing/wrong,
connection failure ripetuto e statement bloccato. Il probe readiness usa una
connessione Psycopg dedicata senza pool applicativo, con connect timeout e
statement timeout entrambi pari a 3 secondi.

Il lock si rigenera deterministicamente con:

```powershell
uv pip compile --universal --python-version 3.12 requirements.in --output-file requirements.txt
```

CI e fresh environment sincronizzano `requirements.txt`; non rieseguono una
resolution libera dalle sole dipendenze dirette.

FASE 22 materializza i comandi in tre workflow GitHub Actions. Il fast gate
esegue lock check, compile/static policy, OpenAPI no-drift, frontend, V1 safe
runner e l'intera suite V2 contro `salus_test_ci`. Il heavy gate schedulato o
manuale ripete la full regression e aggiunge build Docker. Il runner V1 usa
`--allow-missing-protected-db` esclusivamente in clean clone: verifica che il
file ignorato sia assente prima e dopo e mantiene sempre una cwd temporanea
esterna. `test_ci_pipeline.py` valida action SHA, permessi, version pin,
determinismo SBOM e metadata senza secret.
Su runner senza client PostgreSQL host, i test F16 usano
`scripts/ci/postgres_client.py` con un container test nominato esplicitamente:
soltanto `pg_dump`/`pg_restore` sono ammessi e i byte archive attraversano
stdin/stdout, senza mount di dati o accesso a database development.

## Matrice FASE 2 Identity — HISTORICAL RC1

Matrice ed evidence sotto documentano test originali: multi-role/switch non sono
acceptance futura. Prevale la matrice F30 in apertura; nessun test storico reinterpretato.

Tutti i test mutativi usano PostgreSQL test protetto e `Clock`; la concurrency usa connessioni reali indipendenti.

| Area | Casi minimi | Evidenza target |
|---|---|---|
| User/Role | schema field-by-field, CHECK hash per INVITED/ACTIVE/LOCKED/SUSPENDED/DISABLED; version increment distinta da credential_version; timestamp aware/Clock; indici public_id/normalized_email/status; sette Role Core deterministici; nessun User demo; UserRole unique e composite FK Session | migration + DB integration |
| e-mail | normalizzazione idempotente, collisione case, dominio normalizzato, whitespace esterno, invalida | unit + unique DB |
| password | 14/15/128/129 code point, Unicode/whitespace senza trim/normalize, no composition, current reuse; hash non serializzato/loggato | unit/contract/log capture |
| Argon2id | parametri 19456/2/1, salt 16/hash 32, hash/verify/rehash; benchmark median/p95 con hardware/Python e ciascuno <1s | benchmark artifact; fase bloccata sopra target |
| login | single role crea Session; multi-role risponde 409 e non crea Session/cookie; secondo step rivalida password/role; scelta errata; UserRole half-open `valid_from`/`valid_until` condiviso; nessun default DB/privilegio | API+DB contract + boundary regression |
| enumeration/throttle | unknown/wrong/LOCKED/SUSPENDED/DISABLED stesso 401; dummy verify; failure unknown incluso; 5/15m per HMAC identifier+client IP; 429 generic; success clear; XFF ignorato; update concorrenti serializzati | response snapshot + Clock/PG concurrency |
| session/token | raw assente da DB/log/storage browser; digest BYTEA unique; token da 32 byte; idle/absolute; health/ready/static/anonymous/401/403 non sono activity | DB/log/unit/API |
| role switch | ownership/assegnazione temporalmente eleggibile; cambio effettivo ruota session token+CSRF e invalida old token atomicamente; same-role no-op deterministico; active role scaduto revoca/audita e risponde 401 senza fallback | integration/concurrency/boundary |
| cookie | nome/Secure per quattro APP_ENV; HttpOnly/Lax/Path=/, Domain omesso, clear logout | response header contract |
| origin pre-auth | Origin allowed/rejected; Referer fallback; entrambi missing; `Sec-Fetch-Site: cross-site`; Content-Type non JSON | API matrix |
| CSRF authenticated | missing/invalid/valid su ogni mutation; token solo JSON/in-memory; role switch rotation | API/browser contract |
| Invitation | token body, hash-only, 24h, expiry/reuse/revoke; activation atomica senza Session; due redemption un solo vincitore | PG multi-connection |
| PasswordReset | recovery sempre 202; token body/hash-only 30m; commit prima della delivery; delivery failure reissue/revoke; expiry/reuse/concurrency; credential_version++; revoca Session; nessuna nuova Session | API+PG multi-connection/failure injection |
| IdentityDelivery | InMemory test; post-commit obbligatorio; bootstrap/recovery commit failure non consegna; reissue dopo delivery failure; LocalFile in run directory privata esterna al repository con path canonicale e permessi OS; collisione file non distruttiva e cleanup limitato al file creato dall'invocazione corrente; production_like fail-safe; CLI failure senza secret | adapter/transaction/path/permission/ownership tests |
| Authorization F3 | catalogo/mapping deterministici; deny-default auditato; capability solo active role; SysAdmin senza clinical; Auditor field-limited; API Identity admin protette | PostgreSQL mapping, API negative matrix, field projection e frontend capability test |
| Organization F4 | Organization singola; scope Organization/Location; Patient masked 404; paginazione 25/max100; staff Invitation post-commit; vincoli master; service/practitioner qualificati; audit atomico | `test_organization.py`, migration roundtrip, PostgreSQL constraint e frontend capability projection |
| AuditEvent F2 | schema completo; event_code/outcome catalog; FK actor nullable RESTRICT e nullability per login/context/logout; snapshot target/role; metadata JSONB allowlist e source IP HMAC; indici minimi; audit failure rollback su login/switch/activation/reset; runtime INSERT ma nessun UPDATE/DELETE/TRUNCATE e nessuna query API | transaction/grant/schema/index/contract |
| migration | upgrade/downgrade/upgrade `20260827_0002_identity` equivalente; tabelle solo F2; Role idempotenti; User/Audit column inventory e constraint esatti; runtime privileges | Alembic integration |
| V1 | regression esclusivamente safe runner, hash SQLite invariato | runner output + hash evidence |

`PatientAccountLink` e relativi inviti/race non sono acceptance FASE 2: passano alla matrice FASE 8. Provisioning StaffMember e scope Organization/Location passano alla FASE 4; catalogo/mapping Permission e capability session passano alla FASE 3.

### Evidence FASE 3 e FASE 4

- `tests_v2/test_authorization.py` verifica catalogo/mapping, active-role only,
  deny-default auditato, matrice RolePermission esatta, field projection, API
  Identity amministrative, auto-escalation negata e scope target.
- `tests_v2/test_organization.py` verifica bootstrap Organization singola,
  isolamento Patient cross-organization con masked 404, scope Location,
  provisioning staff/Invitation, catalogo publishable, credential expiry,
  rollback quando Audit fallisce, CHECK/FK PostgreSQL, paginazione stabile oltre
  100 record ed ETag forti resource-bound con stale update rifiutato.
- `tests_v2/test_migrations.py` attraversa linearmente Platform → Identity →
  Authorization → Organization e ritorna a base prima del nuovo upgrade.
- `tests_v2/frontend_organization.test.mjs` prova che la UI proietta soltanto
  capability dell'active context; il backend resta il boundary autorevole.

### Evidence FASE 2

- PostgreSQL protetto `salus_test`: `python -m pytest tests_v2 -q` verifica
  Platform + Identity, migration, constraint, grant, API, security e concurrency
  (142 test verdi senza skip nell'esecuzione finale delle correzioni audit; il
  test path usa una junction come fallback Windows quando il symlink è negato).
- Frontend Identity: `node --test tests_v2/frontend_identity.test.mjs` verifica
  restore/login/role picker/logout/context, CSRF injection, activation/recovery/reset
  e assenza di `localStorage`/`sessionStorage` nei moduli auth.
- Benchmark Argon2id rieseguito il 2026-08-30 su AMD Ryzen 5 7600X (6 core/12
  thread), 31.1 GiB RAM, Windows, Python 3.12.13, pwdlib 0.3.1,
  argon2-cffi 25.1.0, 15 campioni: hash median 13.32 ms, p95 13.56 ms;
  verify median 12.83 ms, p95 13.43 ms. Profilo 19456 KiB/2/1,
  salt 16/hash 32; entrambi sotto il target di 1 secondo.
- La regressione V1 resta autorizzata solo tramite
  `.venv\Scripts\python.exe scripts/run_v1_tests_safely.py`, con SHA-256 del
  database reale verificato prima/dopo.
- Le correzioni audit FASE 2 sono coperte da
  `tests_v2/test_identity_audit_fixes.py` e dai test estesi di
  `test_identity_security.py`/`test_config.py`: confini temporali UserRole,
  revoca del ruolo attivo, throttle concorrente, rollback audit, delivery
  post-commit/reissue, HMAC keyed e LocalFile path/permission security.
- FASE 5/6: `.venv-v2\Scripts\python.exe -m pytest
  tests_v2/test_scheduling.py tests_v2/test_appointments.py -q` copre slot
  computed, first-available, DST, horizon/buffer, idempotency, ETag,
  ResourceOccupancy/trigger/grant, audit rollback e race PostgreSQL. La race
  principale usa 24 connessioni concorrenti sul medesimo slot e accetta un
  solo risultato logico; i constraint practitioner e room sono verificati
  separatamente. `node --test tests_v2/*.test.mjs` copre anche il client F5/F6.
- Acceptance differite senza evidence non sono marcate complete: Patient-own
  richiede PatientAccountLink F8, check-in/fulfillment richiedono Encounter F9
  e gli eventi prodotto Outbox/Notification richiedono F12.
- Evidence F7: `test_reception.py` copre ricerca Patient scoped/deterministica,
  agenda per business day e no-show con history; i test organization/appointment
  mantengono masked 404, ETag e transazioni. `frontend_reception.test.mjs`
  copre ricerca, ETag edit e agenda locale. Check-in non è dichiarato verificato
  prima della slice Encounter F9.

## Scenari critici

- 20+ booking simultanei sullo stesso slot: un solo 201/logical result, altri 409;
- stesso Idempotency-Key dopo timeout, payload canonicalmente uguale/diverso;
- booking concorrente a ScheduleBlock/closure/credential expiry;
- modifiche concorrenti di PractitionerService, ProfessionalCredential, AvailabilityTemplate/Exception, ClosureDay, ScheduleBlock, Appointment e Room con protocollo lock comune;
- cancellazione/check-in/no-show ai confini 24h/10m/15m, senza assumere una finestra early check-in non approvata;
- mezzanotte, fine mese, fine anno, DST gap/fold Europe/Rome e occupancy oltre mezzanotte con lock su tutte le date locali;
- revoca role/relationship mentre list/detail/download è in corso;
- FASE 8: primo invito Patient crea un link PENDING, re-invitation riusa quel link, activation lo rende ACTIVE, revoca preserva lo storico/revoca sessioni e nuova attivazione crea un nuovo link;
- FASE 8: race su PatientAccountLink, al massimo un link PENDING/ACTIVE per Patient e un ACTIVE per User;
- evidence FASE 8: `test_patient_portal.py` verifica lifecycle storico,
  re-invitation, redemption concorrente, vincoli PostgreSQL diretti, link
  revocato, IDOR Patient A/B, ETag concorrente, audit rollback,
  IdentityDelivery post-commit/reissue e booking concorrente own-only;
  `frontend_patient_portal.test.mjs` verifica profilo/ETag e assenza del
  selettore Patient dal booking portale;
- FASE 9: `test_encounters.py` verifica check-in atomico e rollback audit,
  unicità/race Encounter, PRE_VISIT/ACTIVE_CARE/FOLLOW_UP, accesso Doctor/Nurse,
  check-in contro cancel/no-show, le race start/complete/error, unione/expiry
  delle capability e revoca manuale LONGITUDINAL con optimistic concurrency;
- FASE 10: `test_clinical_record.py` verifica typed value DB, tri-state Allergy,
  append-only correction provenance, entered-in-error con rollback audit,
  task scope Nurse, Patient deny e correzione concorrente a vincitore unico;
- FASE 11: `test_reports_documents.py` verifica lifecycle Report, ETag e race,
  immutabilità DB delle versioni finalizzate, amendment/provenance append-only,
  Patient binding/IDOR, kind policy, storage privato, formato/limite, hash,
  compensation e quarantine dopo tamper. `frontend_reports.test.mjs` verifica
  ETag/reload senza persistenza browser del contenuto clinico; la revision 0010
  è attraversata 0009→0010→0009→0010 sul PostgreSQL test protetto.
- FASE 12: `test_audit_outbox_notifications.py` verifica query AuditEvent
  explicit-column oltre 100 record, export deterministico limitato a 1000 con
  manifest SHA-256, un solo audit della consultazione, scope Auditor/SysAdmin e
  allowlist metadata applicativa+DB. Verifica inoltre cinque soli eventi
  prodotto, rollback business/outbox, replay idempotente, crash tra insert e
  acknowledgement, due worker con `SKIP LOCKED`, lease/retry, dead-letter al
  decimo tentativo, poison isolation, ordering aggregate, grant runtime e IDOR
  inbox. `frontend_audit_notifications.test.mjs` verifica filtri/export e ETag
  della transizione unread→read; la revision 0011 è attraversata
  0010→0011→0010→0011 sul solo PostgreSQL test protetto.
- FASE 13: `test_privacy_core.py` verifica informative versionate con una sola
  versione pubblicata, immutabilità DB, consenso grant/withdraw/correct
  append-only, binding Patient server-side, cross-patient deny, access-log con
  soli timestamp/evento/ruolo e rifiuto di metadata Audit contenenti PHI o
  secret. `frontend_privacy.test.mjs` verifica che le etichette accessibili non
  renderizzino identificatori interni o correlation data; la migration è
  attraversata 0011→0012→0011→head sul solo PostgreSQL test protetto.
- FASE 14: `test_api_maturity.py` costruisce l'inventario reale dei router,
  rifiuta duplicati e operation non anonime senza dipendenza auth, confronta
  OpenAPI con l'artifact versionato, verifica envelope per 404/405/422/500,
  request ID generato/allowlisted/auditato e default 25/max100. Una lista User
  con 106 record dimostra total, next/previous e assenza di gap/duplicati tra
  pagina 1 e 2; i test dominio esistenti restano la matrice ETag/IDOR/limiti.
- FASE 15: `test_lifecycle.py` verifica transizioni autorizzate con If-Match,
  archive/restore Patient, impossibilità di aggiornare o prenotare con master
  non attivi, conservazione di Appointment/AppointmentHistory/AuditEvent e race
  reali Service/Practitioner-vs-booking sul PostgreSQL test protetto. Le suite
  esistenti verificano inoltre che ReportVersion, Provenance, Outbox e Document
  non siano raggiunti da cascade distruttivi. Il self-audit copre inoltre il
  rifiuto di nuovi AvailabilityException/ScheduleBlock quando Service,
  Practitioner, Location o Room sono già inattivi.
- FASE 16: `test_backup_restore.py` usa `pg_dump`/`pg_restore` 17 contro il solo
  PostgreSQL test protetto, ripristina in un database nuovo `salus_restore_*` e
  una root documenti temporanea, confronta head Alembic, conteggi, relazioni,
  metadata e SHA-256/bytes, verifica la revoca del materiale Identity live e
  distrugge il clone. I test negativi coprono dump/restore incompleti, manifest
  o documenti alterati/mancanti, metadata incompatibili, target esistenti e
  cleanup che non tocca artefatti preesistenti.
- FASE 17: `test_deployment.py` verifica image sharing API/worker/migration,
  Python pin, utente non-root, filesystem read-only, capability drop, secret
  scope, rete PostgreSQL privata, migration one-shot e volume documenti privato.
  Lo smoke Compose usa un project e un `salus_test_<suffix>` isolati e verifica
  fresh migration, health/readiness, frontend/API, worker e persistenza al
  restart prima del cleanup `down -v` del solo project di prova.
- FASE 18: `test_security_hardening.py` verifica blocklist senza modifica dei
  code point/whitespace, activation/reset fail-closed, peer diretto, proxy
  fidato, spoof non fidato, catene multiple/malformate, configurazione CIDR e
  matrice header dei quattro ambienti. Le suite Identity rieseguono soglia,
  reset, confine finestra, client distinti e concorrenza sul PostgreSQL test;
  `test_reports_documents.py`, i test Origin/CSRF e lo smoke Docker coprono
  download no-store, traversal/tamper/ownership e CSP frontend reale.
  `uv pip compile` no-drift, `pip check` e `pip-audit` sul lock completo sono
  parte del checkpoint; l'aggiornamento mirato porta FastAPI 0.133.1,
  Starlette 1.3.1 e pytest 9.0.3 senza cambiare le altre dipendenze dirette.
- FASE 19: `test_observability.py` cattura/parsa i log JSON, verifica request ID
  e route template senza UUID, correlation Outbox/worker, outcome/duration,
  failure redatta, metriche HTTP/pool/outbox/worker, 503 metrics con DB failure,
  exporter worker arrestabile e blocco `/metrics` sul proxy pubblico. Il test
  cardinalità forza un raw UUID path e dimostra la conversione a `unmatched`.
- direct-object Patient/Encounter/Report/Document assente e invisibile con risposta 404 indistinguibile; 403 solo su capability/azione nota;
- failure dopo mutation prima di audit e dopo outbox insert prima del commit;
- worker crash dopo Notification insert;
- ResourceOccupancy trigger/reconciliation, drift detection e rollback owner/projection;
- Report FINAL checksum invariato, amendment nuova versione, invalidazione senza body fittizio e download Patient non corrente;
- document kind ADMINISTRATIVE/CLINICAL, stato iniziale canonico `PENDING_UPLOAD`, transizione AVAILABLE, spoof MIME, oversize, traversal, missing/corrupt bytes;
- migration/import field mapping/remediation, occupancy state, count reconciliation e V1 hash immutato.

## Evidenze

### F30 single-role

- `test_identity_schema.py`: periodi storici ripetuti dello stesso Role, unique
  one-current e race PostgreSQL multi-connection con un solo vincitore;
- `test_single_role_migration.py`: schema RC1-like senza role, PATIENT+Staff,
  SYSADMIN+Staff e PatientAccountLink incompatibile bloccati senza scelta;
  assignment singola/scaduta preservata, Session revocata e downgrade popolato
  `FORWARD_FIX_ONLY`;
- `test_identity_api.py`: sette Role nei tre contesti, mismatch generico, nessun
  selector/lista e timeout/session security invariati;
- `test_authorization.py`: storia non corrente non autorizzante, reassignment con
  nuova riga, revoca Session, audit atomico, rollback audit e due command concorrenti;
- `test_patient_portal.py` e `test_organization.py`: collisione Patient con
  PATIENT/Staff/SYSADMIN, redemption race e provisioning Staff/reissue post-commit;
- `frontend_identity.test.mjs`: tre entry route, contesto fisso, ruolo passivo e
  assenza di picker/switch/persistenza browser.
- `test_f30_transaction_guard.py`: interleaving reale authorization→cambio
  autorevole→command; scadenze Session/UserRole, confini half-open, scope
  Organization/Location, capability, current, revoca e sospensione fail-closed.

### F31 frontend redesign core

- `frontend_ui_core.test.mjs`: deep link e parametri route, landing derivato dal
  solo ruolo server, catalogo route F31, retry booking con Idempotency-Key stabile,
  token e fondazioni accessibilità senza effetti visuali vietati;
- tutte le suite `frontend_*.test.mjs` restano verdi e verificano sessione in
  memoria, contesti login, ETag, controller Reception/Patient, report, privacy,
  notifiche e assenza di role switching;
- browser smoke su AuthShell e route context a 390×844, 768×1024 e 1440×900,
  con `scrollWidth == innerWidth`; le pagine autenticate usano mock locali solo
  per validazione visuale, senza scrivere database;
- F33 mantiene il gate completo WCAG/assistive technology/visual regression.

CI conserva JUnit, coverage, OpenAPI diff, migration logs, browser screenshot/video solo sintetici, axe report, load report, backup manifest e checksums. Un test saltato richiede reason e non soddisfa il gate. Target coverage numerico non sostituisce la copertura delle invarianti; baseline: ≥85% branch sui moduli domain/application e 100% delle transizioni/invarianti Core elencate.
