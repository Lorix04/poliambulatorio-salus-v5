# Evidence F37 — Authentication

**Data:** 2026-09-21
**Branch:** `v2`
**Baseline F37:** F36 commit `38a8877784e6e9f7bcb4c550fafd4d4a376c01d4`.
**RC2 protetta:** tag `v2.0.0-rc2` resta su `359dd74347619e474753e07c40d3704eee9c2430`.

## Scope

F37 implementa il visual redesign delle sei superfici Authentication già esistenti:

- `/patient/login`;
- `/staff/login`;
- `/administration/login`;
- `/{context}/activate`;
- `/{context}/recovery`;
- `/{context}/reset`.

La fase usa il Salus Design System F35 e gli asset locali F36. Backend, API,
authorization, schema, sessioni, account context e single-role model non cambiano.
Decisione: [ADR-025](../adr/ADR-025-authentication-visual-composition.md).

## Screenshot protocol

Come richiesto, gli screenshot sono stati acquisiti **prima** della modifica e
ripetuti **dopo** con le stesse scene. Le evidenze sono in:

- `evidence/f37-screenshots/before/`;
- `evidence/f37-screenshots/after/`;
- `evidence/f37-screenshots/mockup-before-after.png` per il confronto CURRENT → baseline → F37;
- `evidence/f37-screenshots/after-mobile-contact.png` per il campione `390×844`.

Il browser collegato di questo runner blocca la navigazione verso localhost con
policy dell'ambiente. Per non falsificare screenshot runtime, il gate visuale usa
un **snapshot harness deterministico** con i CSS reali F37, markup/classi equivalenti
ai componenti auth e asset F36 incorporati localmente. È evidence visuale frontend,
non E2E backend. Il manual review sulla demo Docker resta obbligatorio nelle fasi
finali.

## Visual implementation

### Patient login

- marketing panel dedicato con hero copy e tre benefici;
- `auth-patient-landscape` + forme organiche F36;
- card login senza role controls;
- icone mail/lock/eye, toggle password, CTA e assistance panel;
- link activation solo nel contesto Patient.

### Staff login

- storia `Insieme per una sanità più vicina`;
- archi e campus F36;
- card con lockup Salus e bordo verticale;
- e-mail di lavoro, password e area riservata.

### Administration login

- composizione distinta da Staff/Patient;
- shield/gear e geometrie F36;
- copy `Accesso privilegiato` e `Amministrazione di sistema`;
- messaggio esplicito che l'area non espone contenuti clinici.

### Activation / Recovery / Reset

- layout dedicati coerenti con i mockup;
- password confirmation client-side per activation/reset;
- visibility toggle sulle password;
- companion panel per recovery/reset;
- gli stati di successo non vengono mostrati prematuramente.

## Deliberate mockup deltas

I mockup non riaprono F0–F33. Restano quindi intenzionali:

1. **Activation/reset:** il campo `Codice ricevuto` resta visibile perché il
   contratto corrente usa token esplicito. Non viene inventata una e-mail invitata
   server-derived assente dal DTO.
2. **Recovery:** il pannello secondario iniziale è `Dopo l'invio`, non
   `Richiesta ricevuta`; quest'ultimo compare solo dopo risposta positiva generica.
3. **Reset:** il pannello iniziale è guida sicurezza, non `Password aggiornata`;
   lo stato success viene mostrato solo dopo commit.

## Responsive and accessibility

- layout decorativi collassano sotto `64rem` e la form resta prioritaria;
- viewport evidence aggiuntiva `390×844` per tutte e sei le superfici;
- label esplicite, `autocomplete`, live region e error summary restano attivi;
- password visibility è un vero `button type=button` con accessible label;
- focus globale F35 resta invariato;
- nessun controllo ruolo è introdotto.

## Tests

`node --test tests_v2/frontend_*.test.mjs`:

- **66/66 PASS**;
- 4 nuovi gate F37 su asset composition, fixed account contexts, invarianti API e
  responsive auth stylesheet.

Il tentativo di eseguire la suite Python Identity/Authorization nel runner host
si arresta in collection perché l'ambiente non contiene `pwdlib`; non è un failure
del codice F37. F37 non modifica Python/backend.

## Fidelity correction

La prima review visuale post-F37 ha evidenziato gap reali di scala, composizione e
state rendering. Sono stati corretti senza riaprire F0–F33. Il dettaglio e gli
screenshot finali sono in [f37-fidelity-fix.md](f37-fidelity-fix.md).

## Boundary

F37 non modifica Reception, Patient Portal autenticato, Doctor, Nurse, Governance o
Administration applicativa. Queste superfici restano responsabilità di F38+.
