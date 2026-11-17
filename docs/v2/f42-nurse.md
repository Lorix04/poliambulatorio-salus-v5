# F42 — Nurse / Workspace infermieristico

**Data:** 24 ottobre 2026
**Baseline:** F41 Doctor con patch responsive audit del 24/10/2026
**Riferimento visivo:** mockup Nurse allegato dall'utente (1487 × 1058 px).

## Implementazione

- Dashboard infermieristica dedicata, organizzata come nel mockup: intestazione e data, attività da svolgere, completate oggi, prossima attività, avviso sull'ambito delle assegnazioni e dettaglio clinico espanso.
- Profilo paziente autorizzato, nome, nascita, data/ora accesso, prestazione, area e badge stato. Dati provenienti dal server, senza ricostruzione o caching clinico client non autorizzato.
- Separazione di Oggi, Accessi assegnati e Attività in tre route distinte (`/app/nurse/today`, `/app/nurse/accesses`, `/app/nurse/activities`) e sidebar senza tre voci marcate simultaneamente.
- Dettaglio attività su route dedicata `/app/nurse/encounters/:id` e `/observations`, con form vitali su accesso in corso, avvio con ETag su accesso pianificato e sola lettura su accessi completati.
- Modulo di rilevazione per pressione sistolica/diastolica, frequenza cardiaca, saturazione, altri parametri e eventuali note **solo se il catalogo contiene un codice specifico idoneo**. I valori non sono precompilati con i numeri del mockup.
- Associazione codice clinico `code` e `public_id` verificata per ciascun parametro. Se manca un codice specifico, il relativo campo rimane disabilitato e si può usare la selezione esplicita del catalogo (senza attribuzioni automatiche pericolose).
- Invio di una `POST /api/v2/encounters/:id/observations` per ogni osservazione, controlli min/max e sistolica > diastolica, disabilitazione del submit durante la richiesta, gestione errori e ripresa del salvataggio parziale senza ritrasmettere automaticamente i valori già inviati.
- Responsive: tabelle desktop; card etichettate su smartphone; griglie tablet; banner paziente, form e azioni senza scroll orizzontale del documento.

## Risultati test

| Prova | Esito |
| --- | --- |
| Frontend V2, incluso 6 test F42 | **127/127 PASS** |
| Frontend V1 | **112/112 PASS** |
| Test Python V1 | **37/37 PASS** (3 warning deprecazione preesistenti) |
| Test funzionali Playwright su API simulate e dati sintetici | **8/8 PASS** |
| Rilevamento overflow documentale browser: 320, 390, 768, 1024, 1487 px sulle pagine Today/Detail | **0 overflow dopo** |
| Regressione specifica Browser a 360 px | **PASS** |
| Compilazione sintattica JS / Python | **PASS** |

Gli screenshot *prima* e *dopo* sono catturati in Chromium; quelli *dopo* non sono render o ricostruzioni grafiche. Si vedano i confronti nella directory `docs/v2/evidence/f42-nurse/`.

## Limiti e vincoli da non aggirare

1. **Storico attività completate:** il backend V2 chiude le assegnazioni `EncounterParticipant` al completamento. Le query Nurse sono limitate alle assegnazioni ancora `ACTIVE`, quindi **gli accessi conclusi potrebbero non essere elencati** nella sezione "Completate oggi" nell'uso reale. Il mockup e gli screenshot demo usano fixture sintetiche che comprendono accessi `COMPLETED`, ma non provano che un infermiere con le autorizzazioni attuali li possa interrogare. Per ottenere un vero storico serve un endpoint read-only su partecipazioni storiche, con privacy/RBAC e test dedicati.
2. **Completamento delle singole attività:** l'API ha stati dell'**accesso** clinico, non uno stato proprio dell'attività infermieristica. "Completate oggi" viene definito in base all'accesso, non dopo il salvataggio dei parametri. Nessuna simulazione di stato salvato lato client.
3. **Note:** l'API osservazioni non prevede un campo libero `notes`. Le note sono abilitate soltanto quando il catalogo include un codice osservazione associabile a un valore `TEXT` denominato esplicitamente "note infermieristiche". Altrimenti il campo resta disabilitato e la UI lo spiega; il contenuto non viene falsamente presentato come salvato.
4. **Verifiche runtime:** l'audit browser ha impiegato API simulate con dati sintetici, non un database di produzione. I test di integrazione V2 con PostgreSQL e i test E2E su ruoli reali in Docker **non sono stati eseguiti** perché il database di test isolato non è disponibile. Il progetto non deve essere considerato pronto per produzione clinica sulla sola base dei test descritti.
5. **GitHub:** il connettore non ha restituito repository accessibili; non è stato effettuato push, commit o PR.

## File modificati

- `frontend/v2/js/nurse-pages.mjs` (nuovo)
- `frontend/v2/js/clinical-pages.mjs` (dispatcher Nurse dedicato)
- `frontend/v2/js/app.mjs` (route Nurse)
- `frontend/v2/js/router.mjs` (route distinte)
- `frontend/v2/js/shells.mjs` (navigation, stile shell, avviso)
- `frontend/v2/styles/nurse.css` (nuovo)
- `frontend/v2/identity.css` (import stile Nurse)
- `tests_v2/frontend_f42_nurse.test.mjs` (nuovo)

## Installazione

La patch F42 è **costruita sulla baseline F41 dell'archivio allegato, con le correzioni responsive della risposta precedente**. Non sovrascrivere una versione più avanzata (F49 o successiva) senza confrontare i file e fare merge. Per installare lo ZIP completo, estrarlo in una directory pulita, configurare l'ambiente V2 e seguire README / compose.v2.yml. Per installare la sola patch, sovrapporre i file omonimi e creare i nuovi mantenendo i percorsi relativi.
