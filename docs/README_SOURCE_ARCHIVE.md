# Poliambulatorio – Backend

Backend REST per la gestione di un poliambulatorio privato (progetto
universitario, traccia **PW 16 – settore sanitario**).

Gestisce anagrafiche (specialità, medici, pazienti), prenotazione delle visite
con controllo dei conflitti di slot, macchina a stati delle visite,
refertazione e statistiche per la dashboard.

> ⚠️ Questo repository contiene **solo il backend**. Il frontend non è incluso.

## Stack tecnologico

- **Python 3.11**
- **FastAPI** – framework web con documentazione OpenAPI/Swagger automatica
- **SQLAlchemy 2.0** – ORM (modelli object-oriented)
- **SQLite** – database su file locale, zero configurazione
- **Pydantic v2** – validazione di input e output
- **uvicorn** – server di sviluppo

## Architettura

Architettura a livelli con responsabilità separate:

```
app/
  main.py            # istanza FastAPI, metadati Swagger, inclusione router
  database.py        # engine SQLite, SessionLocal, Base, dependency get_db
  models/            # classi SQLAlchemy (un file per entità)
  schemas/           # modelli Pydantic input/output (un file per entità)
  routers/           # endpoint REST (un file per risorsa)
  services/          # logica di business (prenotazione, stati, statistiche)
seed.py              # popolamento del database con dati di esempio
requirements.txt
README.md
.gitignore
```

La **logica di business** (controllo conflitto slot, transizioni di stato,
regole di refertazione, aggregazioni statistiche) è confinata in `services/`:
i router restano sottili e si occupano solo di HTTP.

## Modello dati

- **Specialita** → comprende molti **Medici**
- **Paziente** → prenota molte **Visite**
- **Medico** → effettua molte **Visite**
- **Visita** → genera al massimo un **Referto** (relazione 1-a-1, vincolo UNIQUE)

Lo stato della visita è un *enum* (`PRENOTATA`, `EFFETTUATA`, `ANNULLATA`).

## Avvio su Windows (PowerShell)

Eseguire i comandi dalla cartella del progetto.

### 1. Creare e attivare il virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

> Se PowerShell blocca l'attivazione per via dell'execution policy:
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` e riprovare.

### 2. Installare le dipendenze

```powershell
pip install -r requirements.txt
```

### 3. Popolare il database con i dati di esempio

```powershell
python seed.py
```

Questo crea il file `poliambulatorio.db` e inserisce specialità, medici,
pazienti, visite (nei tre stati) e alcuni referti.

### 4. Avviare il server di sviluppo

```powershell
uvicorn app.main:app --reload
```

### 5. Aprire la documentazione interattiva (Swagger)

- Swagger UI: <http://127.0.0.1:8000/docs>
- ReDoc: <http://127.0.0.1:8000/redoc>

## Endpoint principali

| Metodo | Percorso                                | Descrizione                                  |
|--------|-----------------------------------------|----------------------------------------------|
| POST   | `/visite`                               | Prenota una visita (controllo slot, 409)     |
| PATCH  | `/visite/{id}/effettua`                 | PRENOTATA → EFFETTUATA                        |
| PATCH  | `/visite/{id}/annulla`                  | PRENOTATA → ANNULLATA                         |
| POST   | `/referti`                              | Referta una visita EFFETTUATA (1 per visita) |
| GET    | `/statistiche/visite-per-specialita`    | Conteggio visite per specialità              |
| GET    | `/statistiche/visite-per-stato`         | Conteggio visite per stato                   |
| GET    | `/statistiche/visite-per-medico`        | Conteggio visite per medico                  |
| GET    | `/statistiche/visite-per-periodo`       | Conteggio visite per mese (AAAA-MM)          |

Sono inoltre disponibili gli endpoint CRUD per `/specialita`, `/medici`,
`/pazienti`. L'elenco completo è consultabile su `/docs`.

## Frontend (interfaccia web)

Il frontend è una **single-page application** in HTML, CSS e JavaScript
vanilla (nessun framework, nessuna build), con **Bootstrap 5** per lo stile e
**Chart.js** per i grafici (entrambi via CDN). Si trova nella cartella
`frontend/`:

```
frontend/
  index.html        # pagina unica (SPA)
  css/style.css     # stili personalizzati
  js/api.js         # tutte le chiamate al backend (fetch isolate qui)
  js/app.js         # logica UI: navigazione, rendering, grafici, ruoli
```

Sezioni: **Dashboard** (variabile in base al ruolo, vedi sotto), **Pazienti**,
**Medici**, **Visite** (con prenotazione e transizioni di stato) e **Referti**.
In alto è presente un **selettore di ruolo** (Paziente / Medico) che simula il
controllo accessi *solo lato client* (vedi nota sotto).

### Come funziona il collegamento al backend

Il frontend è servito su `http://127.0.0.1:8080` e chiama il backend su
`http://127.0.0.1:8000`: essendo due origini diverse, nel backend è abilitato
**CORS** per le origini locali (`app/main.py`). Per questo va aperto tramite un
server HTTP (non con doppio clic sul file `index.html`).

## Avvio completo su Windows (PowerShell)

Servono **due terminali** PowerShell, entrambi nella cartella del progetto.

**Terminale 1 — Backend** (porta 8000):

```powershell
.\.venv\Scripts\Activate.ps1
python seed.py            # solo la prima volta, per popolare il database
uvicorn app.main:app --reload
```

**Terminale 2 — Frontend** (porta 8080):

```powershell
python -m http.server 8080 --directory frontend
```

Quindi aprire il browser su:

> **http://127.0.0.1:8080**

(La documentazione Swagger del backend resta su <http://127.0.0.1:8000/docs>.)

> Nota: la porta `8080` è importante perché è quella autorizzata dalla
> configurazione CORS del backend. Usando una porta diversa, aggiornare
> `allow_origins` in `app/main.py`.

> Nota sulla cache: `python -m http.server` non invia intestazioni
> `Cache-Control`, quindi il browser può riutilizzare `js/app.js` e
> `css/style.css` dalla cache anche dopo averli modificati (mentre
> `index.html` viene rivalidato). Per questo gli script sono richiamati con un
> numero di versione (`js/app.js?v=3`): **dopo ogni modifica a `js/` o `css/`
> va incrementato** il valore di `?v=` in `index.html`. In alternativa, un
> ricaricamento forzato (`Ctrl+F5`) aggira la cache.

## Controllo accessi (nota importante)

Il selettore di ruolo Paziente/Medico, affiancato da un secondo selettore per
scegliere **quale soggetto si sta impersonando**, è una **simulazione
esclusivamente lato client**: **non** è una vera autenticazione.

| | Ruolo *Paziente* | Ruolo *Medico* |
|---|---|---|
| Soggetto impersonabile | un paziente | un medico attivo |
| Dashboard | riepilogo personale (proprie visite e referti, conteggi) | statistiche aggregate + 4 grafici |
| Visite mostrate | solo le proprie | solo quelle del medico |
| Referti mostrati | solo quelli delle proprie visite | quelli delle proprie visite |
| Form di prenotazione | paziente bloccato su di sé | medico bloccato su di sé |
| Effettua / Annulla visita | no | sì |
| Creazione referti | no | sì, solo sulle proprie visite effettuate |
| Sezioni Pazienti e Medici | nascoste (privacy/GDPR) | accessibili |
| Creazione/modifica/eliminazione | nessuna | consentita |

La **Dashboard** esiste quindi in due varianti alternative, scelte dal ruolo: le
statistiche complessive della struttura (totali, visite per specialità, per
medico, per periodo) non sono pertinenti a un singolo paziente, che vede invece
il proprio prossimo appuntamento, l'elenco delle proprie visite con lo stato,
i propri referti e tre conteggi personali.

Il filtraggio è **cosmetico**: il backend espone comunque `GET /visite`,
`GET /referti` e gli endpoint `/statistiche/*` senza restrizioni, quindi i dati
di tutti i pazienti transitano in rete e sono leggibili dagli strumenti per
sviluppatori del browser. Un sistema reale (conforme al GDPR) imporrebbe login,
token e filtraggio **lato server**, restituendo al paziente solo le proprie
righe.

## Test automatici

La suite di test (cartella `tests/`) usa **pytest** e verifica la logica di
business tramite il `TestClient` di FastAPI. I test girano su un database
SQLite **in memoria**, separato da quello reale: la dependency `get_db` viene
sovrascritta, quindi `poliambulatorio.db` non viene mai letto né modificato.

```
tests/
  conftest.py            # fixture: engine in memoria, client, dati di base
  helpers.py             # utilità (date, creazione visite)
  test_prenotazione.py   # caso valido, conflitto slot, data passata, medico non attivo, paziente/medico inesistenti
  test_stati.py          # transizioni valide e non valide della visita
  test_referti.py        # solo su visita EFFETTUATA, no doppio referto
```

Per eseguirli (con il virtual environment attivo):

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt   # se non già fatto (include pytest e httpx)
pytest
```

Output atteso: tutti i test passano (`17 passed`). Per un dettaglio per
singolo test: `pytest -v`.

## Note sulle scelte progettuali

- **Durata standard visita**: 30 minuti, usata per il controllo di
  sovrapposizione degli slot (`app/services/visite.py`).
- **Eliminazione medico**: *soft delete* (`attivo = false`) per preservare lo
  storico clinico, anziché cancellazione fisica.
- **Codici HTTP**: `201` creazione, `404` non trovato, `409` conflitto,
  `422` errore di validazione (automatico con Pydantic).
- **CORS**: abilitato solo per le origini locali di sviluppo, per consentire
  al frontend (porta 8080) di chiamare il backend (porta 8000).
