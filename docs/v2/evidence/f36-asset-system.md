# Evidence F36 — Asset System

**Data:** 2026-09-20
**Branch:** `v2`
**Baseline F36:** F35 commit `af3667d9c432c916f6b5c36e473b7d15ce273f86`.
**RC2 protetta:** tag `v2.0.0-rc2` ancora su `359dd74347619e474753e07c40d3704eee9c2430`.

## Scope

F36 rende production-ready il layer asset senza iniziare F37 Authentication:

- struttura `frontend/v2/assets/`;
- mark Salus e favicon SVG;
- curation delle illustrazioni trasparenti già generate dai mockup CURRENT;
- manifest SHA-256 degli asset visuali;
- subset SVG locale coerente per le icone condivise, con licenza/provenienza;
- sostituzione dei glyph Unicode condivisi con SVG;
- nessuna modifica backend/API/schema/authorization/routing;
- nessun posizionamento delle grandi illustrazioni nelle pagine auth (F37).

Decisione: [ADR-024](../adr/ADR-024-local-asset-and-icon-system.md).

## Protocollo screenshot richiesto

Prima di modificare F36 è stata acquisita una baseline rappresentativa sotto
`evidence/f36-screenshots/before/`:

- Patient / Staff / Administration login;
- Patient, Reception, Doctor, Nurse, Auditor, Health Manager e SYSADMIN;
- viewport desktop `1440x900`;
- viewport mobile `390x844` per Patient login, Patient, Reception e SYSADMIN.

Dopo l'implementazione le stesse scene e gli stessi viewport sono stati catturati
sotto `evidence/f36-screenshots/after/`.

In questo runner il browser collegato non può raggiungere il server locale e il
Chromium locale non completa una sessione headless affidabile; perciò questo gate
usa un **snapshot harness deterministico** costruito con i fogli CSS reali F36 e
lo stesso markup/classi dei componenti condivisi. È evidence di regressione
visuale del frontend, non un test E2E backend. Il manual review sulla demo Docker
resta previsto nelle fasi finali.

Il confronto in `evidence/f36-screenshots/pixel-diff.txt` registra un delta atteso
limitato al branding/iconografia: circa `0.277%–1.055%` dei pixel nei campioni
desktop e `1.010%–1.586%` nei campioni mobile rilevanti. F36 non introduce il
restyling auth né le illustrazioni di pagina; il layout resta quello F35.

## Asset inventory

### Brand

- `assets/brand/salus-mark.svg`
- `assets/brand/favicon.svg`

Il wordmark `Salus` resta testo reale nel componente condiviso. Il mark non contiene
`<text>` e può scalare senza rasterizzazione.

### Illustration set

- `auth-patient-landscape.png`
- `auth-patient-organic-shapes.png`
- `auth-staff-campus.png`
- `auth-staff-arcs.png`
- `auth-admin-shield-gear.png`
- `auth-admin-geometric-bg.png`
- `auth-botanical-leaves.png`
- `auth-activation-geometric-leaves.png`
- `auth-organic-background.png`

Gli asset sono PNG trasparenti curati dal set generato a partire dai mockup CURRENT.
`assets/manifest.sha256` congela l'esatta selezione F36.

### Icon system

`js/icons.mjs` fornisce un helper SVG e un subset locale dei pittogrammi usati da
shell/componenti. Nessun CDN, font icon o fetch runtime. La licenza e la provenienza
sono in `assets/icons/lucide/`.

F36 sostituisce i caratteri Unicode precedenti in:

- Staff/Administration sidebar;
- header context/menu/notifiche/account chevron;
- alert ed empty state condivisi;
- KPI Reception;
- quick action Patient;
- back-link condiviso.

## Typography decision

F36 non inserisce binari font. Lo stack F35 resta `Inter` se disponibile con
fallback `ui-sans-serif`/system. La modifica della metrica tipografica non viene
mescolata alla curation asset e potrà essere valutata nel visual fidelity work.

## Test

`node --test tests_v2/frontend_*.test.mjs`:

- **62/62 PASS**;
- include 5 nuovi gate F36 su inventory/hash, mark/favicons, icon subset locale,
  rimozione glyph condivisi e policy font.

Prima della chiusura F36 sono inoltre richiesti `git diff --check`, repository
safety check e controllo che il tag RC2 non sia stato spostato.

## Boundary

F36 non autorizza nuove feature. Non vengono aggiunti role picker/switch, nuove
capability, nuovi dati demo o nuovi flussi. L'uso/posizionamento degli asset nelle
pagine Authentication è F37; shell e pagine di dominio saranno riallineate ai
mockup nelle fasi successive, con screenshot before/after obbligatori.
