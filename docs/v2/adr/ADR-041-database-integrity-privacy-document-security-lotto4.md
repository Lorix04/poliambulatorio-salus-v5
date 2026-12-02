# ADR-041 — Integrità del database, privacy, sicurezza dei documenti e ripristino (Lotto 4)

- **Stato:** proposto per il Lotto 4 (baseline locale `67677911`). Il commit del Lotto 4 richiede un'approvazione separata.
- **Contesto:**
  - DB-01 e DB-02 (C00, C01.1);
  - L2-BL-03, L2-BL-04, L2-BL-05 (Lotto 2);
  - L3-BL-C1, L3-BL-17, L3-BL-23 (Lotto 3);
  - NEW-01 (C01.1/C01.2);
  - i 5 test distruttivi mai eseguiti.
- **Principi:** nessuna regola clinica nuova. Le regole esistenti (ADR-037, ADR-038, `care-relationship-policy.md`, `audit-policy.md`) vengono applicate anche dove mancavano.

## Decisioni

### 1. Privilegi del ruolo runtime (DB-01, DB-02; migrazione `20261129_0020`)
- Il ruolo runtime (API e worker) mantiene solo i privilegi dei flussi supportati. Il modello canonico è `RUNTIME_TABLE_PRIVILEGES` in `app/v2/platform/privileges.py`:
  - DELETE solo su `auth_throttles`;
  - `allergies`, `medication_statements`, `problems` e `appointment_history` solo SELECT/INSERT: i servizi li inseriscono soltanto;
  - catalogo RBAC (`roles`, `permissions`, `role_permissions`): SELECT e UPDATE. L'UPDATE resta **solo** perché la guardia di autorizzazione blocca le righe `FOR SHARE`, e PostgreSQL lo richiede per i lock di riga. Qualunque scrittura effettiva di un ruolo diverso dal proprietario è respinta dal trigger `rbac_owner_only` (i lock di riga non attivano trigger);
  - i default privileges del proprietario non concedono più DELETE sulle tabelle future.
- **Migrazione `20261202_0021` (review database, finding F1):** in 0020 la funzione `rbac_owner_only()` usava `pg_class` senza schema e senza `search_path` fisso. Lo schema temporaneo della sessione viene cercato prima di `pg_catalog`, quindi un ruolo con privilegio TEMP poteva creare una propria tabella temporanea `pg_class` e superare il controllo del proprietario (riprodotto in sandbox: RED B15). La 0021 sostituisce la funzione con `pg_catalog.pg_class` esplicito e `SET search_path = pg_catalog, pg_temp`, come le funzioni `SECURITY DEFINER` della 0006. La 0020, già applicata su QA, non viene modificata.
- **Script di ripristino dei privilegi:** i nomi delle sequenze letti dal catalogo vengono quotati (`quote_ident`), come il nome del ruolo (finding F3).
- **Natura del rischio:** nessun percorso API raggiunge questi privilegi. Si tratta di hardening contro la compromissione del ruolo runtime, non di vulnerabilità sfruttabili via API.
- **Non applicato:** un trigger di immutabilità per campo su `observations` (correzione e invalidazione aggiornano stato e versione) e una protezione DELETE dedicata su `encounters`. Il DELETE è comunque revocato al ruolo runtime. Restano a backlog.

### 2. Ripristino e privilegi
- Backup e restore usano `--no-privileges`: un database ripristinato non ha alcun privilegio per il ruolo runtime, e l'applicazione fallisce in modo chiuso.
- Dopo un restore verificato, il proprietario esegue `scripts/apply_runtime_privileges_v2.py --target-database <clone> --runtime-role <ruolo>` con `SALUS_APPLY_RUNTIME_PRIVILEGES=1`. Lo script revoca tutto e ricrea esattamente il modello canonico, colonne di `audit_events` incluse.
- I default privileges non vengono ricreati sul clone: le tabelle create in seguito non avranno privilegi runtime finché non viene eseguita una migrazione o rieseguito lo script (fail-closed).

### 3. Documenti (L2-BL-04, L2-BL-05; migrazione `20261129_0019`)
- **Un solo collegamento ACTIVE per documento** (indice univoco parziale), coerente con il modello documentato «Document XOR Patient/Encounter/ReportVersion». I collegamenti REVOKED restano liberi. Se esistono già duplicati la migrazione si ferma e non cambia nulla: vanno esaminati a mano.
- **Allegati di un Encounter ENTERED_IN_ERROR:** stessa regola degli allegati di referto (ADR-038 §4).
  - L'apertura ordinaria risponde 409 `DOCUMENT_SOURCE_INVALIDATED`.
  - La consultazione storica esplicita (`?acknowledge_invalidated=true`) è auditata `HISTORICAL_ACKNOWLEDGED`, mai per il Patient.
  - La decisione è presa sotto lock condiviso: prima gli Encounter, poi i referti.
  - L'accesso resta solo a chi ha ancora una relazione valida. L'invalidazione revoca la relazione dell'appuntamento: è il comportamento esistente, invariato.
- **NEW-01:** l'API espone già entrambi i collegamenti (`replaces_public_id`, `superseded_by_public_id`) e `is_current` (C01.2). Nessuna modifica, solo un test di regressione su una catena a tre passi con invalidazione finale: nessun ripristino automatico.

### 4. Privacy e audit (L3-BL-C1, L2-BL-03)
- **Registro accessi del Patient** (L3-BL-C1):
  - mostra gli accessi agli allegati solo per versioni rilasciate (FINAL/AMENDED);
  - un allegato di bozza, anche di un referto invalidato prima del rilascio, non compare;
  - la visibilità si valuta alla lettura, come per `REPORT_READ`: rilasciata la versione, i suoi accessi precedenti compaiono;
  - gli accessi ai documenti collegati a un Encounter non compaiono, perché il Patient non vede quei documenti (BY DESIGN);
  - l'audit interno resta integro.
- **Letture negate di dossier ed Encounter** (L2-BL-03): sono auditate come `ACCESS_DENIED`/`DENIED`, in una transazione separata, con metadata costanti (`permission_code=clinical.dossier.read`, `reason_code=OUT_OF_SCOPE`) e il solo identificativo richiesto. La risposta e la registrazione sono identiche se il paziente esiste altrove o non esiste affatto (nessun oracolo).

### 5. Log e errori (L3-BL-17)
- `hide_parameters=True` sull'unica fabbrica di engine: API, worker, Alembic e script.
- Le eccezioni non gestite non arrivano più al server ASGI, che stampava il traceback completo. Il middleware risponde con l'envelope 500 generico, con `X-Request-ID` e header di sicurezza, e registra solo il tipo di eccezione.
- **Residuo:** un messaggio di errore di PostgreSQL può contenere il valore che lo ha causato (per esempio un cast non valido) e finisce nel log del server PostgreSQL. A backlog: configurazione del logging del database e validazione degli input prima della query.

### 6. HTTP (L3-BL-23, X-Forwarded-Proto)
- `redirect_slashes=False`: niente redirect automatico, il cui `Location` era costruito dall'header `Host` del client. I percorsi canonici restano invariati.
- I link di paginazione sono relativi (`path?query`). È un chiarimento del contratto `links` (`api-contracts.md`), compatibile con i client esistenti.
- **X-Forwarded-Proto:** un client può ottenere l'header HSTS su http, ma i browser lo ignorano su trasporto non sicuro (RFC 6797 §8.1) e il backend non legge quell'header. Informativo, nessuna modifica.

### 7. Test distruttivi e migrazioni
- I 5 test distruttivi si eseguono solo nel progetto sacrificabile dedicato `salus-v5-destructive-l4`: cluster su tmpfs, rete interna, nessuna porta.
- **Catena di migrazioni** verificata da 0016 a 0021, con andata e ritorno 0021 → 0018 → 0021. Effetti non annullabili con il downgrade:
  - 0017: il trigger di guardia resta, le partecipazioni chiuse restano chiuse;
  - 0018: i contatori aggregati vanno persi e il vincolo dei metadata torna `NOT VALID`;
  - 0019: l'indice viene solo rimosso;
  - 0020: i permessi sono riconcessi esattamente come prima;
  - 0021: la funzione torna al corpo della 0020, senza `search_path` fisso (cioè di nuovo vulnerabile allo shadowing).
