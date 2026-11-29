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

MFA (requisito di C02 e del gate di produzione per i ruoli staff/amministrativi, ADR-040), antivirus, RLS, WORM audit, external KMS/object storage, SIEM e distributed tracing sono difese Advanced. Il Core deve documentare il rischio residuo e non dichiarare tali controlli presenti. Prima della release: security review dei diagrammi di flusso, dependency scan, secret scan, test authorization completo e restore drill.

## Delta F29 — controlli pianificati F30

ADR-021 richiede prove context spoofing, collisione e-mail Patient non enumerativa,
no auto-link Staff/Patient, race reassignment/login e no scope storico per target
admin. GAP-01 safety binding e GAP-04 lookup provisioning non concedono PHI a
SYSADMIN. Non sono test già eseguiti RC1.
