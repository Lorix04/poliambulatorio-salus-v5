# Inventario verificato della V1

## Repository e baseline

Analisi eseguita sulla baseline `main`/`32e2168917d030d8e7fd8b41e3dc6827a11ae275`, working tree iniziale pulito. Non esiste `AGENTS.md`, Docker, Alembic, directory migrations, package manifest Node o altra configurazione runtime oltre a `requirements.txt` e `pytest.ini`. `.gitignore` esclude virtualenv/cache, SQLite e backup, `.claude`, IDE e file sistema.

Dipendenze dichiarate:

```text
fastapi==0.115.6
uvicorn[standard]==0.34.0
SQLAlchemy==2.0.36
pydantic==2.10.4
email-validator==2.2.0
pytest==8.3.4
httpx==0.28.1
```

## Backend reale

`app/main.py` crea tabelle con SQLAlchemy `create_all`, configura CORS per `127.0.0.1/localhost:8080` e include router. `app/database.py` usa URL hard-coded `sqlite:///./poliambulatorio.db`, session factory sincrona e PRAGMA foreign keys. Non esistono settings per ambiente, migration, Clock, auth principal, sessione, CSRF, RBAC, CareRelationship, audit, outbox, document storage, health/readiness o idempotency.

Struttura:

```text
app/
  main.py
  database.py
  models/{specialita,medico,paziente,visita,referto}.py
  schemas/{specialita,medico,paziente,visita,referto}.py
  routers/{specialita,medici,pazienti,visite,referti,statistiche}.py
  services/{visite,referti}.py
```

### Modello V1

| Entità | Dati/relazioni osservati |
|---|---|
| Specialita | id, nome unique/index, descrizione; 1:N Medico |
| Medico | specialità FK, nome/cognome, e-mail unique, numero albo unique, attivo, created_at; 1:N Visita |
| Paziente | codice fiscale unique/index, anagrafica/contatti, consenso boolean/data, created_at; 1:N Visita |
| Visita | Patient/Medico FK, `data_ora` naive/index, motivo, stato PRENOTATA/EFFETTUATA/ANNULLATA, created_at; 0..1 Referto |
| Referto | visita FK unique, diagnosi, data emissione, created_at |

Il database letto in modalità read-only contiene 4 specialità, 5 medici, 9 pazienti, 29 visite e 10 referti. Stati visita: 11 PRENOTATA, 15 EFFETTUATA, 3 ANNULLATA.

### API e business rules

Route root non versionate:

- `/specialita`: CRUD; delete rifiutato se usata da medici;
- `/medici`: CRUD/list/filter; delete logico imposta inattivo; unique e-mail/albo;
- `/pazienti`: CRUD/list/filter; delete fisico solo senza visite; unique codice fiscale;
- `/visite`: list/filter/create e PATCH effettua/annulla;
- `/referti`: create/list/detail;
- `/statistiche`: aggregazioni dashboard con funzioni SQLite.

Le list non hanno pagination contrattuale e gli ID API sono PK intere. Gli errori usano in prevalenza `detail` FastAPI. Pydantic valida formati base e normalizza datetime aware in ora locale naive. Non c'è response model per ruolo/campo.

Il service visite usa durata fissa 30 minuti e query applicativa per conflitti del solo Medico; accetta solo date future, Medico/Paziente validi e Medico attivo. `EFFETTUATA` è ammesso solo quando l'orario non è futuro, `ANNULLATA` solo da PRENOTATA. Il service referti richiede visita EFFETTUATA, unicità, data non prima della visita e non futura. I service chiamano l'orologio direttamente. I commit/rollback sono distribuiti tra router/service; alcuni IntegrityError sono tradotti, ma non esiste un Unit of Work uniforme. Nessun constraint impedisce una race di doppia prenotazione.

## Frontend reale

```text
frontend/
  index.html
  css/style.css
  js/api.js
  js/app.js
```

Dipendenze browser da CDN: Bootstrap, Bootstrap Icons, Inter e Chart.js. `api.js` espone `window.api`, base URL hard-coded `http://127.0.0.1:8000` e route V1. `app.js` è uno script globale con stato/cache, controller DOM, form, filtri, grafici, toast e cambio contesto. `index.html` contiene tutte le section e i modali; non c'è URL router o ES Module.

Ruoli dimostrativi: Paziente e Medico, con selettore soggetto. Il cambio contesto è transazionale lato UI (`last request wins`, abort/refresh cache), ma la “authorization” è esplicitamente cosmetica: il backend restituisce collezioni complete e il browser filtra localmente. Sezioni Patient: Dashboard, Visite, Referti. Sezioni Doctor: Dashboard, Pazienti, Medici, Visite, Referti.

UX verificata nel codice: header/sidebar sticky desktop, offcanvas e bottom nav mobile, tabelle che diventano card o hanno wrapper scrollabile, modali Patient/Doctor/cancel, filtri locali, Chart.js con riepiloghi, toast/live feedback, focus/ARIA e breakpoint mobile. Esistono protezioni V1 per preservare `data_consenso`, disabilitare “Effettua” su visite future e confermare l'annullamento.

Questi comportamenti sono baseline di caratterizzazione, non controlli security da trasportare come tali.

## Test reali

Backend: 37 funzioni pytest in `test_prenotazione.py`, `test_stati.py`, `test_referti.py`, `test_aggiornamenti.py`, `test_integrita.py`. `conftest.py` usa SQLite in-memory `StaticPool` e override di `get_db`, evitando il DB dati durante i test. Copertura: booking valido/conflitto/adiacenza/futuro, attori mancanti/inattivi, transizioni incluso futuro, referto e date, unique/update rollback, FK/delete/soft history.

Frontend: 112 chiamate `test()` in otto file `*.test.js`, eseguite con Node test runner su helper esportati. Copertura: shell/card/controlli visite mobile, filtri, form, cambio contesto, grafici/accessibilità e audit pre-merge/privacy. Non è una suite browser E2E.

Gap test: autenticazione/authorization reale, PostgreSQL constraint/concurrency, idempotency, Alembic/import, session/CSRF, audit/outbox, documenti, contract OpenAPI, performance, restore, UAT ed E2E multi-role.

## Seed e documentazione

`seed.py` è distruttivo: `drop_all`/`create_all`, poi dataset sintetico con date relative a `datetime.now()`. Genera 4 specialità, 5 medici (uno inattivo), 9 pazienti, 29 visite e 10 referti. Non è uno strumento V2 e non deve essere eseguito sulla baseline.

Il README principale documenta setup/demo V1 e dichiara la simulazione di ruolo client-side; il conteggio test indicato è datato rispetto al repository. `docs/` contiene report/traccia `.docx` e 14 screenshot finali, non una precedente specifica tecnica V2.

## Conclusione architetturale

La V1 fornisce flussi e design da preservare, ma nessuno dei suoi filtri UI è riutilizzabile come authorization. Il passaggio V2 è una sostituzione controllata di identity, persistence, time, scheduling e API, con import successivo della copia dati; non un upgrade in-place della baseline.
