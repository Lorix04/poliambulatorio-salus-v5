# F32 — Independent final gate

Data: 2026-09-19. Gate distinto dal [self-audit F32](f32-clinical-governance-admin.md).
Il self-audit precedente resta evidence storica: i finding seguenti sono stati
scoperti **successivamente**, nel gate indipendente, sulla candidata
`66a160993da8c9a5953459138e5ca2ccb20b49ed`.

## Recovery e perimetro

Precheck originale PASS: branch `feat/v2-32-clinical-governance-admin`, tree
inizialmente pulito, ancestry da `v2` a
`b0e3ea1ff5b71f80602e48890c59b56c98e62f1b`. Recovery minimo: stessa HEAD,
nessun commit ulteriore, modifiche di hardening riconosciute e preservate.
Nessun reset, stash, restore, rebase o amend.

Il diff F32 copre projection/API, field policy, provisioning Staff con profilo,
workspace Vanilla JS, test, OpenAPI e documentazione. Nessun nuovo dominio,
framework, capability, dipendenza, migration o artefatto V1. Il presente
hardening non aggiunge endpoint o campi Administration. Non apre F33.

## Finding indipendenti

| ID | Severità | Causa e riproduzione | Correzione e verifica | Stato |
|---|---|---|---|---|
| F32-FG-001 | MAJOR | Auditor filtrava per email/nome/ruolo nascosti e inferiva l'esistenza di account | `q` e `role_code` richiedono `identity.user.manage`; `status` resta interrogabile perché visibile. Deny uniforme per valore esistente/inesistente. Test HTTP dedicato | RESOLVED |
| F32-FG-002 | MAJOR | Governance services richiedeva soltanto `catalog.read`, disponibile a Reception | Riusa `catalog.manage` esistente; catalogo booking `/services` ancora accessibile, governance negata; test HM positivo e Reception negativo | RESOLVED |
| F32-FG-003 | MAJOR | Patient create verificava l'esistenza ma non lo stato Organization | Richiesta Organization ACTIVE, sempre derivata dal principal; test inattiva/storica e test F32 cross-org/client override | RESOLVED |
| F32-FG-004 | MAJOR | Count e lista sessioni escludevano revoked ma non expired | Stessa query per count/pagina: non revocata, idle e absolute strettamente successivi al Clock canonico; test 26 attive, expired/revoked, uguaglianza al boundary, pagine 1/2/back e IDOR | RESOLVED |
| F32-FG-005 | MAJOR | Report detail/amendment non avevano safety banner | Risolve esclusivamente l'Encounter del binding server del Report e verifica coerenza prima di renderizzare body/banner; loading/error sostituiscono il vecchio contenuto; prove DOM browser | RESOLVED |
| F32-FG-006 | MAJOR | Finalize agiva sul draft persistito mentre l'editor mostrava testo non salvato | Opzione A: finalize disabilitata dirty; salvataggio esplicito, ETag canonico, controllo pending, conservazione testo su errore, warning navigazione/back/chiusura/logout; expiry forza pulizia. Amendment invia nuova versione con body/reason/base_version | RESOLVED |
| F32-FG-007 | MAJOR | Smoke indipendente a 390 px: tab clinici imponevano larghezza minima e overflow documento | Tab flex con wrap; stesso smoke ripetuto PASS senza overflow | RESOLVED |

Ulteriori correzioni puntuali nel medesimo hardening: cataloghi dei selettori
clinici raccolti su tutte le pagine (prima solo 100), inclusione dei codici VITAL
canonici; allergia UNKNOWN/KNOWN_ABSENT senza codice PRESENT residuo; pulsante
export Auditor ripristinato dopo await conservando il riferimento al controllo.
Nessuna nuova capacità clinica. Le prime due sono verificate anche nel browser.

## Confini riesaminati

- Reception: creazione senza UUID tecnico, scope server, Organization inattiva,
  assegnazione storica e override cross-org negati; niente governance generale.
- Doctor: contesto Encounter autorevole; start/complete con ETag; osservazioni,
  dichiarazioni, draft/finalize/amendment e documenti tramite command esistenti.
  Versioni finalizzate immutabili, stale ETag 412 e rollback audit verificati
  dalla suite reports/clinical. Nessun edit ordinario sul FINAL.
- Nurse: task VITAL_SIGNS autorizzato visibile; non assegnato negato; finalize e
  amendment negati. Le mutation richiedono capability, scope e task/relazione.
- Auditor: registry/JSON e metadata allowlisted; nessun payload clinico o segreto;
  i filtri Identity non aggirano la field policy. Gli eventi clinical non
  includono body, come verificato dai test clinical/audit.
- Health Manager: Locations/Rooms filtrati per Organization e Location;
  servizi/personale/informative/relazioni sono entità del perimetro
  organizzativo. Deny HTTP su dossier, Encounter, Report e Document clinici.
- Administration: dettaglio con count/last access, sessioni in projection
  separata paginata e scoped. Nessun token/hash/CSRF; SYSADMIN negato sui
  contenuti clinici. Last access include l'ultimo uso storico anche se revocato,
  senza considerare quella sessione attiva.
- Provisioning e reassignment: command F30 mantenuti, un solo ruolo staff,
  PATIENT/SYSADMIN esclusi dalle opzioni normali, invito/attivazione senza
  password amministrativa. Storico e revoca sessioni rimangono server-side.
- Paginazione: worklist, report, registry, governance e utenti/sessioni usano
  pagine/total server. Search resetta la pagina. I selettori clinici ora
  consumano anche pagine successive. Nessun array sessioni nel dettaglio.
- Privacy e CareRelationship: ETag, history e scope restano i command canonici;
  la relazione di cura contribuisce alla decisione ma non è l'unico controllo.
- Privacy frontend: nessuna persistenza di credenziali o body; stato editor
  locale alla route, abort e rimozione contenuti al cambio route/expiry/logout.

## Test mirati prima del commit

- Campagna focalizzata originale: **100 PASS** (authorization, F32 projections,
  Encounter/clinical, reports/documents, privacy e audit).
- Test HTTP indipendenti estesi: **6 PASS**; insieme a reports/documents,
  ultimo pass **28 PASS**, inclusi IDOR report/document/session, outsider Doctor,
  Nurse non assegnato, Patient diverso, Reception, Auditor, HM e SYSADMIN.
- Node safety/router/F31/F32 mirati: **22 PASS**, inclusi dirty/pending,
  amendment, navigazione annullata, back e forced session expiry.
- Browser reale Chrome con moduli correnti e API sintetiche:
  **11 PASS** in `tests_v2/browser_f32_report_safety.mjs`. Importare
  `runReportSafetyChecks(root)` da un harness HTTP same-origin sul repository;
  ogni risultato deve avere `pass: true`. Nessuna libreria test runtime aggiunta.
- Smoke desktop 1440: Doctor Encounter, Auditor, Administration detail;
  mobile 390: Doctor Encounter e Administration Users. PASS su overflow,
  banner, focus visibile, off-canvas, Escape dialog/drawer e table reflow.
  Campione mirato, **non dichiarazione di conformità WCAG completa**.

Gli smoke usano fixture sintetiche isolate dal DB; le prove HTTP e la campagna
backend usano PostgreSQL `salus_test` con guard completo. Immagini/harness
esterni non sono aggiunti al repository.

## Campagna completa e criterio conclusivo

Stato storico al commit di hardening: test mirati PASS, finding risolti; **merge ancora
subordinato alla campagna completa sulla nuova HEAD**. La campagna precedente
433/433 non sostituisce la nuova regressione perché il backend è cambiato.

Campagna prevista: suite V2 nella toolchain bloccata
`salus-v2-app:rc1-eval` (image
`sha256:5f3e8a87bb59cde7533713a4566b31f426fedccfabaad43e7c530fc5474ed2e8`),
backup/restore host con client PostgreSQL 17 nel container test, frontend V2,
V1 safe runner e frontend V1, OpenAPI canonico, lock, compile/syntax, hygiene,
secret/artifact e hash protetti. Nessuna installazione o upgrade.

Il drift Alembic `uq_privacy_notice_one_published` è documentato già in F30:
model e revision Privacy non sono cambiati nel diff F32/hardening. Non viene
corretto incidentalmente; il gate distingue questo residuo preesistente da
nuove regressioni. Nessuna rigenerazione OpenAPI se lo schema non cambia.

Gli esiti finali della campagna sono registrati sotto nel solo commit di merge,
senza un secondo commit di hardening.

## Artefatti protetti

main e v1.0.0: `32e2168917d030d8e7fd8b41e3dc6827a11ae275`.
RC1: `0aeb4184ba0da1168fd257899702b75219a7886e`.

| Artefatto | SHA-256 verificato al precheck |
|---|---|
| poliambulatorio.db | `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811` |
| poliambulatorio.db.backup-20260712-190741 | `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35` |
| seed.py | `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B` |


## Verdetto finale — PASS

Hardening testato: `b27411e6fa7ceb271fafad6cca98f6d64e9ea0e8`
(`fix: harden V2 clinical governance boundaries`). Unico commit aggiuntivo
prima dell'integrazione; nessun amend dei commit precedenti.

| Controllo sulla nuova HEAD | Esito |
|---|---|
| Backend V2 completo | **439/439 PASS**: 425 nella toolchain bloccata + 14 backup/restore host con wrapper PostgreSQL 17 test |
| Migration, single-role, authorization/security, concurrency, clinical/report/document, privacy/audit, V1 migration | Inclusi nella suite V2 completa; PASS |
| Frontend V2 Node | **54/54 PASS** |
| Browser safety e form | **11/11 PASS**, moduli correnti con fixture sintetiche |
| Responsive mirato | **5/5 campioni PASS**, dopo fix overflow tab |
| V1 backend | **37/37 PASS**, esclusivamente safe runner isolato |
| V1 frontend | **112/112 PASS** |
| OpenAPI | Confronto canonico incluso nei 425 test: PASS; artifact invariato dall'hardening |
| Dependency/lock | **44 requirement applicabili, 0 mismatch**, toolchain bloccata |
| Compile/syntax | **150 Python e 24 JS/MJS PASS** |
| Repository safety | **383 tracked paths PASS**, nessun DB/credential marker aggiunto |
| Whitespace e working tree prima del merge | PASS, tree pulito |
| Hash V1 prima/dopo | Tutti identici alla tabella sopra |
| Alembic check | Solo drift **preesistente** `uq_privacy_notice_one_published`, exit 1; nessun nuovo drift e nessuna modifica model/migration Privacy |

Una sola campagna backend completa dopo l'hardening, divisa fra runtime
canonico e blocco backup/restore per disponibilità del client pg_dump. Target
mutativi esclusivamente `salus_test` e database restore `salus_test_*` protetti
dai guard. Nessun uso mutativo di `salus_dev`. La deprecation warning del
TestClient Starlette nel lock non è un fallimento e non ha provocato upgrade.

**0 BLOCKER e 0 MAJOR aperti nel perimetro F32.** FG-001..006 e il successivo
FG-007 sono RESOLVED. I command F30 e le state machine cliniche restano
server-side, con ETag, controllo risorsa e audit. Nessun nuovo endpoint,
privilegio, campo sensibile o overwrite introdotto dall'hardening.

Integrazione locale autorizzata `--no-ff`, senza conflitti, con primo parent
`b0e3ea1ff5b71f80602e48890c59b56c98e62f1b` e secondo parent
`b27411e6fa7ceb271fafad6cca98f6d64e9ea0e8`. La pausa `--no-commit` serve
esclusivamente a includere questa evidence successiva alla regressione nel
commit di merge. Il tree runtime del merge coincide con la HEAD testata;
le sole integrazioni in merge sono documentali.

main/v1.0.0 e RC1 restano sui commit protetti sopra; branch F32 conservato.
Nessun push, nuovo tag, RC2 o avvio F33. Il gate completo accessibilità/visual
regression resta lavoro futuro, senza attestazione WCAG finale in F32.
