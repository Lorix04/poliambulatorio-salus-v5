# Evidence F34 — Tailwind Foundation

**Data:** 2026-09-20
**Baseline:** branch `v2`, RC2 commit `359dd74347619e474753e07c40d3704eee9c2430`, tag `v2.0.0-rc2` immobile.

## Scope

F34 introduce solo la fondazione Tailwind per il lavoro visuale post-RC2.
Nessun requisito funzionale F0–F33 è riaperto, nessuna route/API/migration o
permission cambia e nessun componente viene restilizzato.

## Implementazione

- `package.json`: dipendenze di sviluppo Tailwind CSS / CLI pinning 4.3.3 e
  script `build:css` / `watch:css`.
- `.gitignore`: `node_modules/` escluso.
- `styles/tailwind.input.css`: import di theme e utilities, Preflight omesso,
  prefisso `tw:`, source detection esplicita e limitata a V2.
- `styles/tailwind.generated.css`: output bridge versionato; F34 non contiene
  ancora utility applicate e quindi non introduce regole visuali.
- `identity.css`: carica l'output dopo i fogli semantic/legacy esistenti.
- ADR-022 documenta il confine build-time/runtime.

La sintassi dell'input è stata verificata anche contro il compilatore Tailwind
4.x disponibile nell'ambiente di validazione; la toolchain del repository resta
pinning 4.3.3. L'ambiente sandbox non dispone di risoluzione DNS verso il registry
npm, quindi `npm install` non è parte dell'evidence locale; su fresh clone con
rete va eseguito prima di `npm run build:css`.

## Visual regression protocol

Come richiesto dal product owner, prima della modifica sono state catturate
schermate baseline a 1440×900 di Patient Login, Staff Login e Administration
Login, più Patient Login 390×844. Le stesse schermate sono ricatturate dopo F34
e confrontate pixel-per-pixel. Poiché F34 non applica classi `tw:*`, il gate
richiede equivalenza esatta.

Le catture before/after sono versionate in `evidence/f34-screenshots/`. Il
confronto pixel-per-pixel è registrato in `pixel-diff.txt` e risulta a zero
pixel modificati per tutte le quattro catture rappresentative.

## Security / deployment

- nessun JS runtime aggiunto;
- nessun CDN, inline script o modifica CSP;
- nessuna dipendenza Node nell'immagine Nginx runtime;
- Preflight escluso per evitare reset globali;
- nessun dato/sessione/storage modificato.

## Gate

PASS solo se:

1. `git diff --check` è pulito;
2. test frontend pertinenti sono verdi;
3. output visuale before/after è pixel-identico;
4. tag `v2.0.0-rc2` resta sul commit originale;
5. nessun file V1, migration, backend, API o authorization è modificato.


## Risultati locali

- Frontend V2: suite `tests_v2/frontend_*.test.mjs` verde.
- `git diff --check`: verde.
- Tailwind input: syntax smoke PASS con compiler Tailwind 4.x disponibile nel
  runner; source detection ha risolto `../index.html` e `../js`.
- Visual regression: 0 pixel modificati su Patient/Staff/Administration desktop
  e Patient mobile 390×844.
- Il test Python CI completo non è stato eseguito come gate F34 perché questo
  workspace non espone `APP_ENV`/`DATABASE_URL`; il tentativo si arresta in
  fixture di configurazione prima di eseguire i test e non indica una regressione
  F34.
