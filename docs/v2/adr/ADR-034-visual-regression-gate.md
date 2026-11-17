# ADR-034 — Visual Regression Gate

**Status:** Accepted — F46
**Date:** 2026-09-22

## Context

F39–F45 hanno introdotto una composizione visuale estesa su Patient, Reception,
Doctor, Nurse, Governance/Audit, Administration e responsive mobile. Le suite
frontend esistenti verificano struttura, comportamento, accessibilità e contratti,
ma non possono rilevare automaticamente regressioni puramente visuali come:

- variazioni accidentali di spacing, font-size o dimensioni card;
- spostamenti di CTA e componenti a seguito di modifiche CSS condivise;
- regressioni responsive che non producono overflow ma alterano la gerarchia visiva;
- cambiamenti cromatici o di bordo che preservano il DOM e quindi sfuggono ai test
  source-level.

Playwright documenta il visual comparison come confronto tra screenshot correnti e
reference reviewate; la documentazione avverte inoltre che il rendering può cambiare
fra OS/browser/setting differenti. F46 deve quindi separare il concetto di baseline
reviewata dal semplice atto di catturare uno screenshot e rendere l'ambiente osservabile.

## Decision

F46 introduce `tests_v2/run_browser_f46_visual_regression.py` come gate visuale
fail-closed con baseline PNG versionate in `tests_v2/visual_baselines/f46/`.

La matrice iniziale protegge tre superfici che F45 ha appena validato contro i board
mobile CURRENT, ognuna su tre viewport:

- Patient Home — 1440×900, 768×1024, 390×844;
- Reception Agenda — 1440×900, 768×1024, 390×844;
- Doctor Encounter — 1440×900, 768×1024, 390×844.

Il renderer usa CSS e moduli ES reali di produzione con fixture deterministiche che
rispettano i contratti già presenti. Non naviga un backend live e non viene presentato
come E2E. Data/ora, timezone, locale, device scale, color scheme e reduced-motion sono
fissati; gli screenshot disabilitano le animazioni.

Ogni baseline è protetta da SHA-256 nel manifest. Una run normale:

1. verifica inventario e checksum delle baseline;
2. rende la stessa matrice;
3. confronta dimensioni e pixel;
4. fallisce se i pixel con delta per canale > 24 superano lo 0,02% dell'immagine;
5. su failure salva expected, actual, diff e comparison più `report.json`.

Le baseline **non** vengono create o aggiornate automaticamente. L'update richiede
entrambi:

```text
--update-baselines --acknowledge-visual-change F46_VISUAL_CHANGE_REVIEWED
```

In questo modo una modifica visuale intenzionale richiede un atto esplicito di review e
non può essere normalizzata da una normale esecuzione del gate.

Il manifest conserva inoltre il fingerprint browser/Playwright/OS. `--strict-environment`
può promuovere un drift ambientale a failure prima del confronto. L'uso ordinario deve
comunque preferire lo stesso ambiente browser/OS con cui sono state approvate le baseline.

Le dipendenze del gate (`playwright`, `Pillow` e transitive pin) sono isolate in
`requirements.visual.txt`: non entrano nel lock runtime dell'applicazione.

## Consequences

### Positive

- regressioni visuali rilevabili anche quando DOM, API e test funzionali restano verdi;
- baseline reviewate, checksum-protected e non auto-rigenerabili;
- artifact di failure immediatamente ispezionabili;
- fixture senza dati reali e senza scritture database;
- matrice desktop/tablet/mobile coerente con il responsive gate F45;
- nessuna dipendenza visuale aggiunta al runtime Salus.

### Trade-offs

- il pixel testing è sensibile all'ambiente di rendering; baseline e gate devono usare
  un browser/OS controllato;
- il gate iniziale copre tre superfici canoniche, non ogni route dell'applicazione;
- il visual gate non sostituisce accessibilità, semantic test, backend authorization,
  E2E o confronto umano con i mockup.

## Rejected alternatives

- **Auto-update delle baseline al primo run:** rifiutato perché trasformerebbe una
  regressione in un nuovo expected senza review.
- **Solo screenshot in documentazione:** rifiutato perché non produce un blocker
  automatico.
- **Snapshot DOM/CSS invece dei pixel:** utile come test strutturale ma insufficiente
  per spacing, wrapping, bordi e composizione rasterizzata.
- **Tolleranza ampia per supportare qualunque host:** rifiutata perché ridurrebbe troppo
  la sensibilità del gate. L'ambiente va controllato invece di nascondere il drift.
