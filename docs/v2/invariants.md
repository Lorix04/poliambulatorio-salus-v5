# Invarianti Core

**CURRENT POST-RC1 IMPLEMENTATION:** Identity da [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Le righe Identity aggiornate sono enforcement F30; precedenti
AUTH-INV-04/IDN-INV-04/05 restano nella storia Git/evidence HISTORICAL RC1.

`DB` è l'ultima difesa di integrità, `Domain` decide la regola, `API` applica protocollo/autorizzazione, `UI` previene errori ma non è autorevole. `✓` indica enforcement obbligatorio; `assist` solo affordance.

| ID | Invariante | DB | Domain | API | UI | Test minimo |
|---|---|---:|---:|---:|---:|---|
| SCHED-INV-01 | nessun overlap practitioner attivo | ✓ GiST occupancy | ✓ | mapping 409 | assist | due booking concorrenti |
| SCHED-INV-02 | nessun overlap room incompatibile/occupata | ✓ GiST + FK | ✓ compatibilità | 409/422 | assist | room race e override |
| SCHED-INV-03 | service inattivo non prenotabile | FK/stato | ✓ snapshot check | 409 | disabilita | cambio stato durante booking |
| SCHED-INV-04 | practitioner non qualificato non prenotabile | FK/unique | ✓ | 409 | filtra | assignment assente |
| SCHED-INV-05 | credential scaduta impedisce nuovi booking | constraint date base | ✓ Clock | 409 | filtra | confine `valid_until` |
| APP-INV-01 | CANCELLED non può CHECK_IN | stato/check | ✓ FSM | 409 | nasconde | transizione negativa |
| APP-INV-02 | NO_SHOW non può diventare FULFILLED | stato/check | ✓ FSM | 409 | nasconde | transizione negativa |
| APP-INV-03 | late è derivato, non persistito come stato | enum chiuso | ✓ Clock | response derived | label | soglia 10m |
| CLIN-INV-01 | Encounter COMPLETED non è liberamente mutabile | version/status | ✓ amendment/provenance | 409 | readonly | update rifiutato |
| REP-INV-01 | Report FINAL non è sovrascritto | unique version/immutability trigger policy | ✓ nuova version | 409 | readonly | checksum/version invariati |
| AUTH-INV-01 | Reception non riceve corpo clinico | view/model separation | ✓ field policy | ✓ response model | no rendering | contract snapshot |
| AUTH-INV-02 | SysAdmin non riceve corpo clinico | view/model separation | ✓ field policy | ✓ | no rendering | test negativo |
| AUTH-INV-03 | Doctor senza CareRelationship non legge dossier | query predicate | ✓ policy | masked 404 direct-object | no link | list/detail/download |
| AUTH-INV-04 | UserRole storico con corrente unico; account utilizzabile ha un solo ruolo compatibile; Session dello stesso User non trasferibile | unique parziale + guard transaction F30 | ✓ | principal single | ruolo passivo | cardinalità/cross-user/cross-context/race |
| IDN-INV-02 | password hash è coerente con User status e activation lo imposta atomicamente; version e credential_version restano distinte | CHECK status/hash + default versioni | ✓ | validation | policy feedback | stato/hash matrix + rollback/version increment |
| IDN-INV-03 | raw session/invitation/reset token non è persistito né loggato; digest SHA-256 è unique | BYTEA unique/not-null | ✓ token service | cookie/body sicuri | nessuno storage browser | DB/log forbidden scan |
| IDN-INV-04 | login senza scelta ruolo; contesto incompatibile/assignment inutilizzabile nega accesso | vincoli F30 | ✓ | deny non enumerativo | tre entry context | collision/no-selection/deny |
| IDN-INV-05 | cambio amministrativo crea UserRole, revoca tutte Session e audita atomicamente | vincoli F30 | ✓ transaction | nuovo login | nessun switch | race/audit rollback/revoca |
| IDN-INV-06 | mutazioni browser rispettano exact-origin; quelle autenticate richiedono CSRF synchronizer | n/a | ✓ | JSON/origin/CSRF | header da memoria | origin/Fetch Metadata/CSRF matrix |
| IDN-INV-07 | redemption one-time ha un solo vincitore | stato+row lock | ✓ | generic token error | n/a | PostgreSQL multi-connection |
| AUD-INV-01 | AuditEvent è append-only: runtime INSERT e solo SELECT interno necessario, mai UPDATE/DELETE/TRUNCATE | DB grant + no mutate API | ✓ append | no mutate endpoint | n/a | effective privilege test |
| AUD-INV-02 | audit/log non contengono corpo clinico o token | column allowlist | ✓ serializer | redaction | n/a | forbidden-key test |
| AUD-INV-03 | AuditEvent F2 usa FK interne nullable per actor, snapshot target/ruolo, outcome chiuso e metadata JSONB allowlisted | FK RESTRICT + CHECK + schema/default | ✓ serializer/catalogo | no query F2 | n/a | nullability/FK/index/metadata integration |
| IDEM-INV-01 | stesso request idempotente crea un solo risultato logico | unique key | ✓ fingerprint | replay originale | click guard | timeout/concurrency |
| IDEM-INV-02 | stessa key con payload diverso è conflitto | unique+fingerprint | ✓ | 409 | errore | canonical payload variants |
| OUT-INV-01 | rollback business non produce side effect async | stessa transaction/FK | ✓ UoW | n/a | n/a | forced rollback |
| OUT-INV-02 | retry worker non duplica notification | unique dedupe | ✓ handler idempotente | n/a | una card | crash-after-send simulation |
| TIME-INV-01 | policy usa timestamp aware e Clock | timestamptz | ✓ types | offset validation | formatter | DST/gap/fold |
| DOC-INV-01 | download richiede auth, scope e relazione corrente | storage non pubblico | ✓ | gated stream | no direct URL | revoked relationship |
| DOC-INV-02 | file disponibile corrisponde a size/MIME/SHA registrati | unique storage key/hash | ✓ verify | upload validation | feedback | tamper test |
| DATA-INV-01 | public ID unique e PK interna non esposta | unique/not null | ✓ mapper | schema public only | n/a | contract test |
| DATA-INV-02 | archiviazione preserva riferimenti storici | FK restrict/soft state | ✓ lifecycle | no hard-delete | archived UI | history after archive |
| TX-INV-01 | history e audit condividono il commit business | FK/transaction | ✓ UoW | one command | n/a | failure injection |
| SCHED-INV-06 | ResourceOccupancy rispecchia owner/stato/intervallo senza write applicativi arbitrari | trigger/funzione + grants | ✓ reconciliation | n/a | n/a | drift/integration/failure test |
| SCHED-INV-07 | tutti i writer scheduling usano lock ordinati su tutte le date locali toccate | advisory/row lock | ✓ | conflict mapping | n/a | midnight + concurrent writers |
| REP-INV-02 | Report.status è unica fonte corrente; ENTERED_IN_ERROR non crea body fittizio | FK current version/status checks | ✓ | role DTO | invalidation UI | version/history/download tests |
| DOC-INV-03 | Document.kind determina field/download policy, mai il filename | enum/check | ✓ | response policy | label | admin/clinical negative tests |
| IDN-INV-01 (FASE 8) | PatientAccountLink conserva record storici: un solo PENDING/ACTIVE per Patient, un solo ACTIVE per User, ACTIVE richiede User e REVOKED non concede accesso | partial unique + CHECK | ✓ lifecycle | active-link predicate; C04.1 F34: login, second factor, verified login, every authenticated request and the protected transaction (link FOR SHARE, order users → link → sessions) | no stale session (`tests_v2/test_c041_portal_link.py`) | invite/reinvite/revoke/concurrency; C04.2 ADR-046: relink = a new PENDING row naming the previous account of the SAME patient (REVOKED rows never rewritten), new password + new login, revoke also revokes ISSUED reset tokens (`tests_v2/test_c042_relink.py`); C04.3: global lock order e-mail advisory → users → patient, then invitations → link for activation, invite, revoke/withdrawal and the e-mail correction; relink issue takes link → invitations under the patient lock (S4, F1; `tests_v2/test_c043_relink_concurrency.py`; the e-mail correction order is STATIC); a Reception change of the registered e-mail withdraws a pending first-time invitation (SEC-C043-01, `tests_v2/test_c043_email_change_invitation.py`) |
| OPS-INV-01 | configurazione invalida o test DB guard incompleto non apre connessioni né esegue scritture | startup/runner guard | ✓ typed settings | readiness only after valid config | n/a | negative config matrix |
| DOC-INV-04 | ogni Document nasce `PENDING_UPLOAD` e soltanto `AVAILABLE` è scaricabile | enum/check | ✓ lifecycle | response/error enum | status label | upload/failure/contract |

## Precedenza di enforcement

L'assenza di un constraint DB non può essere compensata dalla UI. Quando una regola attraversa tabelle, il command usa lock deterministici e il DB conserva constraint locali/unique. Ogni violazione prevista viene tradotta nel [catalogo errori](error-catalog.md); errori SQL grezzi non attraversano l'API.

## Verifica di regressione

Ogni invariant ID è richiamato da API contract, fase roadmap e test. Una migration che indebolisce un constraint deve essere `FORWARD_FIX_ONLY`, avere feature flag o maintenance window e prova compensativa approvata.
