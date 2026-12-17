# Operations e recovery

## Runtime

Processi separati ma stesso deployable codebase: API ASGI e worker outbox. PostgreSQL e document volume sono servizi persistenti. Runtime supportato: Python 3.12.x, PostgreSQL 17.x con `btree_gist`, SQLAlchemy 2.0.x, psycopg 3.x, Alembic compatibile e FastAPI/Pydantic compatibili con V1/Python 3.12. Major/minor sono congelati; patch esatte validate sono registrate nella release evidence. Configurazione per ambiente è validata e fail-fast. Migration è job esplicito prima dell'API, non eseguita da ogni replica.

`APP_ENV` e `DATABASE_URL` sono obbligatorie e senza default; `APP_ENV` ammette solo `development`, `test`, `demo`, `production_like`, mentre la DSN usa esclusivamente `postgresql+psycopg`. `ORGANIZATION_TIMEZONE` ha default Core `Europe/Rome`. Process environment prevale su `.env`; `production_like` usa soltanto process environment/secret injection. La configurazione invalida fallisce prima di Engine/server e non espone DSN o password. Dettagli e test guard sono congelati in [ADR-019](adr/ADR-019-runtime-configuration-and-test-database-safety.md).

Naming di progetto: `salus_dev`, `salus_test` o `salus_test_<suffix>`, `salus_demo`, `salus_production_like`. Un test DB mutativo parte soltanto con `APP_ENV=test`, `SALUS_TEST_DATABASE=1` esatto, DSN PostgreSQL/psycopg e dbname conforme a `^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$`; altrimenti rifiuta prima della creazione di qualsiasi Engine e quindi prima di migration o fixture.

Da FASE 2 `TRUSTED_ORIGINS` è obbligatoriamente interpretata come allowlist esatta. Development/test usano cookie `salus_session` non-Secure soltanto nel contesto locale; demo/production_like usano `__Host-salus_session` Secure. Il sink IdentityDelivery locale è consentito solo in development/demo, con root esplicito fuori dal repository e directory privata per avvio (`0700` POSIX; ACL utente corrente+Administrators tramite `os.mkdir(..., 0o700)` su Windows/Python 3.12.13); production_like fallisce in sicurezza senza adapter production-capable. Nessun raw token attraversa logger, URL o endpoint di lettura.

`AUDIT_IP_HMAC_KEY` e `AUTH_THROTTLE_HMAC_KEY` sono secret obbligatori distinti da 32 byte (64 hex). La rotazione sostituisce il secret e richiede restart/redeploy: i nuovi digest cambiano, i bucket throttle precedenti non vengono correlati e gli AuditEvent storici non vengono riscritti. Non esiste rotazione online multi-key in FASE 2.

Da FASE 18 `TRUSTED_PROXIES` è una lista CIDR esplicita, vuota per default; dal Lotto 3 accetta anche voci `dns:<servizio>` risolte con TTL breve (ADR-039 §4).
Uvicorn non interpreta proxy header: il middleware usa il peer ASGI finché
questo non appartiene a una rete fidata, quindi attraversa `X-Forwarded-For`
da destra e sceglie il primo hop non fidato. Catene vuote o malformate ricadono
sul peer. Questo unico indirizzo canonico alimenta sia throttle Identity sia la
pseudonimizzazione Audit; nessun `Forwarded`/`X-Forwarded-For` client è fidato
implicitamente. Le righe throttle scadute da oltre un giorno vengono eliminate
opportunisticamente durante un failure login, senza cambiare il budget Core di
5 failure in 15 minuti e senza impostare automaticamente `User.LOCKED`.

Lotto 3 ([ADR-039](adr/ADR-039-authentication-throttle-and-trusted-proxy.md)):

- nginx sovrascrive `X-Forwarded-For` con `$remote_addr` e rimuove `X-Real-IP` e `Forwarded`;
- `TRUSTED_PROXIES` deve identificare solo nginx: per default `dns:frontend`, risolto dal backend con TTL breve; in alternativa l'indirizzo fisso di nginx, se fissato con un override; `0.0.0.0/0`, `::/0`, i prefissi IPv4 sotto `/8`, quelli IPv6 sotto `/32` e le voci IPv4-mapped vengono rifiutati all'avvio;
- più righe `X-Forwarded-For` ricadono sul peer; IPv6 nativo è supportato;
- `POST /api/v2/auth/login` ha in nginx un limite complementare per client (30 al minuto, burst 20) con lo stesso corpo `429 RATE_LIMITED` dell'API;
- l'indirizzo esatto di nginx è affidabile solo se fissato: `compose.v2.yml` non fissa subnet né `ipv4_address`, va aggiunto un override di deployment;
- con Docker Desktop tutti i client dell'host appaiono come gateway della rete `edge`: localmente throttle e limite nginx valgono, di fatto, per identificativo e globalmente; non è una protezione multiutente.

Gli header Core sono CSP, `X-Content-Type-Options`, `Referrer-Policy`, frame
protection e `Cache-Control: no-store` per API/documenti e SPA. La CSP SPA usa
solo asset/moduli self-hosted e non ammette `unsafe-inline`/`unsafe-eval`.
`Strict-Transport-Security` è assente su HTTP development/test/demo ed è
emesso soltanto sul percorso HTTPS production-like; la terminazione TLS resta
responsabilità dell'edge autorizzato.

## Infrastruttura developer FASE 1

`compose.platform.yml` usa esclusivamente `postgres:17.11` e fornisce due
istanze isolate: `salus_dev` sulla porta host 5432 e `salus_test` sulla 5433,
con volumi distinti. Non è la containerizzazione applicativa della FASE 17.
Il `POSTGRES_USER` locale è il ruolo bootstrap/admin creato superuser
dall'immagine ufficiale; coincide con il migration owner soltanto per questa
infrastruttura dev/test e non è il modello definitivo `production_like`. Un
ruolo runtime separato riceve connect, schema usage e DML applicativo, senza
superuser, `CREATEDB`, `CREATEROLE`, `REPLICATION` o `BYPASSRLS`.
`btree_gist` è disponibile ma non installato: la migration proprietaria della
FASE 6 userà un ruolo owner con privilegio `CREATE EXTENSION`.

I valori locali risiedono in `.env` ignorato. `.env.example` contiene soltanto
placeholder sintetici. Le migration test richiedono inoltre il guard ADR-019;
le verifiche amministrative usano `docker compose exec ... psql`, senza rendere
`psql` host-side un prerequisito Windows.

L'API riceve in `DATABASE_URL` le credenziali runtime. Il comando Alembic viene
eseguito come job separato sovrascrivendo `DATABASE_URL` nel process environment
con la DSN owner/migration; tale DSN non viene incorporata in `alembic.ini`.

I default privilege possono concedere DML alle normali tabelle applicative. Al
termine di ogni esecuzione Alembic, un enforcement versionato revoca invece
`INSERT`, `UPDATE`, `DELETE` e `TRUNCATE` su `alembic_version` da ogni grantee
non-owner, preservando soltanto `SELECT` per il runtime. Questo vale sia su
fresh setup sia sui volumi esistenti e non dipende dalla riesecuzione di
`docker-entrypoint-initdb.d`.

## Health e readiness

- `/health`: processo/event loop vivo, nessuna dipendenza; 200 rapido.
- `/ready` rappresenta le capability installate nella release corrente. Da FASE 1 verifica configurazione backend valida, PostgreSQL raggiungibile e Alembic head esatto. Il probe usa una connessione Psycopg dedicata, fuori dal pool applicativo: connection establishment e singola query hanno ciascuno timeout di 3 secondi; la richiesta completa resta quindi bounded entro un margine operativo di circa 6 secondi. Da FASE 11 aggiunge storage disponibile e probe non clinica leggibile/scrivibile. Da FASE 12 verifica che le relazioni OutboxEvent/Notification installate siano raggiungibili; una coda vuota è healthy e retry/dead-letter sono metriche/alert, non un falso errore di dipendenza. Capability non ancora implementate non sono anticipate.
- backlog outbox oltre 5 minuti segnala degraded metric/alert quando il worker è installato; diventa not-ready solo secondo la health policy della release, evitando restart storm.

Endpoint non espongono DSN, path, versioni vulnerabili o stack. Build info autenticato/operativo include commit e migration head.

## Deployment Docker Core (FASE 17)

`compose.v2.yml` realizza il deployment shape Core con frontend reverse proxy,
API, worker Outbox, migration one-shot e PostgreSQL `17.11`. API, worker e
migration usano la stessa immagine `python:3.12.13-slim-bookworm`, installata dal
lock completo e avviata come UID/GID `10001`; il filesystem applicativo è
read-only, le capability sono rimosse e non sono montati sorgenti o Docker
socket. PostgreSQL non pubblica porte host e risiede nella sola rete backend
interna. Il volume documenti è montato soltanto sull'API in
`/var/lib/salus/documents`, fuori dal web root, con ownership del runtime.

I segreti Compose sono file host non versionati: password bootstrap/runtime,
DSN owner e runtime e chiavi HMAC separate. Il bootstrap role dell'immagine
PostgreSQL è un admin locale; migration usa la DSN owner e web/worker usano il
ruolo runtime non elevato. Questo esempio non attribuisce al bootstrap role la
policy production-like definitiva. `scripts/docker-entrypoint.sh` importa i
soli secret necessari al processo e fallisce se file e valore sono entrambi
presenti, il file non è leggibile o è vuoto.

Lo stack isolato di verifica usa `APP_ENV=test`, `SALUS_TEST_DATABASE=1` e un
database `salus_test_<suffix>` su volumi effimeri dedicati. Lo smoke verifica
migration head, frontend, `/health`, `/ready`, worker avviato, restart e
persistenza DB/storage; non usa `salus_dev` e distrugge esclusivamente il proprio
project/volume Compose. Prima di FASE 20 non esistono credenziali/demo data con
cui dichiarare uno smoke login di prodotto.

Da FASE 20 il comando canonico demo è
`python scripts/generate_v2_demo.py --seed <integer> --reference-time <ISO-8601-aware>`.
La configurazione deve essere `APP_ENV=demo`, il database deve chiamarsi
esattamente `salus_demo` e `DOCUMENT_STORAGE_ROOT` deve indicare storage privato;
il comando applica il guard prima di creare l'Engine. In test accetta soltanto
un database autorizzato da ADR-019. Il loader non esegue reset generici o
`TRUNCATE`: stesso seed/reference time riconcilia e non duplica, mentre contenuto
preesistente incompatibile causa errore. Password e contenuti sono esclusivamente
dimostrativi e non costituiscono credenziali production-like.

### Fresh-clone runbook Core

Questa è la procedura canonica per verificare un clone che contiene soltanto
file Git-tracked. Richiede Docker Desktop/Engine con Compose, Git e le porte
frontend scelte libere; non richiede Python, Node, PostgreSQL o `psql`
installati sull'host. Tutti i secret usati qui sono sintetici, risiedono in una
directory temporanea esterna al clone e vengono eliminati insieme allo stack.

1. Clonare il repository in una directory temporanea nuova e posizionarsi sul
   commit da validare. Non copiare `.env`, virtual environment, cache, database,
   storage o volumi da un checkout precedente.
2. Creare fuori dal clone sei file privati non vuoti: password bootstrap,
   password runtime, DSN migration, DSN runtime, chiave HMAC audit e chiave
   HMAC throttle. Le DSN puntano al servizio Compose `postgres:5432`; database,
   utente owner e utente runtime devono coincidere con le variabili Compose.
   Per la verifica demo usare `salus_demo`, per esempio:

   ```text
   postgresql+psycopg://salus_owner:<bootstrap-secret>@postgres:5432/salus_demo
   postgresql+psycopg://salus_app:<runtime-secret>@postgres:5432/salus_demo
   ```

   Le due chiavi HMAC devono essere diverse e contenere 64 caratteri
   esadecimali. Non inserire questi valori in file versionati o nell'immagine.
3. Esportare nel solo processo shell le variabili seguenti, sostituendo i path
   assoluti ai file appena creati e scegliendo una porta host libera:

   ```text
   SALUS_APP_ENV=demo
   SALUS_IMAGE_TAG=fresh-clone
   SALUS_FRONTEND_PORT=8080
   SALUS_DATABASE_NAME=salus_demo
   SALUS_POSTGRES_USER=salus_owner
   SALUS_RUNTIME_USER=salus_app
   SALUS_POSTGRES_PASSWORD_FILE=<private>/postgres_password
   SALUS_RUNTIME_PASSWORD_FILE=<private>/runtime_password
   SALUS_MIGRATION_DATABASE_URL_FILE=<private>/migration_database_url
   SALUS_RUNTIME_DATABASE_URL_FILE=<private>/runtime_database_url
   SALUS_AUDIT_HMAC_KEY_FILE=<private>/audit_hmac_key
   SALUS_THROTTLE_HMAC_KEY_FILE=<private>/throttle_hmac_key
   SALUS_TRUSTED_ORIGINS=http://127.0.0.1:8080
   SALUS_TRUSTED_PROXIES=dns:frontend
   ```

   Nota Lotto 3 (ADR-039): `dns:frontend` fa risolvere al backend l'indirizzo del servizio nginx `frontend`, con TTL di 10 s e senza intervalli. Segue così la ricreazione dei container e fallisce in modo chiuso se il nome non si risolve. In passato l'esempio era `172.16.0.0/12`, che fidava tutti i container nell'intervallo: da non usare.

4. Validare e costruire senza cache, quindi avviare lo stack con un project
   name univoco (qui `salus-fresh`):

   ```text
   docker compose -p salus-fresh -f compose.v2.yml config
   docker compose -p salus-fresh -f compose.v2.yml build --no-cache
   docker compose -p salus-fresh -f compose.v2.yml up -d
   docker compose -p salus-fresh -f compose.v2.yml ps
   ```

   `migrate` deve terminare con exit code zero; `postgres` e `web` devono
   risultare healthy, mentre `worker` e `frontend` devono essere running.
5. Caricare il dataset sintetico dall'immagine appena costruita. Il Dockerfile
   include gli script operativi versionati; non viene montato il checkout:

   ```text
   docker compose -p salus-fresh -f compose.v2.yml run --rm web \
     python scripts/generate_v2_demo.py \
     --seed 20260916 --reference-time 2026-09-16T09:30:00+00:00
   ```

6. Verificare frontend, `GET /health` e `GET /ready` dalla porta pubblica.
   Verificare `/metrics` internamente su API e worker con `docker compose exec`,
   mentre la stessa route tramite frontend deve restituire 404. Eseguire quindi
   uno smoke con sessione reale sul dataset demo: login, lettura rappresentativa
   e almeno un workflow booking/clinico-referto consentito. La password demo è
   dichiarata nel generatore e non è una credenziale production-like.
7. Il fast gate locale replica `.github/workflows/v2-fast.yml`. Questa parte
   richiede inoltre `uv`, Python 3.12 e Node 24. Per non dipendere né interferire
   con PostgreSQL già presenti, `compose.platform.yml` accetta
   `SALUS_TEST_POSTGRES_PORT` (default 5433): impostare per esempio 55433,
   definire credenziali sintetiche `SALUS_TEST_POSTGRES_*` e
   `SALUS_TEST_RUNTIME_*`. Compose interpola l'intero file anche quando viene
   selezionato un singolo servizio: definire quindi anche i quattro valori
   `SALUS_DEV_POSTGRES_*` e `SALUS_DEV_RUNTIME_*` con placeholder sintetici,
   senza avviare `postgres-dev`. Avviare poi soltanto il servizio isolato:

   ```text
   docker compose -p salus-fresh-ci -f compose.platform.yml --profile test \
     up -d postgres-test
   uv venv --python 3.12.13 .venv-fresh
   uv pip sync --python .venv-fresh requirements.txt
   uv pip check --python .venv-fresh
   ```

   Esportare `APP_ENV=test`, `SALUS_TEST_DATABASE=1`, la DSN owner verso
   `salus_test` sulla porta scelta, `SALUS_TEST_RUNTIME_DATABASE_URL` per il
   ruolo runtime, le due chiavi HMAC test distinte e un
   `DOCUMENT_STORAGE_ROOT` temporaneo. Eseguire poi, con l'interprete appena
   creato, `pytest tests_v2 -q`, compileall, validation workflow, repository
   safety, export OpenAPI con controllo no-drift e safe runner V1 con
   `--allow-missing-protected-db`. Con Node eseguire le suite `tests/*.test.js`
   e `tests_v2/frontend_*.test.mjs`; rigenerare il lock verso un file temporaneo
   e confrontarlo con quello versionato; eseguire infine `pip-audit` tramite la
   versione `uvx` fissata nel workflow. I comandi e le versioni autorevoli sono
   quelli in `.github/workflows/v2-fast.yml`; non si risolve nuovamente il lock.
   Se una policy applicativa Windows impedisce il caricamento di moduli standard
   dell'interprete gestito (per esempio `_sqlite3`), non disabilitare la policy:
   eseguire il medesimo job in un runner/container Linux Python 3.12.13 con il
   checkout read-only, come avviene nella CI canonica, e registrare la deviazione
   ambientale nell'evidence.
8. Al termine distruggere esclusivamente il project fresh-clone e i relativi
   volumi, poi eliminare clone e directory secret temporanei:

   ```text
   docker compose -p salus-fresh -f compose.v2.yml down -v --remove-orphans
   docker compose -p salus-fresh-ci -f compose.platform.yml --profile test \
     down -v --remove-orphans
   ```

L'inizializzazione non dipende da immagini applicative, network, volumi, ruoli
DB, path utente o configurazione non versionati preesistenti. Un comando non
presente in questa procedura che risulti necessario è un difetto di
riproducibilità, non un workaround ammesso.

L'import F21 non opera mai in-place: l'operatore crea una copia V1 esterna,
registra SHA-256, prepara un database PostgreSQL dedicato con nome
`salus_test_migration_<suffix>`, applica Alembic head e invoca
`scripts/migrate_v1_to_v2.py`. Il tool verifica guard, copia/hash/schema/mapping
prima del load atomico e produce reconciliation JSON/Markdown minimizzata.
Creazione e drop del database sono responsabilità esplicite del runbook; non
sono automatizzati dal tool per evitare selezioni distruttive implicite.

Da FASE 22 i comandi riproducibili sono codificati nei workflow GitHub Actions:
fast PR, heavy schedulato/manuale e release evidence. Il runtime lock viene
sincronizzato, mai risolto in-place; il no-drift compila su una copia temporanea
del lock esistente.
Il servizio CI PostgreSQL crea un bootstrap owner effimero e provisiona un
runtime non privilegiato tramite lo stesso init script developer. Credenziali
CI sono sintetiche ed effimere, non secret di deploy. Cache uv è keyed soltanto
sul lock e non contiene database, documenti o materiale clinico.

## Logging e metriche

Log JSON con timestamp, level, request ID, route template, status, latency, actor/role public reference minimizzata e error code. Vietati request/response body, token, cookie, codice fiscale, report/observation text e storage path. Metriche e alert sono in [performance-plan.md](performance-plan.md). Audit è separato dai log operativi.

Da FASE 19 i processi API/worker scrivono JSON su stdout con contratto di campi
allowlisted. Gli access log raw di Uvicorn e Nginx sono disabilitati perché la
URL concreta può contenere UUID sensibili. L'API registra metodo, route template,
status, durata e request ID; il worker registra claim, attempt, retry, success o
dead-letter usando soltanto public event ID, categoria evento/errore e request
ID. Non vengono registrati query string, body, e-mail, cookie o payload Outbox.
Retention/trasporto sono policy del collector di deployment e non impongono una
piattaforma proprietaria nel Core.

Le metriche Prometheus-text usano esclusivamente label bounded: metodo, route
template, status, cinque event type e outcome finiti. Sono disponibili count,
errori e histogram HTTP; pool size/checked-out/overflow; conteggi persistenti,
retry pending e oldest-age Outbox; attempt outcome e processing duration del
worker. Public/resource UUID, e-mail e raw URL non sono label. L'endpoint API
`/metrics` e l'exporter worker `:9100/metrics` sono esposti soltanto sulla rete
Docker backend interna; Nginx rifiuta `/metrics` con 404 e nessuna porta worker
è pubblicata. Un errore DB rende metrics 503 ma non cambia `/health`; `/ready`
continua a rappresentare le dipendenze. Il tracing distribuito non è Core.

## Backup

Backup giornaliero Core con RPO 24h: dump/snapshot PostgreSQL consistente, document bytes snapshot e manifest checksum con backup ID comune; cifrato e access-controlled. Retention minima demo 7 giornalieri + 4 settimanali, soggetta a policy approvata. Job verifica checksum e segnala mancato backup. RTO demo 2 ore. Un restore con metadata PostgreSQL ma bytes mancanti o hash non verificati è `RESTORE FAILED`.

FASE 16 implementa il comando canonico seguente, eseguito con configurazione
owner/migration esplicita e `DOCUMENT_STORAGE_ROOT` della stessa installazione:

```text
python scripts/backup_v2.py --destination <directory-nuova-fuori-repository>
python scripts/verify_backup_v2.py --backup <directory-backup>
```

Il backup usa `pg_export_snapshot()` e `pg_dump --format=custom --snapshot` in
una transaction `REPEATABLE READ, READ ONLY`, quindi registra head Alembic,
timestamp UTC, build ID, conteggi rappresentativi, metadata dei documenti,
dump, bytes e SHA-256 in un manifest con checksum proprio. La destinazione deve
essere nuova, privata, esterna al repository e collocata dall'operatore su
storage cifrato e access-controlled: il tool non implementa cifratura. Password,
DSN, `.env`, chiavi HMAC e token non sono contenuti nel manifest né stampati.
Un errore rimuove soltanto la directory creata dalla singola invocazione; una
destinazione preesistente non viene modificata.

## Restore drill e incidenti

Mensile in staging temporaneo: restore, manifest verify, session/token revoke, migrations/readiness, authorization/document/booking smoke e tempi registrati. Incident runbook: classify, contain, preserve evidence minimizzata, rotate/revoke, recover, validate, communicate, postmortem. Solo operatori autorizzati usano ruoli DB elevati; accesso break-glass è time-bound, motivato e auditable.

Il drill FASE 16 usa esclusivamente un database nuovo con nome
`salus_restore_<suffix>` e una directory documenti nuova, entrambi separati
dall'ambiente sorgente:

```text
SALUS_RESTORE_DATABASE=1 python scripts/restore_v2.py \
  --backup <directory-backup> \
  --target-database salus_restore_<suffix> \
  --document-destination <directory-nuova-fuori-repository>
```

Il comando rifiuta acknowledgement diverso da `1`, nomi/destinazioni non sicuri
e target esistenti. Prima di `pg_restore --exit-on-error` verifica manifest,
head e tutti gli hash; dopo il restore confronta revision, conteggi, metadata,
relazioni Report/ReportVersion/DocumentLink e rilegge ogni byte tramite lo
storage adapter. Sul clone ripristinato revoca sessioni e token Identity ancora
emessi. In caso di failure elimina soltanto database e directory creati dalla
propria invocazione. Il test operativo distrugge il target isolato dopo gli
smoke read. Queste procedure non costituiscono PITR, HA o replica e non ne
dichiarano l'implementazione.

Lotto 4 ([ADR-041](adr/ADR-041-database-integrity-privacy-document-security-lotto4.md)): dump e restore usano
`--no-privileges`, quindi il clone ripristinato non concede nulla al ruolo runtime e l'applicazione fallisce in modo
chiuso. Dopo il restore verificato, il proprietario applica il modello canonico dei privilegi:

```text
SALUS_APPLY_RUNTIME_PRIVILEGES=1 python scripts/apply_runtime_privileges_v2.py \n  --target-database salus_restore_<suffix> --runtime-role <ruolo-runtime>
```

Lo script revoca tutto e concede esattamente `RUNTIME_TABLE_PRIVILEGES`, colonne di `audit_events` incluse. Non ricrea
i default privileges: tabelle create in seguito restano senza privilegi runtime fino a una migrazione. La directory dei
documenti deve essere privata (0700). Drill verificato nel progetto sacrificabile `salus-v5-destructive-l4`.

## Manutenzione

Job idempotenti: session/token expiry, relationship expiry materialization, outbox, notification archive logico, document integrity e DB analyze. Nessun purge automatico di AuditEvent/Outbox/Notification o dati clinici è Core. Ogni job ha lock singola istanza o partitioning sicuro, timeout, retry e metriche. `seed.py` V1 non è un'operazione V2.

Il worker F12 è un processo separato (`python -m app.v2.notifications.worker`,
con `--once` per job/smoke). Usa batch da 25, lease di 30 secondi e backoff
esponenziale con jitter deterministico e limite di un'ora. Logga soltanto public
event ID, tipo, tentativo, risultato e categoria di errore: mai payload o body.

## Conservazione dei token operativi (C08, OT-01)

`python -m app.v2.operations.retention` rimuove i token operativi oltre i 30 giorni. Richiede il proprietario dello schema: il ruolo dell'applicazione non ha `DELETE` su queste tabelle ed è rifiutato. Con Compose si usa il servizio delle migrazioni, che ha già quella credenziale. `COMPOSE` indica qui sotto il comando abituale dell'installazione, con i suoi `--env-file`, `-p` e `-f`.

1. **Verifica.** Backup recente e integro; nome del database confermato.
2. **Simulazione (predefinita).** `COMPOSE run --rm migrate python -m app.v2.operations.retention --target-database NOME`: stampa i soli conteggi, per stato, e non modifica nulla.
3. **Autorizzazione.** Chi gestisce il servizio approva il conteggio. La prima esecuzione su un ambiente condiviso va autorizzata a parte.
4. **Esecuzione.** `COMPOSE run --rm -e SALUS_RETENTION_CONFIRM=NOME migrate python -m app.v2.operations.retention --target-database NOME --apply`. La conferma si scrive ogni volta nel comando, mai in un file Compose o di ambiente. Opzioni: `--batch-size` (500, massimo 5000), `--max-batches` (200), `--pause-ms`, `--grace-minutes` (60), `--rows`. Il margine copre la differenza tra l'orologio del database e quello dell'applicazione: non va ridotto sotto di essa.
5. **Controllo.** Esito e conteggi finali; una nuova simulazione deve dare zero, salvo righe in uso. Il comando non lascia tracce nel database: la riga finale va conservata nel registro delle attività.

| Codice | Esito | Azione |
|---|---|---|
| 0 | completato | nessuna |
| 1 | errore | leggere la categoria; i lotti già confermati restano |
| 2 | rifiutato (ambiente, nome, ruolo) | correggere la richiesta |
| 3 | un'altra esecuzione è in corso | attendere |
| 4 | incompleto (interruzione o limite di lotti) | ripetere: riprende da dove è arrivato |

- Ogni lotto è una transazione breve. Una riga tenuta da una richiesta in corso è saltata, mai attesa. Una sola esecuzione per volta per database.
- L'uscita contiene solo conteggi, durata ed esito.
- **Limite delle conferme.** Il nome ripetuto protegge da un errore di battitura, non dalla scelta dell'ambiente sbagliato: per quello serve l'autorizzazione del passo 3.
- **`--rows idempotency-records`** va autorizzato a parte. Rimuove le chiavi cliniche semplici (senza prefisso `op_`) dopo 24 ore: se un client ripetesse la stessa richiesta più tardi, il server la registrerebbe di nuovo. L'interfaccia Salus usa solo token `op_`, che non hanno questo limite.
- **Downgrade.** La migrazione dei token rifiuta di tornare indietro finché resta una riga. Il processo rimuove solo quelle scadute: non è un modo per forzare un downgrade.
- **Limite di emissione.** `SALUS_OPERATION_TOKENS_MAX_OPEN` (token ancora utilizzabili) e `SALUS_OPERATION_TOKENS_MAX_PER_HOUR` (emissioni nell'ultima ora), per utente.
  - Nello stack QA `compose.work-test.yml` imposta le soglie iniziali approvate in C08.1: **50** e **300**. In `compose.v2.yml` restano vuote, cioè nessun limite: le soglie di produzione non sono decise.
  - Il conteggio è nel database condiviso e le soglie vengono dallo stesso file per ogni istanza: vanno cambiate lì, mai su una sola istanza.
  - Una soglia raggiunta ferma solo la preparazione di una nuova operazione (`429`). Esecuzione, ripetizione, lettura dell'esito, conferma e annullamento di quelle già emesse non sono limitati. Una soglia troppo bassa blocca le registrazioni cliniche.

### Esecuzione giornaliera (C08.1) — predisposta, NON pianificata

Orario previsto: ogni giorno alle **03:30, Europe/Rome**. La pianificazione e la prima cancellazione su un ambiente condiviso vanno autorizzate a parte.

- **Cosa parte.** `Pulizia_Token_Salus_V5.ps1` avvia il servizio `token-retention` di `compose.retention.yml`, che esegue `app.v2.operations.retention_job` e termina. È un progetto Compose separato: usa la rete esistente ma non la gestisce, quindi non può ricreare reti, volumi o container dell'applicazione. Finché il container è in corso, la rete risulta occupata.
- **Identità.** Il servizio usa la credenziale del proprietario dello schema, già usata dalle migrazioni, e non quella dell'applicazione, che è rifiutata. Nell'installazione Compose quel proprietario è l'utente iniziale di PostgreSQL, quindi anche amministratore del server di database. Non è stato creato alcun ruolo né concesso alcun privilegio. Il proprietario può fare più di quanto serve (lo stesso servizio, avviato a mano con un altro comando, potrebbe cancellare anche altre righe): un ruolo con il solo `DELETE` su `operation_tokens` sarebbe più stretto, ma è un nuovo privilegio da decidere.
- **Controlli, nell'ordine.** Log scrivibile; ambiente uguale a quello dichiarato; database uguale a quello dichiarato; simulazione; poi, solo con `-Apply`, conferma, ruolo, esecuzione unica e cancellazione. I record di idempotenza non sono raggiungibili da questo comando.

```powershell
# simulazione: conta e registra, non cancella
.\Pulizia_Token_Salus_V5.ps1 -LogDirectory C:\SalusLog\retention
# pianificazione, DA ESEGUIRE SOLO DOPO AUTORIZZAZIONE (computer con fuso di Roma)
$azione = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -ExecutionPolicy RemoteSigned -File "PERCORSO\Pulizia_Token_Salus_V5.ps1" -LogDirectory "C:\SalusLog\retention" -Apply'
$orario = New-ScheduledTaskTrigger -Daily -At 03:30
$regole = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName 'Salus - pulizia token operativi' -Action $azione -Trigger $orario -Settings $regole
```

Da sapere prima di attivarla:

- l’immagine usata è quella indicata da `SALUS_IMAGE_TAG`, letto dalla shell o, in sua assenza, dal file di ambiente. Deve essere la stessa dell’applicazione installata e va aggiornata a ogni rilascio; con un’immagine senza il comando non si cancella nulla e resta l’avviso;
- così definita, l'attività parte solo con l'utente collegato e Docker Desktop avviato. L'account Windows che la esegue, diverso da chi usa l'applicazione, va scelto con l'autorizzazione (`-Principal`);
- con `-StartWhenAvailable` un'esecuzione saltata parte appena possibile, anche di giorno;
- il limite di tempo chiude lo script, non il container. È più lungo della durata massima prevista (200 lotti). Se un container resta in corso, la volta successiva l'esito è `INCOMPLETE` per esecuzione già in corso: cercarlo con `docker ps --filter name=retention`.

Su Linux l'equivalente è una riga di cron con `CRON_TZ=Europe/Rome` e `30 3 * * *`; non tutte le versioni di cron leggono `CRON_TZ`, va verificato. I cambi d'ora italiani avvengono tra le 02:00 e le 03:00: le 03:30 esistono una volta sola ogni giorno. Lo script si ferma se il fuso del computer non è quello di Roma.

| Esito nel log | Codice | Significato |
|---|---|---|
| `SUCCESS` | 0 | nulla è rimasto da cancellare; con `"apply": false` è riuscita la sola simulazione e nulla è stato cancellato |
| `INCOMPLETE` | 3, 4 | un'altra esecuzione è in corso, interruzione, limite di lotti o righe in uso: riprende alla prossima |
| `FAILURE` | 1, 2 | errore o rifiuto: serve una verifica |

- **Conferma.** Con lo script la conferma è lo stesso nome passato come database: l'unica scelta vera è `-Apply`, che va autorizzata. Il nome è comunque confrontato con il database collegato.
- **Log.** `token-retention.jsonl` nella cartella indicata, fuori dal progetto: una riga per passo, scritta subito su disco, con soli conteggi. Se il log non è scrivibile non si cancella nulla. La sua conservazione segue quella degli altri log operativi. La cartella va creata con accesso in scrittura al solo account che esegue la pulizia.
- **Avviso all'amministratore tecnico.** Per ogni esito diverso da `SUCCESS`, e quando un'esecuzione precedente non si era conclusa, resta un file in `notices`. Se il container non parte o non arriva in fondo, il file lo scrive lo script. Il codice di uscita diverso da zero è visibile nell'Utilità di pianificazione. **Nessun messaggio viene inviato:** Salus non ha un canale di posta; il recapito va scelto prima di attivare la pianificazione. Un computer spento o un'attività disattivata non producono avvisi: va controllato anche che il log sia di oggi.
- **Interruzione e ripresa.** Una richiesta di arresto conclude il lotto in corso ed esce come `INCOMPLETE`. Dopo un arresto forzato i lotti già confermati restano, il database libera il blocco quando rileva la connessione caduta e l'esecuzione successiva riprende e lo segnala (`unfinished_before`).

## Attese sui lock (C08, Q05)

`LOCK_WAIT_TIMEOUT` ripetuti sulla stessa risorsa indicano una transazione lunga. Vanno cercate le sessioni in attesa in `pg_stat_activity` e `pg_blocking_pids()`. Non si aumenta il limite e non si modifica `lock_timeout` a livello di ruolo o di server.
