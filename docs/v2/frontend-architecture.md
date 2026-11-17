# Architettura frontend V2

> **F33 implementation e self-audit: PASS.** Vedi
> [evidence F33](evidence/f33-final-validation.md). Il final release gate
> indipendente resta separato.

**CURRENT POST-RC1 IMPLEMENTATION — F33 SELF-AUDITED.** F30 ha completato il runtime auth,
F31 design system e flussi Reception/Patient, F32 i workspace Doctor, Nurse,
Auditor, Health Manager e Administration. F33 ha completato il gate esteso
responsive/accessibilità e la regressione candidata. [ADR-021](adr/ADR-021-single-role-account-contexts.md),
[design system](ui-design-system.md), [catalogo pagine](ui-mockup-catalog.md)
e [inventario/gap](ui-redesign-impact-plan.md) sono i riferimenti di destinazione.

## Runtime F33

Il frontend V2 vive in `frontend/v2`, distinto dalla V1 protetta. Usa Vanilla JS
ed ES Modules, un entry HTML, CSS e controller per dominio. `router.mjs` gestisce
route, history, guardia del ruolo assegnato e abort al cambio pagina;
`components.mjs` e `styles/` implementano componenti e token condivisi;
`shells.mjs` implementa AuthShell, StaffShell, PatientShell e AdministrationShell.
F32 aggiunge le applicazioni Clinical, governance e Administration; quest'ultima
non espone navigazione o corpi clinici.
Il ruolo selezionabile, pending password e switch RC1 sono rimossi. Il ruolo è
reso soltanto come testo passivo.
Bootstrap/Chart.js della V1 non descrivono dipendenze attualmente caricate dalla V2:
F29 non ne introduce e il redesign non richiede grafici ornamentali.

## Composizione

Restano Vanilla JS/ES Modules, senza React, Vue, Svelte o nuove dipendenze implicite.
La composizione F32 è versionata nei seguenti moduli:

- `styles/tokens.css`, `base.css`, `components.css`, `shells.css`, `pages.css`;
- `js/router.mjs`, `components.mjs`, `shells.mjs`, `auth-pages.mjs`;
- `js/reception-pages.mjs` e `patient-pages.mjs`, sopra i controller esistenti;
- `js/clinical-pages.mjs`, `governance-pages.mjs` e
  `administration-pages.mjs` per le aree F32;
- `api-client.mjs`, session store e controller di dominio restano condivisi.

Le 53 immagini sono composizioni di famiglie condivise, non 53 implementazioni
indipendenti. La mappa componenti e gli stati sono nel design system.

## Routing e account

`/patient/login`, `/staff/login` e `/administration/login` hanno UI distinte e
Identity condivisibile. Il server verifica il contesto e restituisce l'unico
ruolo corrente, capability e workspace consentito. Nessun picker, switch,
`eligible_roles` o retry della password con ruolo selezionato.
Nome/ruolo/organizzazione sono informazioni passive: usare proiezioni autorizzate,
senza inventare valori quando il DTO RC1 non li contiene.

Il fallback Nginx esistente serve `index.html` ai deep link e gli asset usano
path assoluti dalla stessa root. Il router F31 deriva il workspace esclusivamente
dal ruolo restituito dal server; una route incompatibile torna al landing canonico.
Le capability filtrano solo gli affordance: il backend resta il security boundary.
Administration non contiene menu Patient/Appointment/Encounter/Report né corpi clinici.

## Stato e lifecycle

Cookie Session HttpOnly; CSRF e dati UI solo in memoria. Vietati token,
password e dati clinici in localStorage/sessionStorage. Reload ripristina il
contesto tramite GET /api/v2/auth/session. Logout, revoca, expiry e cambio pagina
ripuliscono dati pertinenti, abortiscono richieste e ignorano risposte obsolete.
Reassignment amministrativo revoca tutte le sessioni: nuovo login, nessun trasferimento.

Ogni pagina possiede loading/empty/error/denied/ready e cleanup. Il contesto paziente
proviene dalla proiezione backend autorevole dell'Encounter, non da join browser di
UUID indipendenti. F32 chiude GAP-01 prima di rendere operative le mutation cliniche.

## Client, accessibilità e verifica

Il client comune conserva CSRF, ETag/If-Match ed envelope errori. F31 aggiunge
timeout di 15 secondi e AbortSignal per il lifecycle della route. Il controller
booking conserva la stessa Idempotency-Key dopo un errore e la azzera dopo commit
o nuova selezione. Nessun command non idempotente viene ritentato automaticamente.
Render testo con textContent, error summary con link ai campi, focus visibile,
dialog con Escape/trap/restore, live region non invasive e reduced motion.

Il baseline F31 include skip link, landmark, focus route, error summary, dialog e
drawer con chiusura/ripristino focus, off-canvas e tabelle/card responsive.
Responsive completo, contrasto e tecnologie assistive restano gate F33.
Safety banner, touch target e viewport sono definiti nel
[design system](ui-design-system.md). Validazione F33 con keyboard, reflow,
contrasto, screenshot e test negativi; le evidenze F25 restano storiche.
La sequenza F30–F33 è nel [piano di impatto](ui-redesign-impact-plan.md).

## Post-RC2 — F34 Tailwind foundation

F34 aggiunge Tailwind CSS 4 come **tooling build-time**, non come framework
runtime. `frontend/v2/styles/tailwind.input.css` importa theme/utilities con
prefisso `tw:` e omette Preflight; l'output statico versionato è
`tailwind.generated.css`, caricato dopo i fogli semantici esistenti tramite
`identity.css`. Nessun componente F31/F32 è migrato in F34 e nessuna classe
`tw:*` è ancora richiesta per il rendering RC2.

Il browser continua a ricevere `index.html`, ES Modules e CSS statico dalla
stessa immagine Nginx. Node/Tailwind restano strumenti locali/CI e non sono
copiati dal `Dockerfile.frontend`.

## Post-RC2 — F35 Salus Design System

F35 mantiene l'architettura runtime F34 e aggiunge un contratto visuale unico.
`styles/tokens.css` contiene i token semantici di brand, superfici, stati,
tipografia, spacing, radius, focus, elevation, layout, layering e motion. I fogli
semantici esistenti consumano questi token senza cambiare la loro API classi.

`tailwind.input.css` espone lo stesso vocabolario con `@theme static`, così F36+
può adottare progressivamente utility `tw:*` senza creare una seconda palette.
Preflight resta omesso e nessun framework runtime viene introdotto. Decisione:
[ADR-023](adr/ADR-023-salus-design-system-token-contract.md).

## Post-RC2 — F36 Asset System

F36 mantiene il runtime Vanilla JS/ES Modules e aggiunge un layer asset locale.
`assets/brand/salus-mark.svg` è il mark canonico usato da `brand()` e dal favicon;
la parola Salus resta testo reale. `assets/illustrations/` contiene la selezione
trasparente ricostruita dai mockup CURRENT, congelata con SHA-256 ma non ancora
posizionata nelle pagine Authentication.

`js/icons.mjs` rende un subset SVG locale coerente per shell e componenti condivisi.
Non vengono caricati CDN, icon font o pacchetti runtime. Licenza/provenienza sono
versionate in `assets/icons/lucide/`. F36 non aggiunge font binaries e conserva lo
stack tipografico F35. Vedi [ADR-024](adr/ADR-024-local-asset-and-icon-system.md).

## Post-RC2 — F37 Authentication

F37 aggiunge `styles/authentication.css` come layer visuale dedicato alle route
pubbliche, caricato dopo i fogli condivisi F35. `authShell()` riceve ora anche una
`variant` (`login`, `activate`, `recovery`, `reset`) e compone story/artwork locali
senza cambiare router, session store o identity controller.

`auth-pages.mjs` conserva i tre `account_context` fissi e gli stessi metodi Identity;
aggiunge solo presentational controls (icone, password visibility, conferma password)
e companion state truthful. Activation/reset continuano a inviare token + password;
recovery continua a inviare soltanto e-mail e usa la risposta generica anti-enumeration.
Vedi [ADR-025](adr/ADR-025-authentication-visual-composition.md).

## Post-RC2 — F38 Global Shell

F38 consolida `shells.mjs` come contratto unico per le aree autenticate. Patient
usa le cinque route già esistenti in una top navigation desktop che diventa bottom
navigation compatta; Staff e Administration condividono header, account context e
una sidebar capability-aware che sotto `64rem` diventa off-canvas. Il footer è
persistente a livello shell e non viene duplicato dalle pagine.

Il notification drawer continua a usare esclusivamente `listNotifications()` e
`markNotificationRead()`: non esiste bulk-read client-side e `Vedi tutte` viene
reso solo dove il router espone già la relativa pagina. Il menu account mostra
identità/ruolo/organizzazione passivi e soltanto `Esci`; i controlli mockup privi
di route/contratto non vengono inventati. Listener document-level del Patient
account menu sono legati all'`AbortSignal` della route.

Le regioni globali usano header/footer nativi e navigation landmark etichettati;
mobile Staff mantiene Escape/focus containment dell'off-canvas. Decisione:
[ADR-026](adr/ADR-026-global-shell-composition.md).

## Post-RC2 — F39 Patient Portal

F39 separa definitivamente la presentazione Patient dalla Reception. `patient-pages.mjs`
possiede Home, Profile, Report detail e il nuovo booking Patient dedicato;
`workflow-pages.mjs` mantiene le route Appointment/Reports/Privacy che condividono
controller e componenti di dominio, ma con composizione Patient-specifica.

Il controller Scheduling resta l'unica fonte dello slot selezionato e della chiave
idempotente di booking. Il Patient frontend non riceve né invia un patient selector.
Report e Privacy consumano soltanto proiezioni già autorizzate; le informazioni non
presenti nel DTO vengono omesse. `styles/pages.css` aggiunge il layer visuale F39
usando esclusivamente token semantici F35 e breakpoint compatibili con la shell F38.
Decisione: [ADR-027](adr/ADR-027-patient-portal-content-composition.md).
