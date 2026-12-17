# Data lifecycle e retention

## Principi

Archive/disability preserva riferimenti; hard delete è eccezionale, autorizzato e auditable. Retention parte da un evento definito, usa Clock e può essere sospesa da legal hold. Le sole finestre tecniche Core già approvate sono indicate sotto. Retention clinica, documentale, audit e notification reale dipende dalla policy deployment/privacy e non riceve un default automatico nel prototipo della tesi.

| Categoria | Stato terminale | Retention baseline | Azione a scadenza |
|---|---|---:|---|
| sessione | revoked/expired | 30 giorni | purge token hash e metadata non necessario; conserva audit |
| invitation/reset | used/expired/revoked | 7 giorni | purge record/token hash; conserva audit senza token |
| idempotency | completed | 24 ore | purge controllato dopo nessun retry possibile |
| outbox processed | processed | nessun purge automatico Core | conserva finché una futura policy non definisce dedupe/riferimenti sicuri |
| notification | read/archived | nessun purge automatico Core | archive logico; futura retention separata dall'Outbox |
| availability exception/block | expired/cancelled | policy deployment | archive; preserva riferimenti Appointment |
| User/Staff/Practitioner | disabled/archived | policy deployment/privacy | preserva riferimenti; nessuna pseudonimizzazione automatica Core |
| Patient/Appointment/Encounter/Report/Document | archived/terminale | policy clinica/privacy esterna | nessun purge automatico Core |
| ConsentRecord/PrivacyNotice | superseded/withdrawn | policy privacy esterna | prova di consenso append-only finché autorizzato |
| AuditEvent | append-only | nessun purge automatico Core | nessuna delete applicativa; retention deployment/privacy futura |

## Lifecycle operativo

- Session expiry è server-side: idle Staff 30m/Patient 60m e absolute Staff 8h/Patient 24h. Solo richieste API autenticate e autorizzate per l'endpoint aggiornano activity; health/ready/static/anonime/401/403 e le letture in background con `X-Salus-Background: 1` (ADR-045 D6) non la aggiornano e l'idle non supera mai l'absolute expiry.
- Session, Invitation e Reset persistono solo digest SHA-256 dei rispettivi raw token CSPRNG; activation/reset consumano il record con lock concorrente e non creano automaticamente una Session.
- `active` risorsa utilizzabile; `inactive` non usabile per nuovi flussi ma visibile nello storico; `archived` fuori dalle liste ordinarie e immutabile salvo restore autorizzato. Per Practitioner e StaffMember si archivia soltanto da `inactive` (R01-B).
- Patient `deceased` blocca nuovi booking e account portal secondo governance, preservando dossier.
- Service/Room/Practitioner inattivi impediscono nuovi slot; appointment esistenti richiedono remediation esplicita, non cancellazione automatica.
- Document archive revoca download ordinario ma preserva bytes finché retention/legal hold lo richiede.
- La scadenza temporale di CareRelationship è valutata dinamicamente; un job può materializzare `EXPIRED` idempotentemente per query/audit.

## Purge fuori dal default Core

Il prototipo Core non esegue purge automatici di dati clinici, AuditEvent, OutboxEvent, Notification o document bytes. Se una policy deployment/privacy futura autorizza un purge, la sua implementazione dovrà essere una nuova decisione: dry-run, conteggi/public IDs, verifica FK/legal hold/backup, autorizzazione esplicita, batch, AuditEvent e coordinamento idempotente dei bytes. Non deve lasciare metadata AVAILABLE senza file né file orfano non tracciato.

Backup scaduti seguono la stessa retention e cancellazione verificata. Restore non riattiva automaticamente sessioni, token o outbox già processati.

## Controlli Core implementati in FASE 15

Le transizioni di `Organization`, `Location`, `Room`, `Specialty`,
`HealthcareService`, `Patient`, `StaffMember` e `Practitioner` sono comandi
espliciti con `If-Match`, motivo allowlisted, scope organizzativo e AuditEvent.
`archive` non esegue delete; `restore` riporta i master amministrativi a
`INACTIVE` (richiede una successiva attivazione deliberata), mentre un Patient
archiviato torna `ACTIVE`. `DECEASED` è terminale nel Core.

Le liste operative omettono gli archiviati, ma i direct-object storici restano
leggibili ai ruoli già autorizzati. Dal R01 vale anche per l'elenco dei
professionisti della governance e per i suoi conteggi; gli archiviati si leggono
con `GET /governance/practitioners?archived=true`. Un Patient non attivo non può aggiornare il
portale né essere usato per un nuovo booking. I writer lifecycle condividono i
lock globali deterministici con booking/scheduling per Organization, Location,
Room, Service, Patient e Practitioner. Una race produce il comando precedente
seguito dall'inactivation oppure il rifiuto del nuovo flusso. Appointment,
history, dossier, ReportVersion, Document, AuditEvent, OutboxEvent e Provenance
non sono modificati o cancellati dalla transizione.

Non esiste alcun endpoint Core di purge. `Document.legal_hold` e lo stato
`ARCHIVED` restano la superficie già predisposta per una futura policy
documentale approvata; FASE 15 non introduce cancellazione dei bytes.

## Effetti della riattivazione (R01, comportamento preesistente)

La disattivazione non chiude relazioni di cura, appuntamenti o assegnazioni infermieristiche. Se il professionista torna `ACTIVE` mentre questi record sono ancora validi (stato e finestra temporale), tornano ad avere effetto senza un ulteriore passaggio. Il R01 non modifica questo comportamento: l'anteprima mostra quanti record restano aperti, che vanno gestiti con le rispettive funzioni. Un eventuale riesame obbligatorio alla riattivazione è una decisione di governance aperta.

## Token operativi e chiavi di idempotenza clinica (C08, OT-01)

| Righe | Scadenza | Rimozione |
|---|---|---|
| `operation_tokens` | `retain_until`, 30 giorni dall'emissione (ADR-049) | processo operativo `app.v2.operations.retention`, avviato a mano; esecuzione giornaliera predisposta ma non pianificata (C08.1) |
| `idempotency_records` cliniche | `expires_at`, 24 ore | stesso processo, solo se richiesto con `--rows idempotency-records` |
| `idempotency_records` delle prenotazioni | politica precedente, invariata | — |

Il processo non tocca dati clinici, appuntamenti o AuditEvent. Nessuna pianificazione automatica è attiva. Dopo la rimozione un token `op_` non è più verificabile: la risposta è `OPERATION_UNKNOWN`, mai una prima esecuzione. Una chiave semplice rimossa è invece una chiave nuova: la stessa richiesta verrebbe registrata di nuovo. Procedura in [operations-plan.md](operations-plan.md#conservazione-dei-token-operativi-c08-ot-01).
