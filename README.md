# Poliambulatorio Salus V5

Gestionale dimostrativo per tesi con sette ruoli, isolamento per organizzazione e sede, backend FastAPI, PostgreSQL e frontend HTML/CSS/JavaScript ES modules. Questa copia di sviluppo comprende il redesign mobile di Patient, Doctor, Reception e Nurse e le correzioni precedenti. La produzione resta BLOCKED.

## Architettura e orientamento

- Backend e servizi di dominio in app/v2, migrazioni Alembic in migrations.
- Frontend corrente in frontend/v2, con token, componenti condivisi e asset locali. Il portale usa moduli ES.
- Contratto API in docs/v2/openapi-v2.json e policy in docs/v2. Leggere AGENTS.md prima delle modifiche.
- Test in tests_v2 e tests. Il frontend e i moduli V1 sono conservati per compatibilità.
- [Indice per ChatGPT Work e Figma](docs/PUBLICATION_AND_DESIGN_GUIDE.md).

## Prerequisiti

Python 3.12, PostgreSQL 17, Node.js e Docker Engine con Compose v2 per il profilo container. Le versioni Python sono bloccate in requirements.txt. Le versioni del tooling CSS sono fissate in package.json e package-lock.json. Il frontend già compilato è incluso.

La copia usa Tailwind 4.3.5 con il plugin PostCSS ufficiale. Usare Node 24 per build e test. I comandi npm run build:css e npm run watch:css usano scripts/build_css.mjs. La [remediation delle dipendenze](docs/publication/DEPENDENCY_REMEDIATION.md) descrive motivazioni, compatibilità e perimetro.

## Avvio sintetico su Windows

Leggere README_INSTALLAZIONE_WINDOWS.md. Setup_Salus_V5.ps1 genera secret casuali nella cartella privata adiacente e una configurazione locale esclusa da Git. Controllare il nuovo nome progetto e le porte disponibili prima di avviare. Avvia_Salus_V5.ps1 inizializza un ambiente sintetico separato. Evitare qualunque collegamento a database o volumi preesistenti. Gli script non devono essere eseguiti da strumenti di design.

Su Linux usare compose.v2.yml con file secret privati e parametri espliciti. È richiesta una configurazione approvata e rappresentativa. Il default production_like chiude i percorsi Identity quando l’adapter appropriato non è disponibile.

## Test

Frontend V2, da PowerShell

```powershell
npm ci --ignore-scripts
npm run build:css
$tests=(Get-ChildItem tests_v2 -Filter '*.test.mjs').FullName
node --test $tests
```

Backend V2, soltanto dopo il guard completo su PostgreSQL QA nuovo e sacrificabile

```text
APP_ENV=test
SALUS_TEST_DATABASE=1
DATABASE_URL=postgresql+psycopg://<qa-owner>:<url-encoded-password>@127.0.0.1:<qa-port>/salus_test_<unique-suffix>
SALUS_TEST_RUNTIME_DATABASE_URL=postgresql+psycopg://<qa-runtime>:<url-encoded-password>@127.0.0.1:<qa-port>/salus_test_<unique-suffix>
```

Consultare docs/PUBLICATION_AND_DESIGN_GUIDE.md per le cinque esclusioni distruttive e l’identità di database, owner e storage da verificare prima di pytest tests_v2. I test browser Python usano un ambiente Playwright separato e SALUS_PLAYWRIGHT_PYTHON.

V1, soltanto tramite runner protetto in questa copia senza database

```powershell
.venv\Scripts\python.exe scripts/run_v1_tests_safely.py --allow-missing-protected-db
```

Il comando seed.py ricrea il database legacy. Il profilo V2 usa script dedicati con guard.

## Dati, sicurezza e stato delle prove

La copia comprende sorgenti, test sintetici, mockup di progetto e baseline visive selezionate. Database, documenti clinici, credenziali operative, cartelle private e archivi storici rimangono fuori dal repository. Le password presenti nelle fixture sono dimostrative e vengono usate nei soli test isolati.

I rapporti storici descrivono le rispettive versioni. Il report di preparazione locale documenta i nuovi test della copia. CI remota, sicurezza operativa, UAT e produzione richiedono verifiche e autorizzazioni dedicate. I Dockerfile di sviluppo conservano le basi di questo checkout e differiscono dalle immagini congelate 8D, conservate separatamente.
