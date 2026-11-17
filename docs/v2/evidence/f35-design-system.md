# Evidence F35 — Salus Design System

**Data:** 2026-09-20
**Baseline F35:** branch `v2`, F34 commit `9c46849bbef5c075843ce04a7b3f68e5191af83a`.
**RC2 protetta:** tag `v2.0.0-rc2` ancora su `359dd74347619e474753e07c40d3704eee9c2430`.

## Scope

F35 consolida il layer visuale già esistente in un design-system contract unico,
senza iniziare F36 asset/icon/font work e senza restilizzare F37+ Authentication o
workspace. Nessuna capability, API, route, authorization rule, migration o schema
è modificata.

## Protocollo screenshot richiesto

Prima di modificare i fogli F35 sono state catturate e salvate in
`evidence/f35-screenshots/before/`:

- Patient Login desktop 1440×1200;
- Staff Login desktop 1440×1200;
- Administration Login desktop 1440×1200;
- Patient Login mobile 390×844;
- harness rappresentativo dei componenti globali 1440×1200.

Dopo l'implementazione le stesse catture sono state ripetute in `after/` e
confrontate pixel-per-pixel. Il risultato è registrato in `pixel-diff.txt`:
**0 pixel modificati su tutte e cinque le baseline**.

Questo è intenzionale: F35 definisce e normalizza il contratto, ma il restyling
verso i 53 mockup è responsabilità delle fasi successive.

## Implementazione

### Runtime tokens

`frontend/v2/styles/tokens.css` ora definisce in modo esplicito:

- palette brand/neutral e semantic states;
- superfici e foreground di info/success/warning/danger;
- typography family, size/weight/line-height primitives;
- spacing 4/8-aligned;
- radius control/card/panel/pill;
- control/touch sizing e focus ring;
- card/floating/drawer elevation;
- header/sidebar/content sizing e breakpoint contract;
- z-index/layering;
- motion primitives e alias RC2 backward-compatible.

### Component normalization

`base.css`, `components.css`, `shells.css` e `pages.css` consumano i token F35
al posto dei literal duplicati per palette, focus, elevation, layering, control
border, semantic surfaces e shared states. Le classi pubbliche dei componenti
restano invariate (`.button`, `.card`, `.field`, `.alert`, `.badge`, shell, ecc.).

### Tailwind adapter

`tailwind.input.css` espone gli stessi token via `@theme static`:

- Salus brand/status/surface colors;
- font adapter;
- spacing Salus;
- radius;
- shadows;
- breakpoint compact 48rem e shell 64rem.

Il prefisso `tw:` resta attivo e Preflight resta escluso. Nessuna utility
`tw:*` è richiesta dal rendering RC2 in F35.

`tailwind.generated.css` è stato rigenerato nel runner con il compiler Tailwind
4.x compatibile disponibile localmente (4.1.10) e corrisponde esattamente alla
sorgente F35 per le feature usate. Il repository resta pinning `4.3.3`; il runner
non può risolvere `registry.npmjs.org` (`EAI_AGAIN`), quindi il build con la
versione pinning va rieseguito in un ambiente con rete tramite `npm install` e
`npm run build:css` prima della release finale.

## Test locali

- `node --test tests_v2/frontend_*.test.mjs`: **57/57 PASS**.
- nuovo gate `frontend_f35_design_system.test.mjs`: token contract, Tailwind
  adapter/Preflight e component normalization PASS.
- `python scripts/ci/check_repository_safety.py`: **417 tracked paths PASS**.
- `git diff --check`: PASS.
- Tailwind source compatibility compile: PASS; source detection risolve
  `../index.html` e `../js`; output rebuild uguale al file versionato.
- visual regression: **5/5 screenshot exact pixel equivalence**.

## Security / functional boundary

- nessun JavaScript runtime o dipendenza client aggiunta;
- nessun CDN o modifica CSP;
- nessun local/sessionStorage introdotto;
- nessun file backend/API/migration modificato;
- single-role, Patient/Staff/Administration segregation e authorization model
  invariati;
- F0–F33 non riaperte;
- tag `v1.0.0`, `v2.0.0-rc1` e `v2.0.0-rc2` non spostati.

## Gate F35

**PASS locale** per implementazione e visual neutrality. Rimane la stessa
limitazione ambientale F34: la toolchain npm pinning 4.3.3 deve essere installata
e rigenerata in un ambiente con accesso al registry prima del final release gate.

F36 può ora occuparsi esclusivamente di asset system, logo SVG, iconografia
Lucide e font, senza riaprire logica applicativa.
