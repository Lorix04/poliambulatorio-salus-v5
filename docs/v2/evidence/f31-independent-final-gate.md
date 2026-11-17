# F31 — final gate indipendente

Data: 2026-09-19. **PASS — APPROVATA PER L’INTEGRAZIONE.** Questo report
prevale sul self-audit precedente in `f31-ui-core.md`. Non è un gate F32 o una
certificazione WCAG. Il final gate chiude con 0 BLOCKER e 0 MAJOR dopo la
risoluzione verificata dei finding F31-FG-001 e F31-FG-002.

## A. Precheck

| Controllo | Esito verificato prima delle modifiche |
|---|---|
| Branch | `feat/v2-31-ui-core` |
| HEAD candidata | `5ee87544f16c5b644e860c83060fea6725e7ab1c` |
| v2 | `bc2713a0d188c2a18ad889c5cc47aa5be041499a` |
| Ancestry | `git merge-base --is-ancestor v2 HEAD`: exit 0 |
| Commit candidati | `fe249a0`, `861f405`, `5ee8754`, con i tre subject attesi |
| Tree iniziale | Pulito, inclusi untracked |
| main e v1.0.0 dereferenziato | `32e2168917d030d8e7fd8b41e3dc6827a11ae275` |
| RC1 dereferenziato | `0aeb4184ba0da1168fd257899702b75219a7886e` |
| SQLite, backup, seed | SHA-256 coincidenti con la baseline, riportati in P |

`v1.0.0` è annotato: l'object ID del tag è distinto dal commit e non è una
divergenza della baseline. Nessun reset, stash, installazione, migrazione,
seed, modifica database o operazione Docker distruttiva.

## B. Diff completo e classificazione

Esaminato `v2..5ee8754`, 27 file. Le righe seguenti inventariano ogni file.
Nessuna modifica runtime backend, Identity/authorization server, schema,
migrazioni, requirements/lock, Nginx/Compose o V1. **Scope backend: PASS.**

| File relativo al repository | Classificazione |
|---|---|
| `docs/v2/README.md` | Documentazione: stato F31 |
| `docs/v2/evidence/f31-ui-core.md` | Documentazione: self-audit, ora superseded dal presente gate |
| `docs/v2/frontend-architecture.md` | Documentazione: router, shell, lifecycle |
| `docs/v2/roadmap.md` | Documentazione: avanzamento F31 |
| `docs/v2/test-plan.md` | Documentazione: piano test/frontend smoke |
| `docs/v2/traceability-matrix.md` | Documentazione: claim F29/F31 |
| `docs/v2/ui-mockup-catalog.md` | Documentazione: copertura visuale dichiarata |
| `docs/v2/ui-redesign-impact-plan.md` | Documentazione: stato e GAP-02 |
| `frontend/v2/identity.css` | Frontend: entry degli stylesheet |
| `frontend/v2/index.html` | Frontend: bootstrap SPA; rimozione pannelli precedenti |
| `frontend/v2/js/api-client.mjs` | Frontend: fetch, lifecycle e cataloghi |
| `frontend/v2/js/app.mjs` | Frontend: composition, sessione, route guard |
| `frontend/v2/js/auth-pages.mjs` | Frontend: login e account recovery/activation/reset |
| `frontend/v2/js/components.mjs` | Frontend: componenti condivisi |
| `frontend/v2/js/identity-controller.mjs` | Frontend: import ApiError mancante |
| `frontend/v2/js/patient-pages.mjs` | Frontend: Patient Portal |
| `frontend/v2/js/reception-pages.mjs` | Frontend: Reception e booking condiviso |
| `frontend/v2/js/router.mjs` | Frontend: route, history, listener e abort |
| `frontend/v2/js/scheduling-appointments.mjs` | Frontend: stato slot e idempotency |
| `frontend/v2/js/shells.mjs` | Frontend: Auth/Staff/Patient e overlay |
| `frontend/v2/styles/base.css` | Frontend: fondazioni CSS e focus |
| `frontend/v2/styles/components.css` | Frontend: componenti CSS |
| `frontend/v2/styles/pages.css` | Frontend: composizioni e sticky |
| `frontend/v2/styles/shells.css` | Frontend: shell e responsive |
| `frontend/v2/styles/tokens.css` | Frontend: token canonici e alias |
| `tests_v2/frontend_ui_core.test.mjs` | Test frontend, prevalentemente controller/statici |
| `tests_v2/test_deployment.py` | Test contratto form e submit; nessun runtime backend |

Il commit del gate aggiunge questo report e `tests_v2/frontend_gate_f31.test.mjs`,
corregge file frontend già sopra elencati e aggiorna le qualificazioni documentali.

## C. Analisi dei due failure precedenti

Il precedente self-audit registra 426 PASS e due failure su 428 test:

1. `test_sensitive_frontend_forms_do_not_fall_back_to_query_strings` cercava
   quattro form statici nel vecchio HTML. Il nuovo renderer li crea via JS.
   L'adeguamento precedente controllava solo `preventDefault`, perdendo il
   requisito difensivo `method=post`. Il gate aggiunge `method: "post"` ai due
   builder auth e rende nuovamente esplicita tale asserzione.
2. `test_openapi_snapshot_and_common_error_contract_are_current`: drift della
   `.venv-v2` locale rispetto alla toolchain bloccata. La schema versionata è
   invariata rispetto a v2; il confronto indipendente in immagine bloccata passa.

Il reflog conserva `e038c68` e gli amend `abc758f`, `5ee8754`. Il diff
`e038c68..5ee8754` identifica esattamente i file modificati dopo la prima
candidata usata nella campagna documentata:

- `docs/v2/evidence/f31-ui-core.md`;
- `tests_v2/test_deployment.py`;
- `tests_v2/frontend_ui_core.test.mjs`;
- `frontend/v2/styles/tokens.css`.

Quindi non erano soltanto test/docs: cambiarono anche gli alias CSS frontend.
Non cambiò runtime backend; OpenAPI non ha delta. Il conteggio storico proviene
dall'evidence precedente, non da una nuova full run. **Nessuna ragione per
rieseguire centinaia di test backend in questo gate.**

## D. Single-role

**PASS.** Ricerca nel frontend corrente: nessun picker/selector, Cambia ruolo,
eligible_roles, auth/context, ROLE_SELECTION_REQUIRED o ruolo secondario.
La label ruolo è passiva; il menu account offre soltanto logout. La landing
deriva dal ruolo restituito dal server. Non alterati riferimenti storici RC1.

## E. Auth/router/lifecycle

Tre login distinti, refresh/session restoration, history back/forward e guardia
cross-context verificati su server HTTP sintetico isolato. Staff su route
Administration torna al proprio landing; Administration mostra soltanto
conferma del contesto e logout, senza navigazione clinica. Nessun passaggio di
selezione ruolo. Mismatch credenziali resta responsabilità dell'Identity F30:
non è stata ripetuta la campagna backend né simulata una prova del suo deny.

Corretto logout: non eredita più il segnale abortito della pagina. I controller
Reception/Patient/scheduling e il client con signal sono creati per route.
Risposte arrivate dopo abort sono rigettate prima di modificare store o stato;
le navigazioni avviate da pagine obsolete non hanno effetto. Gli overlay sono
chiusi a ogni route change. Router con destroy dei listener, validazione del
contesto pubblico e gestione fail-closed di parametri malformati.

Resta la race fra ricerche successive nella **stessa** pagina Reception
patients/agenda (M5 sotto): l'abort di route non basta a ordinarle.

## F. Reception

**FAIL funzionale.** Sono presenti today/agenda, ricerca/dettaglio paziente,
contatti, invito/revoca, booking, prima disponibilità, conferma, dettaglio e
check-in. Corrette capability inesistenti `appointment.read` della navigazione
con `appointment.manage`, già richiesta dal contratto Reception.

Il dettaglio/check-in ora carica il paziente usando il binding del dettaglio
Appointment e mostra nome/DOB anche nella conferma. Nessun ID manuale. Il
risultato di consegna invito viene letto da `delivery_succeeded`, senza
dichiarare invio riuscito quando è falso; riferimenti asincroni a currentTarget
resi stabili, conferma revoca visibile, validazione contatti attivata.

Booking: reset review/slot quando cambiano input, selezione nulla gestita,
review con paziente/DOB e professionista autorizzato, input bloccati durante
submit, key stabile per stesso payload, diversa per paziente/payload nuovo,
una sola submission pendente, slot consumato dopo successo. Non si spaccia più
uno stepper decorativo per wizard completo. Paginazione e workflow appuntamento
sono chiusi dalle implementazioni e dalle prove riportate in M.

## G. GAP-02

**PASS come contenimento accettato.** Browser: creazione paziente disabilitata,
avviso esplicito, nessun UUID richiesto né organizzazione hardcoded. Header
senza organizzazione inventata. La proiezione dello scope resta F32.

## H. Patient Portal

**PASS funzionale.** Home, own appointments/booking, dettaglio,
referti/documenti, profilo e privacy usano i contratti esistenti. Booking own
omette patient_public_id e non mostra selector. Profilo modifica solo recapiti;
anagrafica resta read-only. UUID, hash e storage path non sono stampati.

Referti: aggiunto controllo dello stato e filtro versioni FINAL/AMENDED;
ENTERED_IN_ERROR mostra avviso senza body/allegati, anziché nascondere la
revoca del referto. Download segue abort/401/timeout. Tipo referto e codici
ruolo/purpose non vengono stampati grezzi. Il motivo specifico del consenso
richiede ancora una presentazione descrittiva migliore (MINOR).

Cancellazione e spostamento Patient non vengono offerti entro 24 ore
dall'appuntamento; il server continua a rivalidare. Nessuna nuova regola di
autorizzazione client.

## I. Security/privacy

**Controlli mirati PASS, approvazione complessiva sospesa.** Nessun localStorage,
sessionStorage, IndexedDB o cookie letto/scritto dal frontend. Nel browser di
test: entrambi gli storage vuoti. Cookie HttpOnly confermato nel codice backend
immutato; il server sintetico non dimostra le proprietà del cookie reale.

CSRF resta in memoria; fetch include cookie/CSRF come prima, ora con no-store.
Logout invalida store e route, chiude overlay e rimuove il contenuto prima
dell'attesa server; in caso di failure non dichiara revoca riuscita. Download
abortito non restituisce blob. Test negativi su login tardivo e 401 tardivo
impediscono di ripristinare o invalidare erroneamente un account successivo.
Authorization resta server-side. Nessuna mutazione a dati reali durante il gate.

## J. Accessibilità e responsive

**PASS dello smoke richiesto, non certificazione WCAG 2.2 AA.**

| Campione browser | Viewport | document scrollWidth | Esito |
|---|---|---|---|
| Patient login | 390×844 | 375 (scrollbar) | nessun overflow; form leggibile |
| Patient home | 390×844 | 375 (scrollbar) | bottom nav leggibile, contenuto scorrevole |
| Reception agenda | 390×844 | 390 | off-canvas e tabella/card |
| Reception pazienti | desktop | viewport | pagina 1 con 25 record, pagina 2 con il record 26, ritorno a pagina 1 |
| Reception appuntamento/booking | desktop | viewport | azioni per capability/stato, mutation aggiornata, 26 pazienti nei cataloghi, slot/review stale rimossi |
| Patient appuntamenti/dettaglio | desktop | viewport | pagina 2 raggiungibile; spostamento e annullamento presenti nella finestra consentita |
| Patient dettaglio | 390×844 | 390 | nessun overflow orizzontale |
| Patient home | 1440×900 | 1440 | composizione desktop |
| Reception today | 1440×900 | 1440 | sidebar e tabella desktop |

Fixture soltanto sintetiche su HTTP locale, fuori repository; nessun DB.
Screenshot ispezionati, non aggiunti al repository. Non è pixel comparison.
Console browser: nessun errore; nessun request loop o render stale osservato.
La prova di refresh è stata ripetuta disabilitando la cache del banco statico
dopo averne sostituito l'handler: la prima prova aveva HTML fallback nella cache
API e non è stata conteggiata come PASS.

Verificati error summary focalizzato e aria-describedby verso errori inline,
drawer con Tab/Shift+Tab confinato, Escape e ripristino focus, chiusura drawer
su history, off-canvas non focalizzabile da chiuso, Escape con ritorno al trigger.
Dialog nativo nominato e gestione errori async; focus trap condivisa esplicita.
Stati testuali, reduced motion e target principali 44px presenti. CTA Patient
non sticky sotto bottom nav. Non effettuata certificazione di tutti i controlli,
contrasti, screen reader o device: rimangono F33.

## K. Feature invention

Nessun waitlist, messaging, reminder, MFA, bulk-read, campo clinico, nuovo enum
backend o API timeline inventato. Cataloghi, azioni appuntamento ed endpoint
usati sono già presenti nel contratto. Le viste aggregate percorrono tutte le
pagine autorizzate e deduplicano per `public_id`; nessun totale globale deriva
più da una pagina parziale.

## L. Test mirati

- Frontend V2 completo: **44/44 PASS**, inclusi i test comportamentali
  (`frontend_gate_f31.test.mjs`) per logout/CSRF, risposta login tardiva, 401
  tardivo, download abortito, key/fingerprint, doppio submit, slot stale,
  paginazione, deduplica, azioni appuntamento e mutation stale.
- Syntax `node --check` su tutti gli ES Modules: PASS.
- OpenAPI: confronto strutturale read-only nell'immagine
  `salus-v2-app:rc1-eval`, ID
  `sha256:5f3e8a87bb59cde7533713a4566b31f426fedccfabaad43e7c530fc5474ed2e8`:
  PASS; nessuna connessione DB e nessuna rigenerazione file.
- Contratti form POST/MIME/handler: verifica mirata, senza fixture DB.
- Diff whitespace, scope, secret/storage/feature scan, artifact e hash V1:
  verificati prima del commit; nessun ZIP/mockup/output browser aggiunto.
- Full backend V2/V1 non rieseguito: nessun runtime backend modificato.

## M. Finding e correzioni

| ID | Stato | Evidenza di chiusura |
|---|---|---|
| F31-FG-001 — paginazione incompleta | **RESOLVED** | Primitive condivise per normalizzazione e raccolta pagine; controlli avanti/indietro per liste Reception e Patient; cataloghi, home e drawer raggiungono tutte le pagine; reset pagina su search/filter; deduplica per `public_id`; test con 26 record e smoke 25+1. |
| F31-FG-002 — azioni appuntamento perse | **RESOLVED** | Dettagli Reception espongono check-in, spostamento, annullamento e no-show solo quando stato, capability e finestra temporale lo consentono; Patient espone spostamento/annullamento nel limite canonico; mutation con ETag, motivo e refresh dello stato; nessuna nuova API. |

Il lavoro Doctor, Nurse, Auditor, Health Manager e Administration resta il GAP-02
esplicitamente assegnato a F32. Il gate F31 non lo tratta come regressione del
perimetro Authentication/Reception/Patient autorizzato e non anticipa F32.

Il hardening conserva inoltre logout con signal indipendente e pulizia stato,
controller per-route, risposta tardiva scartata, overlay chiusi su navigazione,
focus trap/Escape/ripristino focus, fingerprint e chiave idempotente per tentativo,
doppia submission coalescente, invalidazione slot/review dopo ogni cambio filtro,
error summary accessibile, sidebar off-canvas e download nel lifecycle corretto.

**Verdetto finding: 0 BLOCKER, 0 MAJOR.** Le osservazioni editoriali e la
certificazione completa responsive/accessibilità/visual regression restano F33.

## N–O. Merge

Gate verde e integrazione autorizzata. Il commit di hardening e il merge `--no-ff`
sono attestati nel resoconto finale, dove sono disponibili gli hash non ancora
noti durante la redazione di questa evidenza. Branch F31 da conservare.

## P. Ref e artefatti protetti

- v2: `bc2713a0d188c2a18ad889c5cc47aa5be041499a`;
- main / v1.0.0 commit: `32e2168917d030d8e7fd8b41e3dc6827a11ae275`;
- RC1 commit: `0aeb4184ba0da1168fd257899702b75219a7886e`;
- SQLite SHA-256: `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811`;
- backup SHA-256: `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35`;
- seed SHA-256: `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B`.

HEAD finale e clean state vengono attestati dopo il commit nel resoconto finale,
evitando un hash autoreferenziale in questo file.

## Q. Confine fase

F32 non iniziata. Nessun push, tag, RC2, modifica backend/schema/database o
installazione dipendenze. Il completamento F31 resta sul branch dedicato.

**F31 FINAL GATE PASS — APPROVATA PER L’INTEGRAZIONE.**
