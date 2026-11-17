# Evidence F37 — Fidelity correction

**Data:** 2026-09-21
**Scope:** correzione dei gap visuali rilevati dopo la prima implementazione F37.
**Baseline:** screenshot `docs/v2/evidence/f37-screenshots/after/` della prima F37.
**Mockup authoritative:** `Salus_UI_Mockups_Complete_Updated/01_Authentication`.

## Regola di lavoro

Prima di modificare le superfici Authentication sono stati conservati gli screenshot
F37 esistenti. Dopo ogni gruppo di correzioni sono state rigenerate le stesse scene
con viewport desktop `1536×1024`; il set finale è in
`docs/v2/evidence/f37-fidelity-fix/final-after/`. Le stesse sei superfici sono state
verificate a `390×844` in `final-mobile/`.

Il confronto usa lo snapshot harness deterministico già adottato da F37 con CSS,
markup/classi e asset reali del frontend. Non sostituisce il manual review Docker/E2E.

## Problemi corretti

### Globali

- lockup Salus/header reso più leggibile e proporzionato;
- card Authentication riallineate per larghezza, altezza, padding, ombra e ritmo verticale;
- tipografia, label, input, CTA, divider, assistance panel e footer riallineati;
- artwork resi meno saturi e portati alle proporzioni dei mockup;
- mantenuti focus indicator, label reali e istruzioni associate ai campi.

### Patient Login

- pannello marketing, hero copy e feature list riallineati;
- scena Patient e forme organiche ridimensionate/posizionate sul fondo;
- card portata alle metriche del mockup;
- `oppure`, link recovery/activation e assistance panel riposizionati.

### Staff Login

- archi sinistri e campus portati a scala/posizione del riferimento;
- aggiunto il lockup Salus attenuato sulla facciata del campus;
- card allungata e vertical rhythm corretto;
- feature icons e area riservata riallineate.

### Administration Login

- rimosso il precedente blocco mint rettangolare;
- introdotto il piano mint rastremato/diagonale del mockup;
- shield/gear aumentato e riposizionato;
- geometrie destre ampliate;
- card, titolo, form e assistance allineati al riferimento.

### Account Activation

- barra verticale e composizione organica laterale riallineate;
- asset botanico/geometrico destro ampliato e riposizionato;
- card estesa e spaziatura form corretta;
- toggle password con icona + testo `Mostra/Nascondi`;
- ripristinato il box informativo azzurro finale.

Il campo `Codice di attivazione` resta intenzionalmente presente: è richiesto dal
contratto Identity corrente e non viene sostituito da una e-mail server-derived che
l'API non espone.

### Password Recovery

- form e companion portati alle dimensioni del mockup;
- companion con superficie mint e sezioni informative;
- foliage e grandi curve resi coerenti;
- ripristinato box informativo azzurro e messaggio decorativo;
- stato iniziale `Dopo l’invio` distinto dallo stato success `Richiesta ricevuta`.

### Password Reset

- istruzioni password riportate inline sotto il campo e collegate tramite
  `aria-describedby`;
- toggle `Mostra/Nascondi` testuale;
- prima del submit viene mostrata solo la card `Imposta una nuova password`, centrata;
- dopo il successo API il form scompare e viene sostituito dalla card centrale `Password aggiornata` + `Vai al login`;
- icona di conferma, titolo e sottotitolo dello stato success sono centrati orizzontalmente;
- foliage, curve, card e spacing riallineati.

Il campo `Codice ricevuto` resta intenzionalmente presente perché il contratto reset
corrente richiede il token esplicito.

## Stati e contratti preservati

- `PATIENT`, `STAFF`, `ADMINISTRATION` restano contesti di login distinti;
- nessun role picker o role switch;
- `activate(token, password)`, `resetPassword(token, password)` e `recover(email)`
  non cambiano;
- Recovery/Reset non mostrano uno stato di successo prima del completamento API;
- backend, schema, autorizzazioni e V1 non vengono modificati.

## Responsive

A `390×844` tutte le sei superfici hanno `scrollWidth == innerWidth` e quindi nessun
overflow orizzontale. Gli artwork decorativi vengono rimossi sotto `64rem`, lasciando
priorità a brand, form, error/success states e azioni.

## Test

- `node --test tests_v2/*.test.mjs`: **74/74 PASS**;
- `node --test tests_v2/frontend_f37_fidelity_fix.test.mjs`: **8/8 PASS**;
- `node --test tests/frontend_*.test.js`: **112/112 PASS**;
- viewport check `390×844`: nessun overflow orizzontale su login, activation,
  recovery e reset, inclusi gli stati di successo generati dal harness.

## Gate

F37 può essere trattata come:

**FUNCTIONAL PASS + VISUAL FIDELITY PASS (snapshot harness).**

Resta obbligatorio il manual review sul runtime Docker prima del release gate finale.
