# CI plan

## Support matrix

I runner usano Python 3.12.x, PostgreSQL 17.x con `btree_gist`, SQLAlchemy 2.0.x, psycopg 3.x e Alembic compatibile. FastAPI/Pydantic restano su una combinazione compatibile con V1/Python 3.12. FASE 1 produce il lock esatto; CI verifica le versioni e la release conserva evidence delle patch effettive.

`requirements.in` dichiara soltanto le dipendenze dirette approvate;
`requirements.txt` è il lock universale completo generato con `uv pip compile
--universal --python-version 3.12`. CI installa con `uv pip sync` e verifica che
una seconda compilazione conservativa su una copia del lock non produca diff.
Il lock FASE 1 registra Python
3.12.13, image PostgreSQL 17.11,
SQLAlchemy 2.0.36, psycopg 3.3.4, Alembic 1.19.1, FastAPI 0.133.1,
Pydantic 2.10.4, pydantic-settings 2.15.0 e tzdata 2026.3. Node è
24.15.0 e `uv` è 0.11.32. I workflow non eseguono upgrade o risoluzioni
libere.

## Fast PR gate Core

1. checkout pulito e verifica file vietati/segreti/large files;
2. setup Python/Node versioni dichiarate e cache keyed su lock;
3. formatting/lint/type/security static check e `git diff --check`;
4. unit/domain/backend + Node frontend; la regressione backend V1 passa
   esclusivamente da `scripts/run_v1_tests_safely.py`;
5. PostgreSQL ephemeral: Alembic fresh upgrade e migration check, integration, authorization e contract;
6. frontend static checks/test e accessibility smoke pertinente alla slice;
7. OpenAPI generate/diff e migration classification check;
8. dependency/license/vulnerability scan e secret checks;
9. report JUnit/coverage/axe; nessun artifact con dati reali.

Il passo OpenAPI esegue `scripts/export_v2_openapi.py` in una copia di lavoro e
richiede diff vuoto rispetto a `docs/v2/openapi-v2.json`; non risolve di nuovo
le dipendenze. `test_api_maturity.py` aggiunge il gate
inventory/auth/pagination/error/request-ID alla suite contract.

La slice Identity aggiunge al fast gate: benchmark Argon2id con median/p95 e ambiente dichiarato (target <1s, senza autotuning), matrix e-mail/password/login/Origin/CSRF/cookie, concurrency one-time token, audit rollback/grant e verifica che la migration F2 non contenga entità deferred. Secret/log scan cerca raw session/invitation/reset/CSRF token. Le prove Authorization complete restano FASE 3.

## Pipeline main/release e heavy gate

Aggiunge full E2E dei diversi ruoli con account distinti, concurrency/idempotency estese, migration upgrade dalla release precedente, downgrade safe, import dry-run su copia sintetica V1, performance, Docker Compose fresh clone, backup/restore, document integrity e image/dependency scan. Release candidate esegue il carico completo e UAT esterno alla CI. L'SBOM è release evidence, non blocker di ogni PR.

## Gate

Tutti i job obbligatori passano; test skipped/flake ripetuto non è verde. OpenAPI incompatibile, migration non classificata, secret, vulnerability critica senza waiver, authorization/accessibility critical o hash baseline inatteso bloccano. Waiver è time-bound, approvato e linkato al rischio; mai per accesso clinico indebito.

## Sicurezza CI

Permessi workflow minimi, dipendenze action pin a commit, segreti solo environment protetto, nessun fork PR con secret, artifact retention limitata e runner effimero. Prima di creare qualsiasi Engine e quindi prima di migration o fixture, il database test richiede `APP_ENV=test`, `SALUS_TEST_DATABASE=1` esatto, DSN PostgreSQL/psycopg e dbname conforme alla grammatica chiusa `salus_test`/`salus_test_<suffix>`; ogni negative case della matrice configurazione deve rifiutare. Push/deploy non è implicito nella pipeline di test; promozione release richiede approval.

## Implementazione FASE 22

GitHub Actions è il provider canonico. `.github/workflows/v2-fast.yml` esegue
il gate PR/push rapido con job statico/contratti e PostgreSQL integration su
`postgres:17.11`; `.github/workflows/v2-heavy.yml` è schedulato, manuale e su
push `v2` per full regression, backup/restore, migration e build Docker;
`.github/workflows/v2-release-evidence.yml` è manuale/tag e produce soltanto
OpenAPI, SBOM CycloneDX e metadata minimizzati. Le action esterne sono pin a
SHA completi, `permissions` è solo `contents: read`, checkout non conserva
credenziali e non viene usato `pull_request_target` o secret su fork PR.

La regressione V1 in clean clone usa il runner isolato con
`--allow-missing-protected-db`: la modalità è valida solo quando il DB ignorato
è assente e fallisce se il test crea un DB nel repository. In locale, dove il
DB protetto esiste, resta obbligatorio il comando senza tale flag. Il scan
vulnerability usa `uvx --from pip-audit==2.9.0`; il tool CI è pin separato e non
altera il lock runtime. L'SBOM è derivato deterministicamente dal lock e resta
release evidence, non autorità di risoluzione.
