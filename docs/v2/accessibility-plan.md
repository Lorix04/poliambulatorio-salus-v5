# Accessibility plan

> **F33 engineering gate: PASS.** Trenta combinazioni context/viewport hanno
> verificato reflow, focus, tastiera, nomi accessibili, target, contrasto e
> reduced motion. Vedi [evidence F33](evidence/f33-final-validation.md). Resta
> un target AA-oriented, non una certificazione esterna.

## Standard e principio

WCAG 2.2 AA è il target/riferimento di progettazione e verifica per i flussi Core, non una certificazione né una conformità già dimostrata. HTML semantico e comportamento nativo precedono ARIA. Il requisito vale a 390×844, 768×900, 1024×768 e 1440×900, zoom 200% e reflow 400% dove applicabile.

## Requisiti

- skip link, landmark unici, heading hierarchy e title route aggiornato;
- navigazione completa da tastiera, focus visibile, nessun keyboard trap salvo dialog controllato;
- cambio route/context sposta o annuncia il focus in modo prevedibile;
- dialog Bootstrap con nome, descrizione, focus iniziale, trap, Escape, restore e pulsante annulla;
- form con label persistenti, required/format programmatici, error summary e link al campo;
- status/toast tramite live region adeguata, messaggio leggibile anche dopo timeout;
- nessuna informazione affidata solo a colore/icona/hover; tooltip ha alternativa persistente/accessibile;
- touch target almeno 44×44 px e spacing che evita attivazioni accidentali;
- tabelle semanticamente valide; scroll wrapper raggiungibile; card mobile mantiene label e ordine;
- grafici con title/description e tabella/riepilogo testuale equivalente;
- contrasto AA, focus ≥3:1, testo ridimensionabile, `prefers-reduced-motion`;
- loading skeleton/spinner annunciato senza rubare focus; error/empty state azionabili;
- date e orari includono timezone/contesto comprensibile, abbreviazioni espanse quando ambigue.

## Test

Automazione axe-core su ogni pagina/ruolo/modal/state, lint semantico e test unitari focus/router. Manuale con sola tastiera, NVDA+Firefox o equivalente Windows, zoom/reflow, high contrast e touch mobile. Scenari post-RC1: tre login single-role e deny cross-context, patient booking/cancel, reception patient/check-in, doctor encounter/report, document download, error 401/403/409/422.

Nessuna violazione automatica critical/serious; quelle moderate richiedono triage. Nessun flusso Core può essere impossibile da tastiera/screen reader. Evidenze includono report tool, checklist manuale, viewport e versione browser/AT, solo dati sintetici.

## Preservazione V1

Focus ring, offcanvas/bottom nav, tabelle/card responsive, modali fullscreen mobile, chart summaries e live feedback V1 sono behavior da caratterizzare prima della modularizzazione. Parità visiva non giustifica una regressione semantica.

## Redesign F29–F33

Il [design system](ui-design-system.md) definisce off-canvas, target 44px, focus
non occluso, safety banner, error summary e dialog. Evidence F25 è HISTORICAL
RC1; F33 ripete axe, keyboard/screen reader, contrasto e reflow sulle nuove pagine.
Nessuna certificazione deriva dal freeze visuale.
