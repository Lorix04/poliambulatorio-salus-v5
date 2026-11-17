# ADR-022 — Tailwind CSS come layer build-time incrementale

**Status:** Accepted — FASE 34, 2026-09-20
**Supersedes:** nessun ADR; integra ADR-012 senza modificare il runtime Vanilla JS/ES Modules.

## Context

La RC2 ha completato F0–F33 e il frontend V2 è già funzionale e validato. Il
lavoro post-RC2 riguarda la fedeltà visuale ai 53 mockup CURRENT, non una
riscrittura funzionale. Una migrazione a React/Vue/Angular oppure un reset CSS
invasivo riaprirebbe inutilmente routing, lifecycle, accessibilità e workflow.

Il layer CSS esistente usa classi semantiche e token propri. Serve quindi uno
strumento che velocizzi layout, spacing, responsive e stati senza cambiare il
runtime o sovrascrivere implicitamente la baseline RC2.

## Decision

Adottare **Tailwind CSS 4** esclusivamente come strumento di compilazione CSS:

- il browser continua a eseguire solo Vanilla JS / ES Modules e CSS statico;
- Tailwind non è una dipendenza runtime e non entra nell'immagine frontend;
- il CSS compilato `frontend/v2/styles/tailwind.generated.css` è versionato;
- **Preflight è disabilitato**: si importano `theme.css` e `utilities.css`, non
  `preflight.css`;
- tutte le utility Tailwind usano il prefisso **`tw:`** per evitare collisioni
  con le classi semantiche Salus esistenti;
- la scansione è limitata a `frontend/v2/index.html` e `frontend/v2/js`;
- le classi nei moduli JS devono essere stringhe complete e staticamente
  rilevabili; non si costruiscono classi con interpolazioni del tipo
  ``tw:bg-${color}-500``;
- F34 non migra alcun componente e non modifica il design: introduce soltanto
  la fondazione e deve risultare pixel-equivalente alla RC2;
- token, componenti e adozione progressiva appartengono alle fasi successive.

La toolchain è pinning esplicito in `package.json`; `node_modules` è locale e
ignorato. Il Docker runtime continua a copiare soltanto `frontend/v2/` e usa il
CSS già compilato.

## Rationale

Il prefisso rende immediatamente distinguibili utility nuove e classi legacy.
L'assenza di Preflight evita i reset globali di margini, bordi, heading, liste e
media che potrebbero produrre regressioni su una RC2 già validata. Mantenere il
file compilato nel repository evita di introdurre Node nel container runtime.

## Consequences

- Lo sviluppo visuale richiede un passaggio build CSS prima del commit.
- Il release gate deve verificare che il CSS compilato sia aggiornato.
- L'introduzione della toolchain aggiunge una dipendenza di sviluppo/supply
  chain che dovrà essere riesaminata nel gate finale post-restyling.
- Browser legacy non compatibili con Tailwind 4 non sono supportati; il target
  resta quello moderno già usato dai test browser V2.
- ADR-012 resta valido per architettura e runtime: nessun framework SPA viene
  introdotto.
