# FASE 30 — single-role persistence e account-context authentication

Data gate: 2026-09-18. Branch: `feat/v2-30-single-role-auth`. Baseline `v2`:
`0f020e439b9bd75fd7f79dd8adbdcc96f543e687`. Questa evidence riguarda F30;
non dichiara implementati design system, shell o mockup delle fasi F31–F33.

## Risultato

**PASS.** Il runtime implementa ADR-021 con UserRole storico e una sola riga
corrente, login vincolato a Patient/Staff/Administration, nessuna selezione o
commutazione del ruolo, reassignment amministrativo atomico, collisione Patient
fail-closed e provisioning Staff senza grant impliciti. Le sessioni restano
server-side, legate alla riga corrente e vengono revocate a cutover o reassignment.

## Persistenza e migrazione

- revision `20260918_0015`: preflight con lock e diagnostica
  `F30_PREFLIGHT_BLOCKED`, `is_current`, unique parziale one-current, periodo
  valido e revoca delle sessioni aperte;
- combinazioni ambigue o incompatibili (zero/più assegnazioni operative,
  Patient+Staff, SYSADMIN scoped, PatientAccountLink incompatibile) bloccano la
  migrazione prima del cutover;
- downgrade con dati è `FORWARD_FIX_ONLY`; lo schema vuoto conserva il roundtrip;
- la storia ripetuta dello stesso Role è ammessa, mentre due writer concorrenti
  non possono creare due righe correnti.

## Contratti applicativi

- `POST /api/v2/auth/login` richiede `account_context`; un mismatch usa lo stesso
  errore generico delle credenziali non valide;
- `GET /api/v2/auth/session` espone ruolo assegnato passivo e contesto, senza
  `eligible_roles`; `POST /api/v2/auth/context` e
  `ROLE_SELECTION_REQUIRED` sono rimossi;
- Patient activation non riusa né converte alcun User esistente;
- Staff provisioning collega soltanto un account pre-provisionato con ruolo e
  scope correnti compatibili;
- il reassignment Staff richiede `If-Match` e motivo, chiude la riga precedente,
  crea una nuova riga, revoca tutte le sessioni e scrive
  `USER_ROLE_REASSIGNED` nella stessa transazione;
- le route minime `/patient/login`, `/staff/login` e
  `/administration/login` inviano un contesto fisso e mostrano il ruolo soltanto
  come informazione. Il redesign visuale resta F31.

## Verifiche eseguite

| Gate | Risultato |
|---|---|
| Suite V2 PostgreSQL completa su host | PASS — 416 test |
| Suite V2 con toolchain bloccata `salus-v2-app:rc1-eval` | PASS — 402 test applicativi; i 14 test backup richiedono il client Docker host e sono inclusi nel gate host |
| Frontend V2 Node | PASS — 26 test |
| Backend V1 protetto | PASS — 37 test tramite `scripts/run_v1_tests_safely.py` |
| Frontend V1 Node | PASS — 112 test |
| Dependency consistency | PASS nell'immagine bloccata; la `.venv-v2` locale è dichiaratamente driftata e non è usata come prova del lock |
| OpenAPI | PASS — rigenerato con la toolchain bloccata e stabile al secondo export |
| Python compile | PASS — `app/v2`, migrations e `tests_v2` |
| V1 SQLite, backup e `seed.py` | PASS — SHA-256 invariati |

I test V2 usano esclusivamente `salus_test` con guard completo. Il database
development, seed V1, dipendenze e artefatti V1 non sono stati modificati.

`alembic check` segnala l'indice Privacy
`uq_privacy_notice_one_published`: è un disallineamento metadata preesistente,
presente nella revision 0012 e assente dal model Privacy già alla baseline F30.
Non è introdotto dalla revision 0015 e non viene corretto fuori scope; la suite
migration completa, incluso fresh/upgrade/roundtrip e i casi sintetici F30, passa.

## Sicurezza e rollback

Authorization resta server-side, deny-by-default e basata soltanto
sull'assegnazione corrente. SYSADMIN non entra nel catalogo Staff e non riceve
body clinici. Il binding autenticato viene rivalidato a ogni nuova transazione
protetta con ordine di lock User → Session/UserRole e Clock corrente. La guardia
rivalida status account, revoca e scadenze Session, current/validità UserRole,
Role, Organization/Location scope e capability richiesta, chiudendo la finestra
fra autorizzazione e command. `test_f30_transaction_guard.py` riproduce il cambio
autorevole su una connessione separata e verifica deny senza business mutation,
inclusi i confini half-open `valid_from <= now < valid_until`.

Il final gate indipendente ha classificato come `F30-FG-001` (MAJOR) il riuso
dell'istante e dello scope catturati durante l'autenticazione. Il commit di
hardening lo risolve rivalidando tempo e scope immediatamente prima della mutation;
sessioni scadute, assignment future/scadute, scope cambiato, capability revocata,
assignment storica, sessione revocata e account sospeso sono fail-closed.

Il rollback operativo con dati usa forward-fix/remediation, perché il cutover
revoca sessioni e introduce storia non rappresentabile fedelmente nello schema
RC1. Nessun tag, merge o push fa parte di questo gate.

## Definition of Ready F31

F30 consegna i contratti necessari a F31: tre entry context, session DTO senza
alternative role, ruolo passivo e backend condiviso. F31 può iniziare soltanto
con autorizzazione separata e non deve reinterpretare i 53 mockup come nuovi
requisiti funzionali.
