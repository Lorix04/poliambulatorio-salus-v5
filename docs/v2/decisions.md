# Registro delle decisioni

## C08 — 2026-12-16 (SysAdmin, governance amministrativa, integrità operativa)

Decisioni approvate e applicate; nessuna migrazione, nessun nuovo grant RBAC. I contratti sono nei documenti indicati.

- **Perimetro dell'HM di sede (Q03, Q04).** Vede e modifica solo il personale e i professionisti pertinenti alla sede; il primo legame professionista–sede spetta all'HM di organizzazione (`permission-matrix.md`).
- **Motivi e anteprima (Q02, Q08).** Liste chiuse per archiviare, ripristinare e riattivare; il ripristino riporta a INACTIVE e la riattivazione è un passo separato; anteprima obbligatoria anche per disattivare un Nurse (`state-machines.md`).
- **Attese sui lock (Q05).** Ogni scrittura autenticata V2 attende ogni lock al massimo 5 secondi, fino alla prima scrittura che conferma; `LOCK_WAIT_TIMEOUT` solo con rollback certo (`error-catalog.md`).
- **Conservazione dei token (OT-01, ADR-049).** Comando operativo `app.v2.operations.retention`, simulazione predefinita (`operations-plan.md`). I limiti di emissione per utente esistono ma senza configurazione sono disattivati (soglie per la sola QA: C08.1).

## C05.2-final — 2026-12-12 (chiusura tecnica Doctor)

[ADR-049](adr/ADR-049-server-operation-tokens-and-reconciliation.md), [ADR-048](adr/ADR-048-clinical-assertion-lifecycle-and-controlled-catalogs.md) rev. 5:
- **Token di operazione lato server (EXT-C051-01, EXT-C052-02).** I sette create del Doctor usano un token emesso dal server, legato a utente, organizzazione, operazione e bersaglio, consumato nella stessa transazione della scrittura. La riconciliazione è in sola lettura e sopravvive a riautenticazione, ricarica, chiusura della scheda e riavvio del browser, senza dati nel browser. Un nuovo valore identico richiede un'azione esplicita. Nessuna modifica RBAC; scadenza 12 h, conservazione 30 giorni (job di eliminazione in C08).
- **Riconciliazione delle valutazioni A–D (EXT-C052-01).** Dopo un 412 la UI confronta i dati della voce di storia alla versione attesa+1 (metodo ed esito, motivo, data, sostituta) e il suo autore (`is_self`). Non dichiara mai «non applicata» senza prova.
- **Catene di correzione delle allergie (M3c/M3b).** Mitigazione tecnica: avviso prudenziale «da rivalutare», nessuna conclusione automatica. La regola clinica resta aperta (validazione professionale).

## C04.2 — 2026-12-09 (chiusura Patient)

[ADR-046](adr/ADR-046-patient-portal-relink.md):
- **Ricollegamento del portale (F34).** Dopo una revoca, la Reception può ricollegare allo STESSO paziente l'account usato in precedenza, dopo aver verificato l'identità allo sportello. L'account deriva solo dallo storico dei link del paziente, mai da una corrispondenza di e-mail; deve essere attivo, PATIENT della stessa organizzazione e mai collegato ad altri pazienti, e la sua e-mail deve coincidere con quella del paziente. Il token va all'e-mail registrata; il riscatto impone una nuova password, non apre sessioni e conserva secondo fattore e codici di recupero; sessioni e token precedenti non tornano validi. Supera ADR-021 solo per questo caso.
- **Registro accessi (F49).** «Tu» solo per gli eventi dell'account del paziente stesso (`actor_user_id`) dentro una finestra di collegamento ACTIVE; gli eventi non attribuibili con certezza non sono elencati. Il campo `own` è calcolato dal server.

## C03.1 — 2026-12-06 (completezza Reception)

[ADR-044](adr/ADR-044-reception-check-in-rectification.md):
- **Rettifica del check-in.** Solo Reception, stesso giorno locale, Encounter `PLANNED` mai avviato e senza attività clinica, né referti o documenti clinici del paziente dal check-in; motivo a catalogo chiuso e paziente atteso come vincolo di destinazione. L'appuntamento torna `BOOKED` (slot occupato), l'Encounter diventa `CANCELLED` (stato terminale, protetto da trigger), revocate solo le relazioni nate da quel check-in; evento di storico `CHECK_IN_RECTIFIED` e audit dedicati. Non usa l'invalidazione clinica (ADR-037).
- **Notifiche Reception ([ADR-045](adr/ADR-045-reception-notifications.md)).** Eventi `RECEPTION` per prenotazione, spostamento e annullamento fatti dal Patient e `APPOINTMENT_CLOSURE_REQUIRED` per una visita avviata e poi invalidata; destinatari ricalcolati all'elaborazione (ruolo valido, account attivo, stessa organizzazione e sede); testi fissi non clinici; badge aggiornato ogni 60 s solo a scheda visibile, con letture in background che non prolungano la sessione (`X-Salus-Background: 1`). Notifiche conservate dopo un cambio di ruolo: BY DESIGN (link → 404).
- **Spostamento dopo l'inizio (F15, alternativa C di C03).** Consentito solo con motivo dedicato: `LATE_ARRIVAL`, `PATIENT_REQUEST_AFTER_START` o `ORGANIZATIONAL_DELAY`. Altrimenti 422 `RESCHEDULE_REASON_REQUIRED`. Nessuna assenza automatica; storico amministrativo esposto solo allo staff nel dettaglio (chiude C03-F12).
- **Coda delle chiusure (S6).** `GET /appointments/agenda?closure_state=TO_CLOSE` (proiezione solo Reception, con nome e data di nascita), con un giorno o un intervallo di giorni limitato e filtro di sede che restringe e non allarga.
- **Consensi (F34).** La Reception legge stato corrente e storico dei consensi del paziente (`GET /patients/{id}/consents`, auditato, senza operatore). Registra solo con canale in presenza o telefono. Contratto di correzione invariato (un record si corregge una volta, 409 `RESOURCE_CONFLICT` al secondo tentativo); la correzione prende il posto del record corretto, quindi correggere un record vecchio non scavalca una decisione più recente. Restano aperti, come proposta: catalogo delle finalità e identità di chi esprime il consenso (paziente o rappresentante).
- **Invariante modificato.** «Un Encounter per appuntamento» diventa «un Encounter non `CANCELLED` per appuntamento» (indice unico parziale); un nuovo check-in crea un nuovo Encounter e il ritardo segue l'ultimo `CHECKED_IN`. Migrazione `20261206_0024`.

## C03 — 2026-12-05 (Reception)

[ADR-043](adr/ADR-043-reception-checkin-window-and-administrative-closure.md):
- **Check-in.** Solo nel giorno locale della visita e per pazienti attivi; altrimenti 409 senza effetti.
- **Annullamento di un check-in da parte della Reception.** Non implementato: conflitto con ADR-037; alternative documentate.
- **MB-03.** Chiusura amministrativa delle visite avviate e poi invalidate: stato `CHECKED_IN` e occupazione invariati, evento di storico e audit, campo derivato `administratively_closed_at`. Migrazione `20261205_0023`.
- **Portale.** Stato del portale nel dettaglio paziente; revoca anche di un invito in attesa.
- **Sessione.** Contesto operatore (`workplace`) per i ruoli staff, solo visualizzazione.

## C02 — 2026-12-02 (autenticazione, MFA, sicurezza dell'account)

[ADR-042](adr/ADR-042-mfa-account-security-c02.md):
- **Fattori.** TOTP e passkey; codici di recupero monouso; seme cifrato AES-256-GCM con `MFA_ENCRYPTION_KEY`.
- **Policy.** MFA obbligatoria per i sei ruoli staff, facoltativa per i Patient; sessione pendente senza accesso applicativo.
- **Percorso alternativo durante il blocco.** Passkey robusta, variante codice PARTIAL.
- **Recupero password.** Solo per account ACTIVE, con budget; nessun aggiramento dell'MFA.
- **Gestione dei fattori.** Step-up di 10 minuti, chiusura delle altre sessioni al cambio di fattore, recupero assistito da amministratore.
- **Sessioni.** Un nuovo login chiude la sessione presentata (F9); il cambio di stato è auditato (F8).
- **Fase C11.** Aggiunta formalmente come collaudo integrato finale: `roadmap.md`, sezione «Collaudo V5 — fasi C00–C11».

## Lotto 4 — 2026-11-30 (integrità del database, privacy, documenti, ripristino)

[ADR-041](adr/ADR-041-database-integrity-privacy-document-security-lotto4.md):
- privilegi minimi del ruolo runtime, con trigger sul catalogo RBAC (migrazione 0020, `search_path` fissato dalla 0021) e script dei privilegi dopo il restore;
- un solo collegamento attivo per documento (0019); allegati di Encounter invalidati come quelli dei referti;
- registro Patient senza allegati di versioni mai rilasciate; dinieghi di dossier ed Encounter auditati;
- parametri SQL nascosti ed errori 500 senza traceback; nessun redirect dal `Host`, link di paginazione relativi.

## Lotto 3 — decisioni dell'utente (2026-11-29)

- Correzioni SEC-03 e F-B mantenute; nessun ritorno al comportamento precedente.
- Opzione A di ADR-039 approvata come requisito infrastrutturale, **non** come soluzione definitiva: il requisito «nessun blocco di altri utenti» resta **PARTIAL**.
- `TRUSTED_PROXIES` della configurazione distribuita: `dns:frontend` (ADR-039 §4).
- MFA obbligatoria per i sei ruoli staff/amministrativi prima della produzione, Patient da valutare, autenticazione adattiva durante il blocco: [ADR-040](adr/ADR-040-mfa-and-adaptive-authentication-requirement.md), fase C02 e gate di produzione.
- Audit aggregato delle richieste già bloccate approvato con condizioni: eventi individuali per login, failure elaborate, attivazione e revoche; riepilogo per finestra (ADR-039 §2).

## Lotto 3 — 2026-11-29 (autenticazione, rate limiting, proxy fidati)

[ADR-039](adr/ADR-039-authentication-throttle-and-trusted-proxy.md) attua la policy di throttle già documentata, senza cambiarla:
- `429` generico per ogni richiesta della finestra dopo la quinta failure, password corretta inclusa, senza Argon2;
- tentativi bloccati aggregati: attivazione individuale (`AUTH_THROTTLE_ACTIVATED`) e un riepilogo per finestra chiusa (`AUTH_THROTTLE_SUMMARY`);
- nginx sovrascrive `X-Forwarded-For`; `TRUSTED_PROXIES` deve indicare solo il proxy: è una raccomandazione di configurazione, mentre il codice rifiuta solo `/0`, i prefissi IPv4 sotto `/8`, quelli IPv6 sotto `/32` e le voci IPv4-mapped; IPv6 supportato;
- limite nginx complementare sul login;
- precondizione: il bordo deve vedere indirizzi client distinti (non vale su Docker Desktop locale).

## Correzione V5 autorizzata — 2026-11-29 (C01.2 e C01.2 final)

[ADR-037](adr/ADR-037-encounter-invalidation-and-current-projections.md) registra le decisioni approvate dall'utente:
- invalidazione dell'accesso clinico riservata al Doctor responsabile;
- bozze conservate e bloccate;
- referti invalidati marcati con l'avvertenza approvata e leggibili solo da soggetti clinici autorizzati;
- nuovo referto con identità propria dopo un'invalidazione;
- proiezioni correnti senza parametri invalidati, sostituiti o provenienti da accessi invalidati;
- correzione invalidata senza ripristino automatico dell'originale;
- allergie note solo da accessi invalidati marcate "Da verificare";
- preliminari distinti;
- appuntamento annullato solo se l'Encounter non era avviato, altrimenti `CHECKED_IN` con flag derivato.

Migrazione `20261129_0017` forward-only. Rinvii: verifica autorizzata delle allergie, interruzione della prestazione come esito distinto.

## Correzione V5 autorizzata — 2026-10-29

[ADR-036](adr/ADR-036-care-relationship-site-snapshot.md) introduce snapshot di
sede per CareRelationship e migrazione limitata ai database di test verificati.
La scelta è stata autorizzata dall'utente durante il collaudo V5; non avanza una
fase della roadmap né introduce permission. Legacy manuali ambigue restano
UNRESOLVED, senza inferenze da assegnazioni attuali.

## Decisione corrente F29

[ADR-021](adr/ADR-021-single-role-account-contexts.md) risolve B29-01 e approva il
modello A: account/e-mail distinti fra Patient, Staff e Administration, e-mail
globalmente unique. Reassignment solo amministrativo, nuova riga, revoca globale
sessioni e audit atomico. I parametri/evidence F0–F28 sotto sono storici dove
superseded; nessun nuovo schema implementato. Gap nell'[impact plan](ui-redesign-impact-plan.md).

## Decisioni congelate

| ID | Decisione | Stato |
|---|---|---|
| ADR-001 | Modular Monolith con confini applicativi | Accepted |
| ADR-002 | PostgreSQL unico database runtime V2 | Accepted |
| ADR-003 | Sessioni opache server-side | Accepted; switch/timeout alternatives superseded by ADR-021 |
| ADR-004 | Un solo active role per sessione (HISTORICAL RC1) | Superseded by ADR-021 |
| ADR-005 | CareRelationship deterministica e time-bounded | Accepted |
| ADR-006 | Slot liberi calcolati e rivalidati | Accepted |
| ADR-007 | Constraint PostgreSQL sugli overlap tramite occupancy comune | Accepted |
| ADR-008 | First-available ordinato deterministicamente | Accepted |
| ADR-009 | Room allocata dal backend | Accepted |
| ADR-010 | Europe/Rome con timestamp aware | Accepted |
| ADR-011 | API versionata `/api/v2` | Accepted |
| ADR-012 | Vanilla JS con ES Modules progressivi | Accepted |
| ADR-013 | Storage documenti controllato e separato | Accepted |
| ADR-014 | Transactional Outbox limitato | Accepted |
| ADR-015 | Notifiche in-app nel Core | Accepted |
| ADR-016 | AuditEvent sincrono | Accepted |
| ADR-017 | Versioning ottimistico degli aggregate critici | Accepted |
| ADR-018 | Migrazioni classificate e rollback esplicito | Accepted |
| ADR-019 | Configurazione runtime e sicurezza database test | Accepted |
| ADR-020 | Stateful Identity Security Model | Accepted; multi-role/switch superseded by ADR-021 |
| ADR-021 | Single-role accounts, contesti separati e UserRole storico | Accepted — F29, 2026-09-17 |

Gli ADR completi sono in [`adr/`](adr/).

## Parametri Core risolti in FASE 0

- public ID: UUID v4 server-generated, immutabile, non sequenziale all'esterno;
- timezone organizzativa: `Europe/Rome`; persistenza degli istanti in UTC `timestamptz`;
- booking horizon: 180 giorni; step slot: 15 minuti;
- cancellazione/riprogrammazione paziente: almeno 24 ore prima;
- late threshold: 10 minuti derivato; no-show eleggibile dopo 15 minuti e confermato manualmente;
- follow-up: 30 giorni dalla completion dell'Encounter;
- invito: 24 ore, monouso; password reset: 30 minuti, monouso;
- idempotency booking: 24 ore, scope user+endpoint+key e fingerprint SHA-256 canonicale;
- pagination: default 25, massimo 100;
- documenti: PDF/JPEG/PNG validati, massimo 10 MiB, SHA-256;
- sessione DEMO configurabile: Staff idle 30 minuti/absolute 8 ore; Patient idle 60 minuti/absolute 24 ore; revoca immediata server-side;
- optimistic concurrency: `If-Match`/`ETag` sul contatore `version`.

## Support matrix Core

Python `3.12.x`, PostgreSQL `17.x` con `btree_gist`, SQLAlchemy `2.0.x`, `psycopg 3.x` e una linea Alembic compatibile con SQLAlchemy 2.0 sono congelati. FastAPI/Pydantic restano su una combinazione compatibile con V1 e Python 3.12 senza cambi major non necessari. Le patch esatte vengono scelte e bloccate in FASE 1 e registrate per ogni release.

La readiness è incrementale: FASE 1 verifica configurazione, PostgreSQL e Alembic; FASE 11 aggiunge document storage; FASE 12 aggiunge worker/outbox se presente. Non si dichiara non-ready per una capability non ancora installata.

## Parametri implementativi FASE 1

La Platform V2 vive in `app/v2/` nel Modular Monolith, usa l'entry point
`app.v2.main:app` e conserva `app.main:app` come V1 immutata. Le versioni risolte
sono Python 3.12.13, PostgreSQL 17.11, SQLAlchemy 2.0.36, psycopg 3.3.4,
Alembic 1.19.1, FastAPI 0.115.6, Pydantic 2.10.4, pydantic-settings 2.15.0 e
tzdata 2026.3. La baseline Alembic `20260824_0001` è `DOWNGRADE_SAFE` e non
crea entità di dominio.

L'implementazione Identity FASE 2 usa `pwdlib 0.3.1` mantenendo invariato il
profilo Argon2id congelato. Le pseudonimizzazioni a bassa entropia usano due
chiavi HMAC-SHA-256 obbligatorie e distinte; i token ad alta entropia restano
digest SHA-256 come previsto da ADR-020.

## Configurazione Core

`APP_ENV` è obbligatoria senza default e ammette esclusivamente `development`, `test`, `demo`, `production_like`. `DATABASE_URL` è obbligatoria senza default e usa PostgreSQL/psycopg; `ORGANIZATION_TIMEZONE` ha default `Europe/Rome`. Process environment prevale su `.env`, consentito solo per development/test/demo; `production_like` usa process environment/secret injection. Configurazione invalida fallisce prima di Engine/server senza fallback SQLite.

Il guard DB mutativo richiede insieme `APP_ENV=test`, `SALUS_TEST_DATABASE=1` esatto, DSN PostgreSQL/psycopg e un dbname che sia esattamente `salus_test` oppure `salus_test_<suffix>` conforme a `^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$`. La specifica e il rationale sono in ADR-019.

## Ambiguità e compatibilità V1

Nessuna ambiguità bloccante resta aperta per il re-audit. Il profilo Argon2id FASE 2 è fissato a 19456 KiB/2/1 con salt 16/hash 32 e deve essere benchmarkato senza autotuning; budget connessioni e soglie di alert hanno criteri e fase di misura definiti, ma non cambiano il modello architetturale.

La V1 non ha concetti equivalenti per account, room, service, care relationship o audit. Non si inventano valori clinici: i dati mancanti sono colmati solo da mapping espliciti, record tecnici di migrazione o coda di remediation. Si veda [migration-plan.md](migration-plan.md).

## Architecture Freeze Identity FASE 2

ADR-020 congela il profilo Identity stateful e il sequencing: FASE 2 crea User/Role/Session/token/throttle e AuditEvent minimale; FASE 3 catalogo Permission/enforcement RBAC e API admin; FASE 4 Organization/Patient master/StaffMember/scope; FASE 8 PatientAccountLink; FASE 9 CareRelationship resource-aware; FASE 12 query/governance Audit; FASE 18 password blocklist e hardening distribuito/proxy-aware. Nessuna entità deferred compare nella migration Identity.

Il contratto persistence finale congela inoltre `User` con campi, CHECK, version/credential_version, timestamp e indici espliciti; `AuditEvent` con FK actor interne nullable `RESTRICT`, snapshot ruolo/target, outcome checked, JSONB allowlisted, IP hash, schema version e indici minimi. La FASE 8 richiede una revision Alembic propria attesa `DOWNGRADE_SAFE` per PatientAccountLink e le sole estensioni Identity del Patient Portal.

## Regola di modifica

Una decisione Accepted non si modifica in-place: un nuovo ADR deve indicare `Supersedes`, motivazione, impatto su schema/API/security/migration e aggiornare roadmap e traceability. Una semplice scelta implementativa può essere registrata qui solo se non cambia i contratti congelati.

## Errata dell'audit Architecture Freeze

La revisione pre-implementazione del 2026-08-23 ha corretto ambiguità e contraddizioni interne prima che esistesse codice V2. Gli ADR pertinenti sono stati chiariti in-place su richiesta della revisione perché non viene sostituita un'implementazione o una decisione rilasciata: support matrix/readiness, User/Session, CareRelationship, ResourceOccupancy/lock, masking 403/404, Report/Document, Audit/Outbox, pricing, import, performance, UAT e CI ora hanno una sola regola normativa. Il gate finale del 2026-08-24 ha inoltre congelato record storici PatientAccountLink, configurazione FASE 1 tramite ADR-019 e stato Document `PENDING_UPLOAD`. Modifiche successive tornano alla normale regola `Supersedes`.

## C08.1 — 2026-12-17 (chiusura tecnica)

- **C08-Q10.** Disattivare, archiviare, riattivare o ripristinare una sede spetta all'HM di organizzazione (`permission-matrix.md`).
- **C08-Q11.** Prima di perdere valori digitati e non inviati il Nurse riceve una domanda: quando lascia l’attività o la pagina, quando esce, e quando rilegge le rilevazioni dopo un esito non confermato. Non è coperto ciò che viene scritto nei pochi istanti in cui quella rilettura è già in corso. «Annulla» li azzera subito: è il suo scopo. Un’uscita obbligata (sessione scaduta o revocata) non chiede nulla. Nessuna bozza è conservata: il recupero automatico resta sospeso (C06.1).
- **C08-Q12, EXT-C08-01.** Ordine dei lock: account (`users`), assegnazione di ruolo, sessioni; nel portale il paziente è l'unico punto che ordina le scritture sul profilo, e nessuna lettura condivisa viene poi innalzata a esclusiva.
- **OT-01.** Soglie iniziali solo per la QA: 50 token utilizzabili e 300 emissioni l'ora per utente. Esecuzione giornaliera predisposta, non pianificata (`operations-plan.md`).
- **EXT-C08-03, rinviata a C09.** Le pagine dell'Auditor e del SysAdmin mostrano poche colonne degli eventi, ma l'API restituisce anche identificativi, metadati e versione dello schema: ciò che la pagina nasconde non è protetto. Il contratto dell'Auditor non è stato modificato.

## C09 — 2026-12-17 (Auditor)

- **Rifiuti.** Un solo meccanismo registra ogni rifiuto autorizzativo, una volta per richiesta (`audit-policy.md`, C09). Nessun nuovo permesso, codice evento, vincolo o migrazione.
- **EXT-C08-03, chiusa per la parte del server.** Il SysAdmin non riceve più l'identificativo di risorse cliniche o amministrative; motivi digitati a mano e valori fuori forma sono sostituiti per entrambi i lettori.
- **Esportazione.** Il troncamento è dichiarato nel manifesto; la pagina protegge l'invio, non ripete da sola e ricalcola l'impronta nel browser.
- **Motivi.** Il registro mostra soltanto i motivi noti all'applicazione (`KNOWN_REASONS`); ogni altro valore è `UNCODED_REASON` per Auditor e SysAdmin. Gli eventi conservati non cambiano.
- **Tipi di risorsa dei rifiuti.** Il tipo registrato è quello dell'identificativo registrato (per esempio `Practitioner` per template, eccezioni e ruoli del professionista; `Organization` per creazioni a livello di organizzazione).
- **Prima pagina del registro.** Anche la prima pagina si ferma all'istante `as_of` che dichiara.
- **Risposte cambiate.** Elenco in `api-contracts.md`, sezione «C09 — risposte cambiate dalla regola unica dei rifiuti».
- **In attesa di decisione.** Le domande C09-Q01… sono nel registro della consegna C09: perimetro dei tipi amministrativi, letture organizzative dell'Auditor di sede, motivi digitati dalla Reception, attribuzione alla sede dell'attore, migrazione 0028.

### C09.1 — esiti delle decisioni C09 (approvate dal proprietario il 19/12/2026)

- **Q01, opzione B.** L'Auditor legge gli eventi amministrativi il cui target dimostra per tipo l'organizzazione o la sede (`audit-policy.md`, sezione C09.1); identità e catalogo globale restano esclusi. Filtri dell'interfaccia allineati.
- **Q02.** L'Auditor di sede ha le letture di governance dell'Health Manager di sede (`governance/membership.py` `site_of`, `organization/service.py`). Nessun grant rimosso.
- **Q03.** Le liste chiuse approvate esistono solo per rettifica del check-in e spostamento dopo l'inizio; annullamento, assenza, chiusura amministrativa e spostamento prima dell'inizio restano a testo libero: PARTIAL, lista da decidere dal proprietario.
- **Q07, Q08, Q09.** Nurse sul completamento: 403 con evento; assegnazione su accesso concluso: 409; appuntamenti, check-in e account estranei: regola unica dei rifiuti (`api-contracts.md`, sezione C09.1).
- **Motivo dell'esportazione (EXT-C09-03).** `VERIFICA_ACCESSI` è riconosciuto per il solo `AUDIT_EXPORT_CREATED` (`EVENT_REASONS`).
- **Q04, Q05, Q06, Q10, Q11.** Nessun cambiamento: 0028 resta una proposta, nessuna politica temporale nuova, nessun limite di volume, comportamento dei clinici invariato, funzioni facoltative rinviate.
