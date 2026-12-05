# Threat model V2

## Asset e trust boundary

Asset principali: credenziali/sessioni, anagrafica Patient, dossier/report/documenti, agenda/availability, audit, chiavi storage/backup e configurazione. Boundary: browser↔FastAPI, API↔PostgreSQL, API/worker↔document storage, worker↔canali, operations↔backup. Il frontend e gli header inviati dal client non sono fidati.

Attori: Patient legittimo curioso, Staff con ruolo insufficiente, insider privilegiato, account compromesso, client automatizzato, attacker web anonimo, dipendenza/worker compromesso e operatore che commette errore. SysAdmin non è superutente clinico.

## Rischi e controlli

| Minaccia | Scenario | Controlli Core | Test/evidenza |
|---|---|---|---|
| spoofing | furto/replay sessione o token | raw token 32-byte CSPRNG, digest SHA-256 DB, cookie per ambiente, expiry/revoke, revoca globale su cambio amministrativo, rate limit | login/session/revoke/rotation/log scan |
| privilege union / stale assignment | storia o assegnazioni concorrenti concedono privilegi | corrente unico, permission matrix, revoca globale e audit amministrativo | cardinalità/race/cross-context/stale-session F30 |
| IDOR | cambio public ID legge altro Patient | ownership/relationship query predicate, masked 404 | list/detail/download auth tests |
| self-link | User si collega a Patient arbitrario | link solo invitation scoped, unique e lock | token/link concurrency tests |
| clinical overexposure | Reception/SysAdmin riceve body | response model per ruolo e field allowlist | contract forbidden-field tests |
| CSRF | sito terzo muta dati o forza login/reset | authenticated Synchronizer token + exact Origin; pre-auth JSON-only, Origin/Referer fail-closed e Fetch Metadata; SameSite è difesa aggiuntiva | origin/referer/fetch/CSRF matrix |
| XSS | contenuto libero eseguito in UI | output textContent, CSP, sanitize solo se rich text approvato | frontend injection tests |
| SQL injection | filtri/search costruiscono SQL | SQLAlchemy bind, allowlist sort/filter | fuzz/contract tests |
| double booking | race/retry crea overlap | GiST occupancy, lock order, idempotency | concurrent PostgreSQL tests |
| report tamper | FINAL sovrascritto | immutable versions, If-Match, audit | DB/domain tests |
| document abuse | traversal, MIME spoof, public URL | private storage key, sniffing/limit/hash, gated stream | malicious upload tests |
| audit leakage/tamper | PHI in audit o event update | allowlist serializer, DB grants, no update API | forbidden-key/grant tests |
| async ghost/duplicate | side effect dopo rollback o retry | transactional outbox + consumer unique | failure injection |
| enumeration | login/reset/patient IDs rivelati | login 401 generic + dummy verify, recovery 202, bucket throttle HMAC identifier+client IP con chiave dedicata, UUID/masked 404 | response-equivalence/throttle concurrency/HMAC tests; nessuna garanzia timing perfetta |
| stale authorization | relazione/ruolo revocato ma cache valido | decision per request, session/role check, no long cache | revocation race tests |
| supply chain | CDN/package alterato | pinned deps, integrity/self-host strategy, scanning, lock artifacts | CI vulnerability scan; SBOM release evidence |
| backup exposure | dump/documenti leggibili | encryption/access control, manifest, retention, restore isolation | backup access/restore drill |
| DoS | query/list/upload costosi | pagination caps, range/horizon caps, body limits, timeout/rate limit | load/abuse tests |

## Privacy threats

Minimizzazione, purpose-limited role, CareRelationship, field visibility, retention e audit riducono accesso secondario. Notification/log/outbox non contengono corpo clinico. Screenshots, seed e ambienti demo usano soltanto dati sintetici. Export è limitato, motivato e auditable.

## Residual risk e Advanced

MFA (attuata in C02 per i sei ruoli staff/amministrativi e facoltativa per i Patient, ADR-042), antivirus, RLS, WORM audit, external KMS/object storage, SIEM e distributed tracing sono difese Advanced. Il Core deve documentare il rischio residuo e non dichiarare tali controlli presenti. Prima della release: security review dei diagrammi di flusso, dependency scan, secret scan, test authorization completo e restore drill.

## Delta F29 — controlli pianificati F30

ADR-021 richiede prove context spoofing, collisione e-mail Patient non enumerativa,
no auto-link Staff/Patient, race reassignment/login e no scope storico per target
admin. GAP-01 safety binding e GAP-04 lookup provisioning non concedono PHI a
SYSADMIN. Non sono test già eseguiti RC1.

## Delta C02 — autenticazione a più fattori (ADR-042)

| Minaccia | Controllo C02 | Rischio residuo dichiarato |
|---|---|---|
| Password rubata o indovinata (staff) | Secondo fattore obbligatorio; sessione pendente senza capability né API applicative; guardia SQL `mfa_state='SATISFIED'` | Prima iscrizione protetta dalla sola password (fiducia al primo uso), anche dopo un reset amministrativo |
| Phishing del codice | Passkey preferita (legata al dominio); TOTP come alternativa | TOTP resta inoltrabile in tempo reale |
| Replay di codice o asserzione | `totp_last_step`; challenge WebAuthn monouso a 5 minuti; contatore di firma crescente | — |
| Forza bruta sul secondo fattore | Budget per utente 5/15 min, revoca della sessione pendente | — |
| Blocco di un account da parte di terzi (NAT condiviso, SEC-03) | Percorso alternativo: passkey + password, con budget legato al titolare della credenziale; C02.1: limiti nginx separati per famiglia (login, percorso alternativo, account) più un aggregato, così un flood del login non chiude il percorso alternativo | Variante codice esauribile da chi conosce l'e-mail (PARTIAL); nessun percorso alternativo per account senza fattore; l'aggregato (75/min, burst 50) supera la somma di due famiglie qualsiasi, ma un indirizzo può saturare deliberatamente la famiglia del percorso alternativo, o tutte e tre e quindi l'aggregato; dietro un NAT il login ammette 21 richieste immediate e poi 1 ogni 2 s per tutti (C02-BL-21) |
| Bilanciatore davanti a nginx senza `realip` (deployment) | nginx è oggi il bordo; `TRUSTED_PROXIES` solo `dns:frontend` (ADR-039) | Con un bilanciatore non configurato tutti i client hanno lo stesso indirizzo: i limiti per client diventano globali e un solo client blocca tutti (precondizione di produzione, L3-BL-09) |
| Recupero password usato per aggirare l'MFA | Il reset non tocca i fattori; token solo per ACTIVE, revocati al cambio di stato; budget per e-mail e client, con il client controllato per primo | Un terzo con almeno 4 indirizzi distinti può esaurire il budget per e-mail (10/15 min) e ritardare un recupero legittimo |
| Indovinare il codice avendo già la password | Budget MFA 5/15 min; variante codice chiusa mentre il budget MFA è esaurito | Fino a 10 tentativi ogni 15 minuti tra challenge e percorso alternativo (probabilità ≈ 3·10⁻⁵ per finestra) |
| Sessione rubata che aggiunge un proprio fattore | Step-up di 10 minuti; chiusura delle altre sessioni a ogni cambio di fattore | Finestra di 10 minuti dopo un'autenticazione forte |
| Cookie o CSRF della sessione pendente trapelati prima del secondo fattore (S-08) | C02.1: token e CSRF rigenerati al completamento; i valori pendenti sono rifiutati, anche da una richiesta concorrente servita dopo il completamento | La rotazione impedisce il riuso solo dopo il completamento legittimo. Prima, chi possiede il solo cookie pendente legge il CSRF con `GET /auth/session`: in ENROLLMENT può iscrivere un proprio fattore e ricevere la sessione ruotata (fiducia al primo uso, C02-BL-08); in CHALLENGE può esaurire il budget MFA (5 tentativi) e far revocare la sessione pendente (disponibilità) |
| Amministratore con sessione lasciata aperta che reimposta il fattore di un altro account | C02.1: step-up di 10 minuti verificato prima di cercare l'account; motivo e attestazione della verifica d'identità fuori banda; audit con `role_code` del bersaglio | L'attestazione è dichiarativa; la procedura fuori banda non è definita (C02-BL-22) |
| SYSADMIN compromesso o colluso che reimposta il fattore di un altro SYSADMIN | Step-up, motivo, attestazione, audit `MFA_FACTORS_RESET` con `role_code` SYSADMIN | Nessuna regola a due persone né procedura di emergenza: con la password dell'altro amministratore il reset più la prima iscrizione (fiducia al primo uso) danno il controllo dell'account. Decisione aperta C02-BL-18 |
| Codice di recupero rubato usato nel percorso alternativo | Serve anche la password; budget `alt-code` 5/15 min per account | C02.1: una password errata non consuma più il codice, quindi chi lo possiede può provare password nel budget; nessun oracolo nuovo (il login ordinario conferma già la password) |
| Sessione abbandonata nel browser | Un nuovo login revoca la sessione presentata (F9) | — |
| Crescita della tabella challenge da chiamate anonime | Limite nginx per client | Nessuna pulizia periodica delle challenge scadute (backlog) |
