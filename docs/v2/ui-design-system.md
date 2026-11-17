# Salus UI design system — F35

**CURRENT POST-RC2 DESIGN-SYSTEM CONTRACT.** F35 consolida il contratto F29/F31/F32
in un unico vocabolario semantico runtime (`styles/tokens.css`) e lo espone anche
alla toolchain Tailwind F34 tramite `@theme static`, senza cambiare il rendering
delle schermate RC2. Vedi [ADR-023](adr/ADR-023-salus-design-system-token-contract.md)
e [evidence F35](evidence/f35-design-system.md).
Autorità Identity: [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Il [catalogo dei 53 visual](ui-mockup-catalog.md) è riferimento estetico; solo
repository, policy e decisioni esplicite definiscono comportamento e permessi.

## F35 source of truth

- **Runtime:** `frontend/v2/styles/tokens.css` è la sorgente canonica dei token.
- **Componenti:** `base.css`, `components.css`, `shells.css` e `pages.css` consumano
  token semantici; niente seconda palette hard-coded nei componenti.
- **Tailwind:** `tailwind.input.css` mappa gli stessi token con `@theme static`;
  utility prefissate `tw:` e Preflight OFF.
- **Breakpoint:** 48rem compact/mobile, 64rem staff-shell; i media query RC2 restano
  invariati finché non vengono migrati esplicitamente in una fase successiva.
- **Focus:** 3px con offset 3px e colore information/focus; F35 lo tokenizza senza
  indebolirlo.
- **F35 visual gate:** nessuna differenza intenzionale sulle schermate correnti.

## Tokens

| Token | Valore | Uso |
|---|---|---|
| primary | `#126B5B` | azioni principali e selezione |
| strong | `#0B5146` | enfasi/hover |
| light-surface | `#E8F4F1` | contesto e superfici leggere |
| background | `#F5F7F7` | canvas |
| card | `#FFFFFF` | superfici |
| border | `#DDE5E3` | separatori; non unico indicatore interattivo |
| text | `#162521` | testo primario |
| secondary | `#5F6F6A` | testo secondario |
| success | `#247A52` | successo, sempre con testo |
| warning | `#A45A00` | avvisi, testo e icona |
| danger | `#B42318` | errori e azioni distruttive |
| information | `#1769AA` | informazioni |

### Scale strutturali F35

| Famiglia | Contratto |
|---|---|
| spacing | `4, 8, 12, 16, 24, 32, 48px` (`--space-1`…`--space-7`) |
| radius | control `8px`, card `12px`, panel `16px`, pill `99rem` |
| controls | altezza minima `44px` (`--control-height`) |
| focus | `3px` + offset `3px`, colore `#1769AA` |
| elevation | card / floating / drawer tokenizzati, nessuna ombra ad-hoc nei componenti normalizzati |
| layout | header `64px`, sidebar `240px`, content max `1216px` |
| breakpoint | compact `48rem`, shell `64rem` |
| layering | clinical 10, header 20, popover 30, sidebar 35, drawer 41, skip-link 1000 |
| motion | fast `180ms ease`, skeleton `1.4s ease-in-out`; reduced-motion resta autorevole |

Healthcare enterprise UI sobria, densa ma calma. Le superfici applicative non
usano effetti decorativi gratuiti; eventuale shading dentro illustrazioni/asset
brand appartiene a F36+ e non crea un secondo sistema di componenti. F35 non
bundla ancora Inter: lo stack runtime resta `Inter` se disponibile con fallback
system-ui; il font locale è responsabilità F36. Gerarchia tipografica leggibile
e spaziatura coerente a multipli di 4/8 px restano la convenzione di composizione.
Bordi leggeri non sostituiscono il contrasto necessario ai controlli.
Non derivare token da pixel, testi corrotti o decorazioni accidentali delle immagini.

## Shell e navigazione

AppShell gestisce router, titolo pagina, landmark, focus, stato sessione e cleanup.
StaffShell usa header circa 64 px e sidebar circa 240 px su desktop, voci filtrate
per capability UX, ruolo assegnato passivo e contesto organizzativo autorizzato.
Reception, Doctor, Nurse, Auditor e Health Manager condividono la shell con
navigation config distinta, senza consentire navigazione ad altri ruoli.

PatientShell ha top navigation semplice (home, appuntamenti, referti, profilo,
privacy), spazi maggiori, azioni comprensibili e nessuna sidebar staff. La home
compone dati own autorizzati; non crea un nuovo backend dashboard implicito.

AdministrationShell è visivamente affine ma dichiara Administration/account
privilegiato. Espone solo account, assegnazione amministrativa, revoca sessioni e
sicurezza autorizzata. Non contiene navigazione Patient, Appointment, Encounter,
Report clinico né corpi clinici. Health Manager resta nella StaffShell.

AuthShell declina i tre accessi `/patient/login`, `/staff/login`,
`/administration/login`; activation/recovery/reset hanno lo stesso linguaggio
visivo del contesto. Identità e ruolo sono confermati dal server, mai dall'URL.
Nessuna schermata di selezione o menu di cambio ruolo. Esempio passivo:
«Laura Rossi / Reception / Centro Salus». Non inventare nome/sede mancanti nei DTO.

## Architettura componenti Vanilla JS / ES Modules

| Componente | Contratto e riuso |
|---|---|
| Tokens / layout primitives | CSS custom properties; spacing, type, surface, breakpoints condivisi |
| AppShell / StaffShell / PatientShell / AdministrationShell | lifecycle pagina, landmark e navigazione; nessun framework nuovo |
| Header / AccountMenu | ruolo passivo, logout; settings/password solo se supportati |
| Sidebar / OffCanvas | active link semantico, tastiera, focus e chiusura su navigazione |
| DataTable / CardList / Filters | intestazioni associate, ordinamento/filtri soltanto server-supported, nessun conteggio parziale spacciato per totale |
| SummaryList / Card | dettaglio leggibile, stato/label persistenti e campi minimizzati |
| FormControls / ErrorSummary | label, hint, error link al campo, valori preservati quando sicuro |
| Alert / StatusBadge | testo e icona, mai colore solo; stati di dominio canonici |
| ConfirmationPanel | riepilogo prima del submit distinto dal successo dopo commit |
| Modal | nome accessibile, focus iniziale sicuro, trap, Escape/restore, conferma esplicita |
| Drawer | notifiche own; su mobile non copre focus né safety context necessario |
| Pagination | link/cursori canonici, conteggi del server, gestione ultima pagina |
| Skeleton / EmptyState / ServiceError | caricamento distinto da zero risultati; retry esplicito |
| BookingWizard / SlotList | engine UI condiviso Reception/Patient; Patient derivato dal binding, idempotency key stabile per tentativo |
| PatientSafetyBanner / ClinicalWorkspace | identità e Encounter autorevoli, tabs e azioni legate allo stesso contesto |
| ReportEditor / VersionList / DocumentList | draft/final/amendment, ETag, provenance, download autorizzato |
| SessionExpiry / UnsavedChanges | scadenza server-side; nessun keepalive automatico che estenda sessioni inattive |

53 visual non sono 53 pagine bespoke: stima progettuale di 10–12 famiglie di
composizione (auth, worklist, ricerca, dettaglio, form, booking, clinical,
report, governance, account, overlay/stati). Varianti A/B, step e stati usano gli
stessi componenti. Nessuna percentuale di riuso è dichiarata come misurata.

## Patient safety

Per Doctor/Nurse: identità Patient, DOB e contesto Encounter corrente sempre
visibili durante lettura/scrittura; includere stato e dati di visita autorizzati.
La proiezione deve provenire da un binding backend autorevole Encounter→Patient,
minimizzato per relazione/participant/task e auditato secondo policy. È GAP-01,
non una proprietà già disponibile nel DTO RC1. Non combinare UUID indipendenti
in browser e non consentire scritture cliniche con contesto non risolto.

Durante navigazione annullare/ignorare response obsolete, azzerare dati del
paziente precedente, confermare l'abbandono di modifiche non salvate e verificare
che banner, editor, allegati e mutation abbiano lo stesso target. Warning allergie
con icona e testo, UNKNOWN distinto da KNOWN_ABSENT. Non diagnosticare da colori
o valori illustrativi. Referti finali immutabili; correzioni con base/versione e
motivo, nessun autosave/rich text presunto dai visual.

## Responsive e accessibilità

Target WCAG 2.2 AA, non certificazione. Verificare 390×844, 768×900 (anche 768×1024),
1024×768, 1440×900 e reflow 320 CSS px. Sotto la larghezza utile la sidebar staff
diventa off-canvas; Patient conserva navigazione semplice. Controlli touch target
44×44 CSS px come obiettivo coerente con il repository. Nessun overflow orizzontale
del documento; tabelle adattate a card con label o wrapper localizzato accessibile
solo quando la bidimensionalità è indispensabile. Form/CTA e overlay restano usabili.

Focus visibile e non coperto da sticky header/banner/footer, skip link, ordine DOM
logico, title/headings/landmarks univoci. Modal e drawer modali rendono inerte il
background, ripristinano focus e hanno close esplicito. Error summary focalizzato
dopo submit invalido, `aria-invalid`/`aria-describedby`, live region non ridondanti.
Skeleton decorativi non annunciati individualmente; busy/loaded annunciati.
Tastiera, screen reader, zoom, contrasto, reduced motion e contenuti lunghi sono
gate F33. Le verifiche F25 descrivono HISTORICAL RC1, non il redesign.

## Sicurezza, privacy e stati

Capability UI sono affordance, mai enforcement. Il backend conserva least
privilege, deny-by-default, ownership, Organization/Location, CareRelationship,
field policy e 404 masked. SYSADMIN non ottiene accesso clinico per soddisfare
un mockup. Query/contatori e opzioni di provisioning richiedono DTO autorizzati.

Nessun dato clinico, password, session token o CSRF in local/sessionStorage;
nessun token in URL, log o referrer. Cookie HttpOnly e CSRF in memoria; mantenere
CSP/no-store. Su logout/scadenza/revoca svuotare cache sensibili, abortire fetch
e invalidare controller. Riapertura pagina e session restore rivalidano il contesto.

Ogni pagina definisce loading/ready/empty/error/denied/session-expired. Ogni
mutation definisce validating/submitting/success/conflict/error; 409/412 richiedono
refresh/revisione senza sovrascrittura automatica. 404 masked non conferma dati
nascosti. No retry automatico dei command non idempotenti. Recupero password
risponde genericamente; activation/reset non creano una sessione.
Notifiche sono own-only e minimizzate, audit export resta JSON; niente nuove
capability, consensi editabili, CSV, reminder o waitlist impliciti.

## F36 — asset e iconografia

Il design system F35 ora dispone di un asset layer locale: mark Salus SVG, favicon,
illustrazioni auth curate e iconografia SVG condivisa. Il wordmark rimane testo;
le icone funzionali non sono immagini generate e non usano più caratteri Unicode
come sostituti visuali. Le icone decorative ereditano `currentColor`; i controlli
interattivi mantengono il proprio nome accessibile sul button/link.

Le grandi illustrazioni non entrano nel layout fino a F37. F36 non introduce font
binari e conserva le metriche tipografiche F35, evitando di mescolare una modifica
di font con la curation degli asset. Riferimento: [ADR-024](adr/ADR-024-local-asset-and-icon-system.md).

## F37 — Authentication composition

F37 applica il contratto visuale F35 e gli asset F36 alle sei superfici auth. Le
illustrazioni sono decorative (`alt=""`/`aria-hidden`) e non sostituiscono testo o
stato. Form control e CTA restano HTML reali; mail/lock/eye/key/arrow usano il subset
SVG locale. Su viewport compatti story e artwork vengono rimossi dalla composizione,
ma non dal significato funzionale: form, assistance, error summary e link restano
usabili.

Il mockup è reference visuale, non sorgente di nuovi dati. Per questo activation e
reset mantengono il codice richiesto dal contratto corrente e gli stati `Richiesta
ricevuta` / `Password aggiornata` sono mostrati solo dopo una risposta positiva.
Riferimento: [ADR-025](adr/ADR-025-authentication-visual-composition.md).

## F38 — Global Shell

F38 applica il design system alle regioni globali autenticate. Header desktop
`4.75rem`, sidebar `14.5rem`, active navigation con superficie Salus light e barra
primaria, account popover flottante e notification drawer laterale usano soltanto
token semantici F35 e icone locali F36. Nessuna nuova palette hard-coded viene
introdotta.

A `max-width: 63.99rem` la sidebar Staff/Administration diventa off-canvas e la
navigazione Patient diventa una bottom bar a cinque destinazioni. Le destinazioni
sono le stesse del desktop: il responsive non crea un secondo information
architecture. Il contenuto pagina F39+ resta separato dal shell.
