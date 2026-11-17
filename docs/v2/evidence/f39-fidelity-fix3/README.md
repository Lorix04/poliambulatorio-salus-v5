# F39 Patient Portal — Fidelity Fix 3

## Metodo

Per ogni superficie Patient Portal è stato mantenuto il ciclo visuale richiesto:

1. screenshot `before/` della baseline F39 FIX2;
2. confronto con il mockup CURRENT in `mockup/`;
3. modifica della UI F39;
4. screenshot Chromium HiDPI `after/` (viewport 1536x1024, DPR 2, full page);
5. confronto a tre colonne `compare/`: MOCKUP CURRENT / BEFORE F39 FIX3 / AFTER F39 FIX3.

## Correzioni principali

- Home: gerarchia, card, CTA, icone, spaziature, blocchi Referti/Notifiche e label `Vedi tutte` riallineati.
- Appuntamenti: card più vicine al CURRENT, date tile e metadati riallineati, visite passate desaturate.
- Prenota visita: densità verticale ridotta, focus ricerca, icone specifiche per prestazione, pannello guida e slot compattati, icona tariffa corretta.
- Conferma prenotazione: tipografia, righe riepilogo, stepper, success card e grande check verde riallineati; data con anno.
- Referti: gerarchia, filtri, info card, icone documento differenziate e CTA riallineati.
- Dettaglio referto: documento clinico ampliato, brand, sezioni, allegati e final note riallineati.
- Profilo: icone, spaziature, campi e pannelli riallineati; rimosso il doppio `Attivo`; icona salvataggio e CTA Privacy corrette.
- Privacy: pagina resa più compatta, callout, informativa, tabelle e access log riallineati; date accessi in formato esteso senza orario.
- Dettaglio appuntamento: header specifico senza tagline, badge Prenotata con calendario, data su due righe, card dettagli/assistenza/azioni riallineate.

## Differenze intenzionali residue rispetto ai mockup statici

Non sono stati inventati dati o funzioni che il contratto V2 non espone:

- il pulsante `Cambia password` del mockup Profilo non viene aggiunto dalla F39;
- il Patient Report non espone al paziente professionista/ambulatorio tramite il contratto Report, quindi tali dati non vengono fabbricati nel dettaglio referto;
- il banner di amendment del referto compare solo quando lo stato reale è `AMENDED`; lo screenshot deterministico usa un referto `FINAL`;
- `Ambulatorio 2` non viene inventato quando la location restituisce solo nome e indirizzo;
- i contatori Appuntamenti riflettono i record realmente restituiti dal dataset di test visuale.

## Verifiche

- Frontend V2: 94/94 test PASS.
- Frontend V1: 112/112 test PASS.
- Tutti i moduli `frontend/v2/js/*.mjs`: `node --check` PASS.
