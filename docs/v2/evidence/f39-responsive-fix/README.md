# F39 Patient Portal — Responsive Fix

## Metodo

Per tutte le 9 superfici Patient Portal è stato rispettato il ciclo richiesto:

1. screenshot mobile `before/` dalla baseline F39 FIX3;
2. analisi degli overflow e dei layout compressi;
3. correzione CSS/markup responsive senza modificare i contratti applicativi;
4. screenshot mobile `after/` nello stesso ambiente Chromium / Pixel 7;
5. confronti `compare/` BEFORE / AFTER;
6. verifica aggiuntiva a 412, 390, 375, 360 e 320 CSS px.

## Problemi rilevati e corretti

- Shell mobile: aggiunta area di sicurezza sotto la bottom navigation e padding contenuti coerente con `safe-area-inset-bottom`.
- Home: azioni appuntamento realmente a colonna singola, contenuti/card con `min-width: 0`, card riepilogo e notifiche senza compressioni anomale.
- Appuntamenti: eliminata la collisione tra metadati e pulsanti; data tile, testo, stato e azioni ora hanno righe/griglie mobile dedicate; tabs e CTA occupano correttamente la larghezza disponibile.
- Prenota visita: eliminato il ritorno accidentale al layout desktop a due colonne; il pannello “Prenotazione online” non si sovrappone più al form; date e disponibilità sono responsive; slot trasformati in schede verticali leggibili.
- Conferma prenotazione: eliminato l’overflow orizzontale di 54 px; card, righe riepilogo, pulsanti e success state si adattano a una colonna.
- Referti: filtri, info card e referti ricomposti per mobile; badge/metadati/CTA non forzano più colonne troppo strette.
- Dettaglio referto: header, metadati, documento e allegati ricomposti senza overflow; azioni documento adattive.
- Profilo: dati personali, contatti, stato account e privacy impilati correttamente; campi e CTA a larghezza fluida.
- Privacy: rimossa la tabella desktop forzata da 42rem; consensi e accessi diventano record mobile etichettati tramite `data-label`, senza contenuto tagliato o scroll laterale.
- Dettaglio appuntamento: titolo/badge, righe di dettaglio, alert, azioni e supporto adattati a una singola colonna leggibile.

## Verifica responsive

Alle larghezze 412, 390, 375, 360 e 320 CSS px:

- tutte le 9 pagine hanno `documentElement.scrollWidth === clientWidth`;
- scansione dei bounding box: 0 elementi visibili oltre i bordi del viewport;
- la Conferma prenotazione è passata da 466 px di `scrollWidth` su viewport 412 px a 412/412;
- Prenota visita non presenta più la sovrapposizione tra pannello guida e form;
- le tabelle Privacy sono leggibili come record verticali.

## Test

- Frontend V2: 97/97 PASS (inclusi 3 nuovi test anti-regressione responsive).
- Frontend V1: 112/112 PASS.
- Tutti i moduli `frontend/v2/js/*.mjs`: `node --check` PASS.
