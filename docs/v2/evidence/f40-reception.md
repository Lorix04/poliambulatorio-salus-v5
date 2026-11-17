# Evidence F40 — Reception

**Data:** 2026-09-21
**Target:** V2 Reception workspace
**Input package:** F39 Patient Portal + responsive/privacy-navigation/bottom-navigation fixes.

## Scope

F40 riallinea il contenuto Reception ai mockup CURRENT per:

- Panoramica / Agenda di oggi (incluse le due varianti visuali di riferimento);
- Agenda completa con data e filtri;
- Ricerca/lista pazienti;
- Dettaglio paziente amministrativo;
- Nuovo paziente;
- Prenotazione assistita: selezione, disponibilità, review e successo;
- Dettaglio appuntamento e stato check-in registrato;
- Centro notifiche Reception.

Decisione: [ADR-028](../adr/ADR-028-reception-workspace-composition.md).

## Protocollo visuale

Prima di modificare il contenuto Reception sono stati catturati gli screenshot
runtime della baseline F39 in `evidence/f40-reception/before/`. Dopo
l'implementazione le stesse route/stati sono stati ricatturati in
`evidence/f40-reception/after/` e confrontati con i mockup CURRENT in
`evidence/f40-reception/compare/` con tavole **MOCKUP CURRENT | BEFORE F40 |
AFTER F40**.

Gli screenshot sono prodotti da Chromium usando i moduli ES, CSS, componenti,
asset e shell reali del progetto con DTO deterministici compatibili con i
contratti esistenti. Servono come evidence visuale; i test applicativi restano il
gate per i contratti.

## Implementazione

### Panoramica e Agenda

La Panoramica ora espone greeting/data, KPI amministrativi, prossime visite,
pazienti recenti, azioni rapide e note operative. Agenda aggiunge selezione data,
filtri sede/professionista/prestazione/stato, tabella ricca e rail di evidenza.
Le righe sono arricchite tramite endpoint Appointment/Patient/Catalog già
esistenti; in caso di enrichment opzionale fallito, la UI degrada senza inventare
dati.

### Pazienti

La lista usa ricerca, avatar, dati anagrafici/amministrativi, stato e azione di
apertura. Il dettaglio separa contatti, accesso Portale, prossime/recenti visite e
un'avvertenza esplicita sul perimetro amministrativo. Invito/revoca Portale e
aggiornamento contatti riusano i controller esistenti. Nessun contenuto clinico è
aggiunto.

### Prenotazione assistita

La Reception ha un wizard a quattro passaggi: **Paziente → Prestazione →
Disponibilità → Conferma**. Ricerca slot, prima disponibilità, selezione e commit
usano il scheduling controller già validato. La review non crea la prenotazione:
il commit avviene soltanto sul pulsante finale. La nota amministrativa mostrata
nel mockup è intenzionalmente esclusa perché non esiste un campo API supportato.

### Dettaglio appuntamento / check-in

Il dettaglio mostra data, sede, professionista, prestazione, tariffa, paziente e
contesto organizzativo. Le azioni sono derivate da stato + capability tramite il
contratto Reception corrente. Lo stato `CHECKED_IN` visualizza il banner
"Check-in registrato". La cronologia amministrativa del mockup non viene
fabbricata perché il DTO corrente non espone una timeline autorevole; analogamente
non viene inventato un numero di ambulatorio/stanza assente dall'API.

### Notifiche

Il centro notifiche Reception mantiene paginazione e `markNotificationRead`, con
filtri visuali Tutte/Da leggere/Lette. Non viene introdotta una bulk action non
supportata.

## Responsive

Le composizioni desktop multi-colonna collassano sotto i breakpoint Reception.
Le tabelle diventano record verticali con `data-label`, booking/rail/actions vanno
su una colonna e i controlli mantengono larghezze fluide. Verifica Chromium a
**320, 360, 390 e 412 CSS px** su 11 stati: `scrollWidth == clientWidth` in tutti
i casi dopo il fix ultra-compact di Patients/Notifications. Gli screenshot mobile
390 px sono in `after-mobile/`; le due superfici che avevano richiesto il fix
320 px sono in `after-mobile-320/`.

## Test

Comandi eseguiti:

```text
node --test tests_v2/frontend_f40_reception.test.mjs
node --test tests_v2/frontend_*.test.mjs
node --test tests/frontend_*.test.js
node --check frontend/v2/js/*.mjs
```

Risultati finali:

- F40 specific: **8/8 PASS**;
- frontend V2 complessivo: **107/107 PASS**;
- frontend V1/legacy regression: **112/112 PASS**;
- syntax check ES modules V2: **PASS**.

È stato inoltre tentato il gate Python mirato `test_reception.py +
test_scheduling.py + test_patient_portal.py`; il runner disponibile interrompe la
collection perché non ha installato `pwdlib`. F40 non modifica backend/Python; il
log dell'ambiente viene conservato con le evidence e non viene presentato come un
gate superato.

## Boundary

F40 non modifica schema, migrazioni, API backend, authorization policy, single-role
o V1. I mockup rimangono reference estetiche e non autorizzano capacità o dati
nuovi.
