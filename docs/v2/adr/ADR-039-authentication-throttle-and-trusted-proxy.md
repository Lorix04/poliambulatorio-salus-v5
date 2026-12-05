# ADR-039 — Throttle di autenticazione e identificazione del client dietro il proxy (Lotto 3)

- **Stato:** accettato con le decisioni dell'utente del 2026-11-29 (baseline locale `796f4f1c`). Il commit del Lotto 3 richiede un'approvazione separata.
  - Correzioni SEC-03 e F-B **mantenute**; il ritorno al comportamento precedente è **respinto**.
  - **Opzione A** (indirizzi client distinti al bordo) approvata come **requisito infrastrutturale**, non come soluzione definitiva: dietro un NAT condiviso più utenti hanno lo stesso indirizzo. La soluzione è indirizzata da ADR-040 (MFA e percorso alternativo verificato, fase C02).
  - Il requisito «impossibilità di provocare il blocco di altri utenti» resta esplicitamente **PARTIAL**.
  - **Audit aggregato** dei tentativi già bloccati approvato con le condizioni del §2.
- **Contesto:**
  - **SEC-03 / BE-01 (C01.1):** durante il blocco, la password corretta otteneva `200` con sessione. Il bucket era letto solo dopo la verifica Argon2 e cancellato da qualunque successo.
  - **F-B / ARC-33 (C00, C01.1):** nginx aggiungeva l'`X-Forwarded-For` del client invece di sovrascriverlo. Con un intervallo fidato più ampio del solo nginx, il client sceglieva il proprio indirizzo; con `127.0.0.1/32` (Setup precedente) ogni client risultava come nginx.
- **Policy confermata, senza modifiche:** `identity-policy.md`, «Throttle autenticazione»: «La richiesta che registra la quinta failure e le successive nella finestra rispondono genericamente `429 RATE_LIMITED`; un login riuscito prima della soglia azzera/rimuove il bucket.» ADR-020: nessun `LOCKED` automatico. Budget invariato: 5 failure, 15 minuti, bucket per identificativo normalizzato e indirizzo client.

## Decisioni

### 1. Ordine delle operazioni nel login (SEC-03)
- Il bucket `HMAC(identificativo normalizzato, indirizzo client)` viene bloccato (advisory lock e `FOR UPDATE`) e letto **prima** di qualunque verifica delle credenziali.
- A finestra attiva con `attempt_count ≥ 5` ogni richiesta riceve il `429 RATE_LIMITED` generico: password corretta o errata, contesto errato, account inattivo o inesistente. Nessuna sessione, **nessuna verifica Argon2** (né reale né `dummy_verify`).
- Il reset per successo avviene solo sotto soglia o a finestra scaduta. La finestra fissa di 15 minuti dalla prima failure non viene estesa dai tentativi bloccati.
- Accessi concorrenti allo stesso bucket serializzati: 10 errati in parallelo danno 4×401 e 6×429; 5 corretti in parallelo durante il blocco danno 5×429.
- Un identificativo con caratteri di controllo (NUL incluso) non viene cercato in DB: diventa un fallimento generico contato. Prima produceva un `500` e scriveva l'identificativo nel log tramite i parametri SQL.

### 2. Audit: eventi individuali e aggregazione dei tentativi già bloccati
- **Eventi individuali, invariati o nuovi:**
  - `LOGIN_SUCCESS`;
  - `LOGIN_FAILED`/`INVALID_CREDENTIALS` per ogni failure elaborata, compresa la quinta;
  - `LOGOUT`, `SESSION_REVOKED`, `PASSWORD_RESET_COMPLETED` e gli altri eventi di autenticazione;
  - **`AUTH_THROTTLE_ACTIVATED`** (`DENIED`), nuovo, sulla richiesta che porta il bucket alla soglia. Metadata: `failure_category=RATE_LIMITED`, `blocking_layer=backend`, `bucket_ref`, `window_started_at`, `window_end`; actor e target come in `LOGIN_FAILED`.
- **Richieste ripetute già bloccate:** non producono una riga ciascuna. Il bucket (`auth_throttles`, stato tecnico mutabile) conserva `blocked_count`, `first_blocked_at`, `last_blocked_at`.
- **Chiusura della finestra:** quando la finestra viene chiusa si aggiunge **un** evento **`AUTH_THROTTLE_SUMMARY`** (`DENIED`) con numero complessivo, prima e ultima occorrenza, finestra (`window_started_at`, `window_end`), `bucket_ref`, `blocking_layer=backend` e motivazione (`failure_category=RATE_LIMITED`). La chiusura avviene in tre casi:
  - una nuova failure dopo la scadenza;
  - un login riuscito dopo la scadenza;
  - la pulizia dei bucket scaduti da oltre un giorno.
- **`bucket_ref`:** `HMAC-SHA-256(AUDIT_IP_HMAC_KEY, "salus:throttle-bucket-ref:v2|" ‖ bucket_hash ‖ "|" ‖ window_started_at UTC)`, troncato a 32 cifre esadecimali. È uno pseudonimo con chiave valido **per finestra**: correla attivazione e riepilogo della stessa finestra, ma non collega la stessa coppia (identificativo, client) tra finestre o giorni, come la rotazione giornaliera di `source_ip_hash`. Non contiene l'HMAC grezzo, l'identificativo o l'indirizzo. Gli istanti nei metadata sono in UTC.
- **Visibilità per gli Auditor:** il riepilogo non ha actor né target. Lo scope degli Auditor mostra solo gli eventi di cui può provare la proprietà, quindi un Auditor limitato a un'organizzazione non lo vede (BY DESIGN dello scope esistente). L'attivazione ha target `User` quando l'account esiste.
- **Migrazione:** l'upgrade rivalida il CHECK ampliato su tutte le righe di `audit_events` sotto lock esclusivo. Va bene alla scala della tesi; in produzione si userebbe `NOT VALID` seguito da `VALIDATE`. Il downgrade elimina i contatori delle finestre ancora aperte senza scrivere un riepilogo.
- **Immutabilità:** nessun evento esistente viene modificato. La migrazione `20261129_0018` sostituisce solo il CHECK dell'allowlist dei metadata, ampliandolo; il downgrade ripristina quello precedente `NOT VALID`, per non toccare le righe già scritte.
- **Residuo dichiarato:** finché la finestra non viene chiusa, il conteggio vive solo nella tabella tecnica. Su un sistema inattivo il riepilogo arriva alla prima chiusura successiva (pulizia inclusa), non allo scadere esatto della finestra.
- **Contatori:** `attempt_count` (SMALLINT) satura a 32767; `blocked_count` (INTEGER) a 2.000.000.000.
- **Livello nginx (§5):** i rifiuti del limite nginx non raggiungono il backend. Ognuno produce una riga JSON senza indirizzi nel log di accesso del container (`blocking_layer=nginx`, zona, motivazione, istante, status). Conteggio, prima e ultima occorrenza e finestra si ricavano dalle righe. **Un identificativo protetto del bucket non è producibile con nginx core:** requisito NON SODDISFATTO per questo livello, a backlog.

### 3. Pulizia dei bucket
- Opportunistica durante una failure, limitata a 500 righe per volta, con `FOR UPDATE SKIP LOCKED` e il bucket corrente escluso.
- Seleziona le righe, scrive i riepiloghi delle finestre che avevano rifiutato richieste, poi cancella esattamente quelle righe. Un unico `DELETE … IN (SELECT … LIMIT … SKIP LOCKED)` aveva cancellato tutte le righe scadute nella suite completa.

### 4. Identificazione del client (F-B)
- **nginx** è il bordo:
  - `X-Forwarded-For $remote_addr` sovrascrive l'header, non lo accoda;
  - `X-Real-IP` e `Forwarded` vengono rimossi;
  - le stesse direttive valgono su ogni location proxata (`/api/`, `/health`, `/ready`).
  - Il backend legge solo `X-Forwarded-For`; Uvicorn gira con `--no-proxy-headers`.
- **`TRUSTED_PROXIES`** contiene solo il proxy che parla con il backend:
  - **`dns:<nome>`** (nuovo): il backend risolve il nome del servizio **solo quando una richiesta porta `X-Forwarded-For`** (non per gli healthcheck), con TTL di 10 s, TTL negativo di 1 s dopo un errore e senza bloccare l'event loop. Ogni risposta è fidata come singolo host (`/32` o `/128`); al massimo 8 risposte per nome; scartate le risposte non specificate, multicast o con zona. Qualunque errore di risoluzione non fida niente per quel nome e viene segnalato una sola volta (`trusted_proxy_resolution`, `failed_closed`). Segue la ricreazione dei container come fa nginx per `web`. Con un DNS bloccato, una risoluzione può attendere fino a 2 s ogni 10 s, solo per le richieste con header inoltrato.
  - **CIDR espliciti:** rifiutati all'avvio `/0`, prefissi IPv4 sotto `/8`, IPv6 sotto `/32` e le voci IPv4-mapped. Nomi senza `dns:` o malformati (`*`, `bad_host`, `a..b`) sono rifiutati all'avvio.
  - **Configurazione distribuita:** `Setup_Salus_V5.ps1` e l'esempio demo di `operations-plan.md` usano `dns:frontend`, al posto di `127.0.0.1/32` e `172.16.0.0/12`, entrambi incoerenti con la topologia Compose. `compose.v2.yml` lascia la variabile obbligatoria (`:?`).
  - **Installazioni esistenti:** l'env file non viene rigenerato dal Setup. Serve una modifica manuale di una riga (`SALUS_TRUSTED_PROXIES=dns:frontend`), fatta dall'utente perché i file `.env*` sono protetti.
- **Segnale di configurazione errata:** un `X-Forwarded-For` ricevuto da un peer non fidato viene ignorato e segnalato una volta per processo (`trusted_proxy_mismatch`), senza indirizzi.
- **Risoluzione dell'indirizzo:**
  - IPv6 nativo supportato e canonicalizzato;
  - hop con zona (`%scope`), righe duplicate e catene malformate ricadono sul peer.

### 5. Limite complementare in nginx (B4)
- Solo per `POST /api/v2/auth/login`, chiave `$binary_remote_addr`: 30 al minuto, burst 20, `nodelay`, zona 10 MB.
- Definito dentro `location /api/`. Risponde `429` con lo stesso corpo JSON dell'API (header di sicurezza del server, senza `no-store` né `Retry-After`).
- Gli scarti sono registrati con il formato `salus_rate_limited` (JSON, nessun indirizzo, nessun header del client). `limit_req_log_level info` evita la riga dell'error log che contiene l'IP.
- Varianti di percorso e metodo provate a runtime: nessuna esegue un login fuori dal limite.
- IPv6: la chiave è l'indirizzo completo (rotazione nel `/64`, a backlog).
- **Aggiornamento C02 / C02.1 (2026-12-05, [ADR-042](ADR-042-mfa-account-security-c02.md) §C02.1 E3).** Il primo punto di questa sezione è superato:
  - C02 ha esteso il limite ai sei endpoint pre-autenticazione con credenziali (`/login`, `/login/verified`, `/login/verified/options`, `/password-recovery`, `/password-reset`, `/invitations/activate`), in un unico bucket per client.
  - C02.1 (revisione esterna C02-EXT-03) divide il bucket per famiglia, perché la saturazione del login ordinario bloccava anche il percorso alternativo verificato (provato a runtime). Famiglie: `login`; `alternative` (`/login/verified` e `/options`); `account` (recupero, reset, attivazione). Ogni famiglia ha 30 al minuto, burst 20, chiave `$binary_remote_addr`.
  - Un bucket aggregato sui sei endpoint (75 al minuto, burst 50) viene valutato per ultimo. Supera la somma di due famiglie qualsiasi, quindi due famiglie sature lasciano spazio alla terza (revisione di sicurezza C021-SR-03). Il margine è piccolo: con due famiglie sature dallo stesso indirizzo restano circa 15 richieste al minuto (75 − 60) e circa 9 richieste immediate (51 − 42) per la terza famiglia, condivise da tutti i client dietro quell'indirizzo. La prova runtime ha usato 12 richieste al minuto sul percorso alternativo; oltre 15 al minuto non è stato provato. Resta sotto la somma delle tre (90/60), quindi limita comunque il totale.
  - nginx addebita una richiesta a tutte le zone o a nessuna: una richiesta scartata dalla sua famiglia non consuma l'aggregato. Verificato a runtime.
  - **Rilassamento deliberato (C021-SR-04):** il tetto per client sui sei endpoint passa da 30/min (burst 20) a 75/min (burst 50). Il login ordinario resta a 30/20. Il lavoro Argon2 per client cresce di conseguenza. I limiti del backend restano la policy:
    - login: 5 errori per identificativo e client in 15 minuti;
    - percorso alternativo e recupero: budget di ADR-042 D5/D6.
  - La riga di log `salus_rate_limited` porta il campo `family` (`login`, `alternative`, `account`), un'etichetta limitata. Non porta né la zona né l'indirizzo.
  - **Residuo:** un flood deliberato della famiglia `alternative` dallo stesso indirizzo blocca il percorso alternativo degli altri utenti dietro lo stesso NAT. Nessun limite per indirizzo può impedirlo. La disponibilità dell'account non è dichiarata risolta (C02-BL-21).

## Sicurezza e disponibilità (decisione dell'utente: opzione A come requisito, PARTIAL mantenuto)
- Con indirizzi client distinti, un terzo non blocca gli altri utenti: il bucket è per `(identificativo, client)` e il limite nginx è per client.
- **Non basta:**
  - dietro un NAT condiviso (studio, ospedale, operatore mobile) un terzo con lo stesso indirizzo può tenere bloccato un account con 5 richieste ogni 15 minuti, anche con la password corretta del titolare;
  - un utente che supera 30 login al minuto blocca il login degli altri utenti dietro lo stesso NAT per circa un minuto.
  - Verificato a runtime con due account sintetici dietro la stessa origine (`LOTTO_3_RATE_LIMIT_TEST_MATRIX.csv`, righe NAT).
- **Docker Desktop:** tutti i client dell'host appaiono come il gateway della rete `edge`. Localmente vale il caso NAT.
- Il requisito resta **PARTIAL** finché ADR-040 (C02) non introduce il percorso alternativo verificato durante il blocco. L'MFA da sola non risolve il DoS.
- **Attacco distribuito:** 5·N tentativi per account con N indirizzi. Un blocco globale per account resta escluso (ADR-020), perché sarebbe attivabile da terzi.
- **Side channel:** nelle prove, la risposta bloccata non dipende dall'esistenza dell'account (stesso stato, corpo e insieme di header). Il tempo distingue lo stato di blocco, non l'esistenza; l'assenza di side channel temporali non è dichiarata.

## Precondizioni di deployment
- Il bordo deve vedere gli indirizzi reali dei client. Dietro un bilanciatore serve una configurazione `set_real_ip_from` progettata e testata a parte.
- `TRUSTED_PROXIES` deve essere `dns:frontend`, o l'indirizzo di nginx se fissato da un override. Non va mai ampliato a intervalli.
- La porta pubblicata va legata esplicitamente (`SALUS_FRONTEND_PORT=127.0.0.1:<porta>` in locale, come fa il Setup).

## Test
- Unit e integrazione: `tests_v2/test_l3_auth_throttle.py`, `test_l3_throttle_audit.py`, `test_l3_proxy_trust.py`, `test_l3_proxy_resolution.py`, `test_l3_session_regressions.py`.
- Runtime: `LOTTO_3_TRUSTED_PROXY_MATRIX.csv`, `LOTTO_3_RATE_LIMIT_TEST_MATRIX.csv`.
