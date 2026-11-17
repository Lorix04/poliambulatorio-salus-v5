# Evidence F41 — Doctor

**Data:** 2026-09-22
**Target:** V2 Doctor workspace
**Input package:** F40 Reception Fidelity Fix 2.

## Scope

F41 riallinea il contenuto Doctor ai mockup CURRENT per:

- Oggi / worklist Doctor (Variant A canonica; Variant B reference alternativa);
- Encounter workspace / Riepilogo;
- Parametri e osservazioni;
- Problemi, allergie e farmaci dichiarati;
- Editor referto DRAFT;
- Referto finalizzato con versioni e documenti;
- Creazione correzione / nuova versione.

Decisione: [ADR-029](../adr/ADR-029-doctor-workspace-composition.md).

## Protocollo visuale

Prima di modificare il Doctor workspace sono stati catturati gli screenshot della
baseline F40 in `evidence/f41-doctor/before/`. I mockup CURRENT forniti sono
versionati in `evidence/f41-doctor/mockup/`. Dopo l'implementazione le stesse
route/stati sono stati ricatturati in `evidence/f41-doctor/after-hq/` e confrontati
in `evidence/f41-doctor/compare-hq/` con tavole **MOCKUP CURRENT | BEFORE F41 |
AFTER F41**.

Le catture desktop usano Chromium a viewport 1536×1058 CSS px con DPR 2. Le
pagine mobile 390 px sono in `after-mobile-390/`. Lo stesso ambiente viene usato
per baseline e current screenshot in modo da rendere il confronto visuale
ripetibile.

## Implementazione

### Oggi

La pagina Doctor usa una worklist dedicata con prossimi accessi, stato, azione di
apertura, prossimo accesso e referti in bozza. Variant A è la composizione canonica
runtime; Variant B resta una reference della stessa route, non un secondo stato
nascosto.

### Encounter workspace

L'accesso clinico mostra un Patient Safety Banner con paziente, visita e stato e
quattro tab: **Riepilogo, Parametri, Problemi e allergie, Referto**. Il riepilogo
espone solo contesto autorizzato e dati clinici realmente disponibili: warning
allergie, motivo visita, ultimi parametri, problemi attivi, dettagli accesso e
stato referto.

### Parametri / problemi / allergie

Le osservazioni riusano i codici e le unità del Catalog/Clinical API e la mutation
esistente. Problemi, allergie e farmaci dichiarati mantengono il modello di
assertion corrente. Campi presenti solo nel mockup ma non nel contratto non sono
fabbricati.

### Referti

L'editor DRAFT mantiene modifica esplicita, ETag e finalizzazione già supportati.
Non viene introdotto autosave o persistenza browser. Il dettaglio finalizzato
mostra versioni immutabili e documenti gated; una correzione crea una nuova
versione conservando le precedenti. Upload/apertura documenti riusano i controller
esistenti.

## Responsive

Le composizioni Doctor multi-colonna collassano su una colonna. A 390 CSS px i
sette stati principali catturati non producono horizontal scroll. Un probe
aggiuntivo a 320 px copre gli stessi stati con `scrollWidth == clientWidth`; a
360 px sono stati verificati Today, Encounter, Observations e Conditions con lo
stesso risultato. Le form e le card restano utilizzabili senza alterare i
contratti clinici.

## Boundary

F41 non modifica backend Python, schema, migrazioni, authorization policy,
single-role o V1. Non inventa cronologie cliniche, valori, reazioni, dosaggi,
stanze o capability non esposte dagli endpoint correnti.

## Test finali

Comandi eseguiti dopo la rimozione del visual harness temporaneo:

```text
node --test tests_v2/frontend_f41_doctor.test.mjs
node --test tests_v2/*.test.mjs
node --test tests/*.test.js
node --check frontend/v2/js/*.mjs
```

Risultati:

- F41 specific: **5/5 PASS**;
- frontend V2 complessivo: **121/121 PASS**;
- frontend V1/legacy regression: **112/112 PASS**;
- syntax check ES modules V2: **PASS**.

I log sono conservati in `evidence/f41-doctor/logs/`.
