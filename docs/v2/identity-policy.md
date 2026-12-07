# Identity e session policy

**CURRENT POST-RC1 IMPLEMENTATION:** [ADR-021](adr/ADR-021-single-role-account-contexts.md),
implementata in F30. Sequencing F2/F3/F4/F8 sotto descrive l'origine delle
entità; i flussi multi-role sono soltanto storia RC1.

## Confine e ownership per fase

`User` è l'identità autenticabile e non contiene dati clinici. La FASE 2 possiede soltanto la foundation account: `User`, `Role`, `Permission`, `RolePermission`, `UserRole`, `Session`, `Invitation`, `PasswordResetToken`, il supporto tecnico `AuthThrottle` e una foundation `AuditEvent` persistente write-only. `UserRole` in questa fase rappresenta esclusivamente `User ↔ Role`: non contiene FK o placeholder `organization_id`/`location_id`.

`Patient`, `PatientAccountLink`, `StaffMember`, `Practitioner`, `Organization` e `Location` non appartengono alla FASE 2. Il Patient master minimo viene introdotto con la foundation organizzativa FASE 4, prima di Appointment; `PatientAccountLink` e il relativo invito portale dalla FASE 8 Patient Portal. `Organization`, `StaffMember`, `Practitioner` e il vero provisioning staff appartengono alla FASE 4. La migration FASE 4 aggiungerà anche lo scope organizzativo appropriato alle assegnazioni senza FK nullable verso tabelle inesistenti. Nessun collegamento User–Patient o User–Staff viene dedotto da nome, e-mail o codice fiscale.

Il lifecycle già congelato del futuro `PatientAccountLink` resta `PENDING → ACTIVE → REVOKED`, con record storici multipli, un solo link live per Patient e un solo binding ACTIVE per User. La sua implementazione, gli endpoint Reception e le prove concorrenti sono esplicitamente deferred alla FASE 8.

## Role e Permission reference data

La migration FASE 2 crea deterministicamente soltanto i Role Core `PATIENT`, `RECEPTION`, `DOCTOR`, `NURSE`, `HEALTH_MANAGER`, `AUDITOR`, `SYSADMIN`, con codice stabile, display name, `active` e public UUID stabile quando richiesto dal modello. `ACCOUNTING` e `DELEGATE` restano Advanced. La migration non crea User demo.

FASE 2 crea gli schemi `Permission` e `RolePermission`, ma non un catalogo incompleto. FASE 3 Authorization possiede reference data Permission, mapping RolePermission, enforcement deny-by-default e capability response. HISTORICAL RC1: UserRole ha unique user+role e user+id per ownership FK Session. CURRENT F30: `is_current` distingue la designazione dalla validità; un indice unique parziale su `user_id WHERE is_current` impone al massimo una corrente. La unique user+role è rimossa, quindi il ritorno allo stesso Role crea una nuova riga storica. Login, session guard e authorization richiedono current, active, Role active e intervallo utilizzabile.

## Primo SysAdmin e provisioning

Il primo SysAdmin nasce esclusivamente da un comando operator-only esplicito, concettualmente:

```text
python -m app.v2.identity.cli bootstrap-sysadmin --email <email>
```

Il command verifica che non esista già un'assegnazione SYSADMIN attiva, normalizza l'e-mail, crea `User INVITED`, assegna SYSADMIN, crea una `Invitation`, inserisce `USER_CREATED` e `INVITATION_CREATED` nella stessa transaction e consegna il token tramite `IdentityDelivery`. Non accetta password sulla command line, non crea User demo e non scrive raw token nei logger. Per questo bootstrap soltanto è ammesso mostrare il token una volta sul terminale dell'operatore, fuori dal logging.

Gli endpoint HTTP amministrativi per creare/invitare staff, suspend/disable/unlock, assegnare ruoli o revocare sessioni altrui non sono esposti in FASE 2. FASE 3 aggiunge le superfici amministrative protette dall'authorization; FASE 4 aggiunge il provisioning professionale quando esistono Organization e StaffMember.

## E-mail e password

L'identificatore di login è l'e-mail. Si rimuove soltanto il whitespace esterno dall'input e-mail, si valida con `email-validator`, si conserva il valore `normalized` restituito come `email` canonica e si calcola `normalized_email = normalized.casefold()`. Un constraint/index unique protegge `normalized_email`; non si usa `citext` né una nuova extension PostgreSQL. La normalizzazione deve essere idempotente e coperta per collisioni di case, normalizzazione del dominio, whitespace esterno e input invalido.

La password è trattata come sequenza immutata di Unicode code point: minimo 15, massimo 128. Unicode e whitespace sono ammessi; non si applicano trim, normalizzazione Unicode, troncamento o regole obbligatorie di composizione. Nel Core non esistono scadenza periodica o password history; dove applicabile è vietato riusare la password corrente. La blocklist estesa di password comuni è deferred alla FASE 18 Security Hardening. Password e hash non entrano mai in response, log o audit.

FASE 2 usa `pwdlib[argon2]==0.3.1` con Argon2id e profilo Salus fisso: `memory_cost=19456 KiB`, `time_cost=2`, `parallelism=1`, `salt_len=16`, `hash_len=32`. La patch 0.3.1 è un aggiornamento di compatibilità/manutenibilità, non viene qualificata come correzione di vulnerabilità. Un benchmark reale registra median, p95, hardware e versione Python; hash e verify devono restare ciascuno sotto un secondo. Il benchmark non auto-modifica il profilo: se il target non è rispettato la fase si ferma. Un futuro cambio profilo usa rehash opportunistico dopo autenticazione valida.

Vincoli password/stato:

- `INVITED`: `password_hash IS NULL`;
- `ACTIVE`, `LOCKED`, `SUSPENDED`: `password_hash IS NOT NULL`;
- `DISABLED`: hash nullable se mai attivato, non-null se disabilitato dopo attivazione;
- `INVITED → ACTIVE` imposta hash e stato atomicamente.

Gli stati User Core sono esclusivamente `INVITED`, `ACTIVE`, `LOCKED`, `SUSPENDED`, `DISABLED`. `LOCKED` è uno stato esplicito security/amministrativo senza durata automatica; non è conseguenza automatica di N password errate.

## Account, contesti e login single-role

Patient, Staff e Administration sono contesti distinti secondo ADR-021. E-mail
di login globalmente unique anche fra contesti; stessa persona con account/e-mail
distinti. Nessun matching Staff/Patient, Person globale o sessione cross-context.

Login crea Session solo con account ACTIVE, unica assegnazione corrente usabile,
Role attivo e contesto compatibile. Nessun input seleziona un ruolo; zero/multiple
assegnazioni o contesto errato negano accesso senza fallback. Il backend determina
workspace e capability. UI: `/patient/login`, `/staff/login`, `/administration/login`;
Identity service può restare condiviso.

Clock applica valid_from nullo o <= now e valid_until nullo o now < valid_until.
Corrente, validità e User.status sono distinti; sospensione non promuove storico.
Unknown e-mail/password errata/account inutilizzabile restano non enumerativi,
con dummy verify e throttle. Patient redemption con e-mail di QUALSIASI User già
esistente, anche PATIENT, fallisce senza riuso/conversione/auto-link/secondo ruolo.
L'operatore invita indirizzo distinto; la risposta pubblica è il generico
`400 INVALID_OR_EXPIRED_TOKEN`.
PatientAccountLink resta esplicito, storico e separato da Staff.

## Riassegnazione amministrativa

Cambio mansione Staff solo da amministratore autorizzato: chiusura vecchia
assegnazione, nuova UserRole con scope, revoca tutte Session e audit atomico.
Motivo, concurrency control, target/scope e divieto self-escalation obbligatori.
Nuovo login; nessuna conversione fra contesti. Provisioning staff esclude
PATIENT e SYSADMIN; primo SYSADMIN via bootstrap dedicato. Patient deriva dal
flow di invito autorizzato. Tutti i writer, anche StaffMember linking, applicano
l'invariant; non basta correggere il solo endpoint admin roles.

## Sessioni opache, assegnazione e activity

Il raw session token è generato con `secrets` da 32 byte CSPRNG e codificato URL-safe. Il DB conserva soltanto `SHA-256(raw_token)` come `BYTEA UNIQUE NOT NULL`; Argon2 non si usa per i session token. Il raw token non entra mai in DB, log, AuditEvent, `localStorage` o `sessionStorage`.

Ogni Session resta legata all'assegnazione originaria dello stesso User tramite
la colonna tecnica `active_user_role_id`; il nome è conservato per evitare una
migration FK ad alto rischio e non indica switch. Il cambio amministrativo revoca
tutte le Session, non ne cambia il ruolo. Nuovo login emette nuovi token/CSRF.
`POST /api/v2/auth/context` è assente e non è sostituito da selezione implicita.

Se lo UserRole referenziato da una Session non è più corrente o utilizzabile, non esiste fallback silenzioso: Session viene revocata, `SESSION_REVOKED` viene scritto nella stessa transaction con reason minimizzata `ACTIVE_ROLE_NO_LONGER_ELIGIBLE`, poi la richiesta riceve `401 SESSION_REVOKED`. Ogni transaction protetta riblocca User, Session e assignment e rivalida il binding, chiudendo la race con reassignment/status change. Se revoca o audit non possono essere persistiti, l'autenticazione fallisce comunque senza creare un context.

Timeout configurabili: sessioni Staff e Administration hanno idle 30 minuti/absolute 8 ore; Patient idle 60 minuti/absolute 24 ore. La classe deriva dal solo ruolo assegnato. Conta come attività soltanto una richiesta API con Session valida che supera autenticazione e i controlli richiesti dall'endpoint. Non aggiornano `last_seen`: `/health`, `/ready`, asset statici, richieste anonime, risposte 401 o 403, e (C03.1, ADR-045 D6) le letture in background marcate `X-Salus-Background: 1` (aggiornamento periodico del contatore notifiche). L'idle expiry non supera mai `absolute_expires_at`; tutti i confronti usano `Clock`.

Matrice cookie:

| APP_ENV | Nome | Secure |
|---|---|---:|
| development | `salus_session` | false |
| test | `salus_session` | false |
| demo | `__Host-salus_session` | true |
| production_like | `__Host-salus_session` | true |

Sempre `HttpOnly=true`, `SameSite=Lax`, `Path=/`, `Domain` omesso. Il cookie può essere browser-session senza `Max-Age`/`Expires`; l'autorità su idle/absolute expiry resta server-side. Logout/revoca lo eliminano esplicitamente.

## CSRF e trusted origins

`TRUSTED_ORIGINS` è una allowlist esatta configurata per ambiente, senza wildcard con credentialed requests e senza origin di deployment hardcoded. La futura `.env.example` usa soltanto valori sintetici/locali.

Per una Session autenticata si usa Synchronizer Token Pattern: CSRF distinto, 32 byte CSPRNG, memorizzato server-side nella Session, mai URL/log/cookie separato. Login e `GET /api/v2/auth/session` lo restituiscono in JSON; la SPA lo conserva soltanto in memoria e lo invia in `X-CSRF-Token` per POST/PUT/PATCH/DELETE autenticati. Cambio amministrativo revoca le sessioni; nuovo login emette nuovi token. Nessun role switch utente.

Gli endpoint anonimi state-changing non creano pre-session. Richiedono `application/json`, `Origin` esatto in `TRUSTED_ORIGINS`; se Origin manca, Referer same-origin valido; se entrambi mancano, fail closed. `Sec-Fetch-Site: cross-site` viene sempre rifiutato. La policy vale almeno per login, recovery, reset e activation. Le mutazioni autenticate richiedono sia questa origin policy sia il Synchronizer token.

## Throttle autenticazione

Il rate limiting è distinto da `User.status=LOCKED`. FASE 2 usa un throttle PostgreSQL minimo di 5 failure in 15 minuti per HMAC-SHA-256 del bucket `(normalized_identifier, request.client.host)`, con domain separation `salus:auth-throttle:v1` e framing length-prefixed, senza password o e-mail raw nel record tecnico e senza fidarsi di `X-Forwarded-For` (da FASE 18 e dal Lotto 3, `request.client.host` è l'indirizzo canonico risolto dai proxy fidati espliciti: vedi sotto e ADR-039). La richiesta che registra la quinta failure e le successive nella finestra rispondono genericamente `429 RATE_LIMITED`; un login riuscito prima della soglia azzera/rimuove il bucket. Cleanup opportunistico usa `Clock`; non serve worker. Distribuzione e proxy-awareness sono FASE 18.

Lotto 3 ([ADR-039](adr/ADR-039-authentication-throttle-and-trusted-proxy.md)): il bucket è bloccato e letto prima di qualunque verifica delle credenziali. A soglia raggiunta ogni richiesta della finestra, password corretta inclusa, riceve il `429` generico senza sessione e senza Argon2. L'attivazione è auditata (`AUTH_THROTTLE_ACTIVATED`); le richieste già bloccate sono aggregate nel bucket e riepilogate alla chiusura della finestra (`AUTH_THROTTLE_SUMMARY`). Il budget resta 5 failure in 15 minuti per identificativo e indirizzo client, senza blocco globale dell'account. La protezione verso terzi richiede indirizzi client distinti e resta PARTIAL dietro NAT condivisi (ADR-039, ADR-040).

## Token monouso e activation/reset

Invitation e PasswordReset usano raw token da 32 byte CSPRNG URL-safe, digest SHA-256 in DB `UNIQUE NOT NULL`, rispettivamente 24 ore e 30 minuti, single-use. Il token è nel JSON body, mai in path/query. Il pattern comune è: lookup hash, `SELECT ... FOR UPDATE`, verifica scadenza/stato, transizione condizionale, mutation, AuditEvent e commit. Due redemption concorrenti hanno un solo vincitore, verificato su PostgreSQL multi-connection.

`POST /api/v2/auth/invitations/activate` riceve token e nuova password, blocca l'Invitation, verifica, crea l'hash, porta `User INVITED → ACTIVE`, consuma il token e registra `INVITATION_USED` nella stessa transaction. Non crea Session: è richiesto un nuovo login.

`POST /api/v2/auth/password-recovery` risponde sempre 202, senza confermare account, stato o delivery. Se eleggibile, revoca eventuali reset ancora `ISSUED`, crea il nuovo reset token e registra `PASSWORD_RESET_REQUESTED` nella transaction; soltanto dopo il commit tenta `IdentityDelivery`. Un commit fallito non consegna nulla. Un errore post-commit di delivery non altera la risposta pubblica e una richiesta successiva revoca/reissue il token non consegnato. `POST /api/v2/auth/password-reset` blocca e verifica il token, sostituisce l'hash, incrementa `credential_version`, consuma il token, revoca tutte le Session attive e registra `PASSWORD_RESET_COMPLETED`/`SESSION_REVOKED` nella stessa transaction. Non crea Session: è richiesto un nuovo login.

## IdentityDelivery

`IdentityDelivery` è separata dalle Notification di prodotto ed è sempre invocata dopo il commit che rende valido il token. Test usa `InMemoryIdentityDelivery`; development/demo usa `LocalFileIdentityDelivery` con base configurata esplicitamente fuori dall'intero repository e una directory privata per avvio. Il path viene canonicalizzato con `resolve()` e path interni, traversal e symlink/junction verso repository o web root sono rifiutati. Su POSIX la directory è `0700` e i file `0600`; su Windows target Python 3.12.13 la directory nasce tramite `os.mkdir(..., mode=0o700)`, che applica la DACL limitata a utente corrente e Administrators, e i file ne ereditano la DACL. Se il contenitore privato non può essere creato/verificato, il sink fallisce senza scrivere il token. Nessun raw token passa nei logger o in endpoint HTTP.

Il bootstrap SysAdmin usa lo stesso ordine commit→delivery. Se la delivery fallisce, il CLI segnala senza secret che l'Invitation è persistita; rieseguire lo stesso command per l'unico SysAdmin ancora `INVITED` revoca l'Invitation live e ne crea una nuova sullo stesso User. Qualunque SysAdmin già attivato/equivalente o uno stato bootstrap ambiguo blocca il command.

Le pseudonimizzazioni Identity usano due secret obbligatori e distinti, `AUDIT_IP_HMAC_KEY` e `AUTH_THROTTLE_HMAC_KEY`, ciascuno di 32 byte rappresentati da 64 caratteri hex e conservato come `SecretStr`. Audit IP usa domain `salus:audit-ip:v1`; throttle usa `salus:auth-throttle:v1`; i campi UTF-8 sono length-prefixed. Nessuna chiave ha default, viene loggata o persistita. La rotazione FASE 2 sostituisce il secret e riavvia/redeploya: nuovi digest usano la nuova chiave, i bucket throttle precedenti diventano di fatto non correlabili e gli AuditEvent storici non vengono riscritti; non esiste key-version schema Core.

## Audit Identity e API FASE 2

FASE 2 introduce un `AuditEvent` minimale, persistente, sincrono e write-only per supportare almeno `LOGIN_SUCCESS`, `LOGIN_FAILED`, `LOGOUT`, `USER_CREATED`, `USER_ACTIVATED`, `USER_SUSPENDED`, `SESSION_REVOKED`, `PASSWORD_RESET_REQUESTED`, `PASSWORD_RESET_COMPLETED`, `INVITATION_CREATED`, `INVITATION_USED`. Actor può essere null, incluso LOGIN_FAILED senza identità risolta. Session+LOGIN_SUCCESS e throttle+LOGIN_FAILED condividono rispettivamente la stessa transaction. In generale la persistence avviene nella transaction della mutation; un fallimento audit causa rollback. Nessun Outbox. Il runtime può inserire, ma non aggiornare, eliminare o troncare AuditEvent; le API generali di lettura arrivano in FASE 12. Campi, FK, snapshot, nullability, indici e allowlist FASE 2 sono congelati in [domain-model.md](domain-model.md) e [audit-policy.md](audit-policy.md).

Il post-RC1 riusa questi endpoint Identity esistenti, con DTO login/session aggiornati in F30:

```text
POST /api/v2/auth/login
GET  /api/v2/auth/session
POST /api/v2/auth/logout
POST /api/v2/auth/password-recovery
POST /api/v2/auth/password-reset
POST /api/v2/auth/invitations/activate
```

`GET /api/v2/auth/session` restituisce principal minimo, `active_role` passivo,
`account_context`, capability, expiry metadata e CSRF. Non restituisce
`eligible_roles`. Logout richiede Session, origin e CSRF validi; revoca la
Session, inserisce `LOGOUT`, committa e cancella il cookie.

## Compatibilità storica

HISTORICAL RC1: login multi-role, `eligible_roles`, `ROLE_SELECTION_REQUIRED`,
`/auth/context` e producer `ROLE_CONTEXT_CHANGED`. Sono assenti dal runtime F30;
gli eventi storici persistiti restano leggibili dal catalogo audit.

## C02 — MFA, step-up e recupero (ADR-042)

- **MFA per ruolo.**
  - Obbligatoria per SYSADMIN, HEALTH_MANAGER, DOCTOR, NURSE, RECEPTION e AUDITOR.
  - Facoltativa per PATIENT; una volta attiva è richiesta a ogni accesso.
- **Fattori.** TOTP (RFC 6238), passkey/WebAuthn (credenziale individuabile, UV preferita) e 10 codici di recupero monouso.
- **Sessione pendente.**
  - Dopo la password, la sessione resta CHALLENGE o ENROLLMENT per al massimo 10 minuti.
  - Raggiunge solo `/auth/session`, `/auth/logout` e `/auth/mfa/*`.
  - Le capability sono esposte solo dopo il secondo fattore.
  - C02.1: quando la sessione diventa SATISFIED (TOTP, codice di recupero, passkey, prima iscrizione obbligatoria) token e CSRF sono rigenerati nella stessa transazione; i valori pendenti non sono più accettati (ADR-042 «C02.1 — E2»).
- **Step-up.** Aggiungere o rimuovere fattori e rigenerare i codici richiede un'autenticazione forte negli ultimi 10 minuti (`REAUTHENTICATION_REQUIRED`). Ogni cambio di fattore chiude le altre sessioni dell'account.
- **Fattori dello staff.**
  - Lo staff conserva almeno un fattore.
  - Il recupero assistito (`POST /admin/users/{id}/mfa/reset`) richiede `identity.user.manage`, non vale sul proprio account e revoca fattori, codici e sessioni.
  - C02.1: richiede anche l'autenticazione forte recente dell'amministratore (10 minuti, `REAUTHENTICATION_REQUIRED`, verificata prima di cercare l'account), un motivo e l'attestazione `identity_verified: true` della verifica d'identità fuori banda. Un SYSADMIN può reimpostare un altro SYSADMIN con gli stessi controlli: decisione aperta C02-BL-18 (ADR-042 «C02.1 — E1»).
- **Recupero password: cambio di contratto C02.**
  - Il token si emette solo per account **ACTIVE**. Prima anche LOCKED e SUSPENDED: ora un amministratore decide per questi stati.
  - Il reset è rifiutato se l'account non è più ACTIVE.
  - Il cambio di stato revoca i token emessi.
  - Budget: 3 richieste per (e-mail, client) e 10 per e-mail in 15 minuti, con risposta sempre 202.
  - Il reset non modifica i fattori.
- **Percorso alternativo durante il blocco ADR-039.**
  - `POST /auth/login/verified` accetta password più passkey, codice TOTP o codice di recupero; mai la sola password.
  - La variante passkey non è esauribile da terzi; la variante codice ha un budget per e-mail (PARTIAL).
  - C02.1: nella variante codice un codice di recupero si consuma solo ad accesso riuscito; ogni tentativo costa una verifica di password (ADR-042 «C02.1 — E4»).
  - C02.1: il limite nginx del percorso alternativo è separato da quello del login ordinario (ADR-042 «C02.1 — E3»).
- **Nuovo login.** Chiude la sessione che il browser presentava (F9).
- **Configurazione.**
  - `MFA_ENCRYPTION_KEY`, obbligatoria in production_like.
  - `WEBAUTHN_RP_ID`, facoltativo: altrimenti si usa l'unico host con nome di dominio in `TRUSTED_ORIGINS`; con soli IP le passkey non sono offerte.
