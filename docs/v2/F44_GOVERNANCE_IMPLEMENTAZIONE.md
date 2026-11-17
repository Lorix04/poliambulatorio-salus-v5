# Salus F44 — Governance (implementazione da mockup)

**Origine:** Progetto completo `Salus_F43_2_Progetto_Completo_Fix_Audit_20261025.zip` (l’ultimo sorgente completo accessibile in questa conversazione). Questa consegna aggiunge F44 **sulla baseline F43.2 corretta**; non certifica che sia identica al checkout V4 già installato sul PC dell’utente.

## Interventi realizzati

- Migliorata gerarchia visiva di **Organizzazione, Prestazioni, Professionisti, Privacy, Relazioni assistenziali, Registro audit, Esportazione audit**.
- Aggiunti pannelli di dettaglio con icone e righe descrittive condivise; preservati componenti, navigazione e gestione ruoli esistenti.
- Rese attive le azioni «Apri» su **Sedi** e **Stanze**: nel codice precedente aggiornaveno un pannello non montato. Ora aprono un dialogo di consultazione, senza nuove chiamate API.
- Arricchiti i filtri di ricerca con icona coerente, gli stati selezionati nella tabella Privacy, il trattamento tipografico dei badge e il responsive.
- Risolto il testo spurio **`null`** nel dettaglio Privacy: era un ramo `null` trasformato in testo dal componente DOM helper.
- Aggiunta la colonna Privacy «Valida dal»: il backend non fornisce una data autonoma, quindi in mancanza di `valid_from` la versione pubblicata usa `published_at`; per le bozze senza data viene mostrato «—».
- Il dialogo Export riepiloga i filtri e il formato supportato. L’API reale offre **JSON**, non CSV; il campo tecnico `reason_code` rimane obbligatorio.

## Fedeltà ai mockup e limiti

I mockup mostrano dati aziendali e pulsanti gestionali non necessariamente disponibili nell’API corrente. Non sono stati inventati dati quali ragione sociale, P.IVA o direttore sanitario. Non sono stati aggiunti pulsanti «Nuova relazione», «Revoca relazione», «Nuova prestazione» o CSV senza backend autorizzato. I test visivi sono **isolati**, basati sui renderizzatori veri e risposte API **sintetiche**; non sono screenshot runtime del tuo Docker/DB.

## Test e prove

- F44 regressione: **5/5 test PASS**. TDD: **0/5** prima delle modifiche, per i nuovi requisiti.
- Suite frontend V2: **143/143 PASS** (inclusi 5 nuovi test F44).
- Suite frontend legacy: **112/112 PASS**.
- Playwright Chromium: **24 schermate prima + 24 dopo**, sei schermate × quattro viewport: 1440×900, 768×1024, 390×844, 360×800. Render senza eccezioni JS e senza overflow orizzontale rilevato sui documenti.
- Audit export: 1 screenshot prima e 1 dopo alla viewport desktop.
- Interazioni Playwright (isolato): **64/64 PASS** — aperture modali Sedi/Stanze, cambio dettaglio Prestazioni, filtri, testo Privacy, dettaglio Relazioni, modale export e validazione dei controlli strutturali su quattro viewport.

**Non eseguiti:** test di autenticazione, backend, PostgreSQL, mutazioni di produzione, verifica cross-browser e zoom 400% sull'app V4 runtime.

## File di produzione modificati

1. `frontend/v2/js/governance-pages.mjs`
2. `frontend/v2/styles/governance.css`

Aggiunto: `tests_v2/frontend_f44_governance_visual.test.mjs` e questo documento. Nessun cambiamento a `api-client.mjs`, routing, ruoli, autorizzazioni o servizi backend.

## Rischi / attività future

- Ricerche/filtri Governance sono ancora applicati alla **pagina caricata**: non simulano interrogazioni su tutte le pagine. È una limitazione backend/client già nota.
- Per aggiungere nel futuro «Nuova relazione», «Revoca», «Nuova sede», «Nuova prestazione», CSV o ulteriori metadati aziendali, occorrono API, controlli autorizzativi e test dedicati.
- Validare contro l'effettivo checkout V4 prima di sovrascrivere file, poi rieseguire i test con Docker e fotografare il rendering reale.

## Istruzioni di installazione prudenti

L’archivio completo si estrae in **una cartella distinta** da quella V4 attuale. Prima di integrare, confronta i due file di produzione con la tua versione e crea una copia di sicurezza. Puoi usare il pacchetto `Solo_File_F44` per isolare i due file e i test. Non eseguire script di seed o rigenerare segreti. Non eseguito alcun push GitHub.
