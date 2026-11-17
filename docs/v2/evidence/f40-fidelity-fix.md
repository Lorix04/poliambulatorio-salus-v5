# F40 Reception — Fidelity Fix

**Data:** 2026-09-21
**Baseline:** F40 Reception
**Target:** riallineamento visuale ai mockup CURRENT senza introdurre dati o capability non supportati.

## Protocollo visuale

Per ogni superficie Reception è stata mantenuta la sequenza richiesta:

1. screenshot **BEFORE** della pagina F40 corrente;
2. confronto con il **MOCKUP CURRENT**;
3. modifica dei moduli/CSS reali V2;
4. screenshot **AFTER**;
5. tavola HQ **MOCKUP CURRENT | BEFORE F40 | AFTER F40 FIDELITY FIX**.

Le baseline F40 sono in `f40-fidelity-fix/before/`, i riferimenti in
`f40-fidelity-fix/mockup/`, gli screenshot corretti in `after/` e `after-hq/`,
mentre i confronti a tre colonne sono in `compare-hq/`.

## Correzioni principali

- **Shell Reception:** proporzioni topbar/sidebar, identità struttura, badge notifiche, spaziature e motivo botanico riallineati ai riferimenti.
- **Dashboard:** gerarchia titolo/data, KPI, tabella prossime visite, rail pazienti recenti/azioni rapide e banner operativi resi più fedeli.
- **Agenda:** navigatore data testuale con precedente/successivo/Oggi, filtri più ricchi, colonna stanza, densità e rail `In evidenza` riallineati.
- **Pazienti:** filtri Stato/Accesso portale, ordinamento, badge di portale, tabella e suggerimento resi coerenti con il mockup.
- **Dettaglio paziente:** identity hero, contatti, visite, accesso portale, consensi e avviso di accesso limitato ricomposti sul layout CURRENT.
- **Nuovo paziente:** card unica per dati/contatti/accesso, guidance laterale e stato di errore compatibile con il mockup.
- **Booking:** wizard a quattro passi con paziente selezionato, riepilogo compatto dei passi completati, disponibilità con date strip e stato slot selezionato, review finale più fedele.
- **Dettaglio appuntamento:** titolo servizio come heading primario, riepilogo amministrativo, prestazione, contesto paziente/organizzazione e azioni ricomposti sul riferimento.
- **Check-in:** stato post-check-in dedicato con summary, banner successo e contesto amministrativo.
- **Notifiche:** search, tab, sort, raggruppamento Oggi/Ieri, stato notifiche e vista alternativa riallineati senza inventare bulk API non esistenti.

## Differenze intenzionali e contract-safe

I mockup restano riferimenti estetici. Il fix non fabbrica dati che il contratto
Reception non espone. In particolare:

- cronologia amministrativa completa non viene inventata quando il DTO non fornisce una timeline autorevole;
- stanza/ambulatorio viene mostrato solo se disponibile o con fallback esplicito, senza creare numeri fittizi;
- consensi nel dettaglio paziente restano una rappresentazione amministrativa del perimetro disponibile, senza esporre contenuti clinici;
- le notifiche non aggiungono una mutazione bulk se il backend supporta solo il mark-as-read puntuale;
- il booking crea l'appuntamento soltanto al commit finale e continua a usare scheduling/permission contract esistenti.

## Responsive

Il layout mantiene il reflow mobile già introdotto in F40/F39. Verifiche Chromium
sono state eseguite a 320, 360, 390 e 412 CSS px; il documento mantiene
`scrollWidth == clientWidth` sugli stati controllati. Tabelle e date-strip usano
contenitori/adattamenti mobile senza introdurre scroll orizzontale della pagina.

## Verifica finale

Esecuzione fresca dopo le ultime modifiche:

- F40 Reception + Fidelity specifici: **13/13 PASS**;
- frontend V2 complessivo: **112/112 PASS**;
- frontend V1 regression: **112/112 PASS**;
- `node --check frontend/v2/js/*.mjs`: **PASS**.

I log freschi sono conservati in `f40-fidelity-fix/logs/`.
