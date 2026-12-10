# Contratti API V2

## Convenzioni comuni

Base path `/api/v2`. JSON UTF-8, nomi `snake_case`, istanti RFC 3339 aware, ID esterni UUID. Success detail restituisce `data`; list restituisce `items`, `page`, `page_size`, `total`, `links`, con chiavi `previous`/`next` valorizzate o `null`; dal Lotto 4 i link sono relativi (`/api/v2/...?page=&page_size=`), mai costruiti dall'header `Host` (ADR-041 §6). Le route non hanno redirect automatico dello slash finale. Default page 25, massimo 100, ordine stabile con public ID tie-break. Response mutabili includono `version` e un ETag forte opaco legato a tipo, public UUID e versione; `PATCH` e action concorrenti richiedono esattamente quell'`If-Match`. Tag assente produce 428, tag malformed, stale o appartenente a un'altra risorsa produce 412, senza mutation, in coerenza con RFC 9110.

Ogni response HTTP restituisce `X-Request-ID`. Un valore client è accettato solo
se ASCII allowlisted (`A-Z`, `a-z`, cifre, `.`, `_`, `:`, `-`), lungo 1–128 e
senza whitespace/control character; altrimenti la richiesta termina con
`400 INVALID_REQUEST_ID`. Se assente il server genera un UUID. Il valore
normalizzato alimenta AuditEvent e Outbox delle operation che li producono.

Errori usano esclusivamente `{ "code": "...", "message": "...", "details": {} }`. Le mutazioni autenticate richiedono cookie Session, exact Origin policy e `X-CSRF-Token`; quelle anonime Identity sono JSON-only e applicano Origin/Referer/Fetch Metadata fail-closed. `X-Request-ID` viene accettato/creato e restituito, senza valore sensibile. Da FASE 3 i permessi sono combinati con active role, scope, relationship e field visibility.

## Platform FASE 1

| Method/path | Auth | Output | Semantica | Status/errori |
|---|---|---|---|---|
| `GET /health` | pubblico | `status=ALIVE` | sola process liveness, nessuna dipendenza | 200 |
| `GET /ready` | pubblico minimale | stato e tre booleani non sensibili | config valida, PostgreSQL raggiungibile, Alembic current=head | 200 `READY`; 503 `NOT_READY` |
| `GET /api/v2` | pubblico | nome tecnico e versione namespace | prova esclusivamente la foundation versionata | 200 |

`/ready` non espone DSN, eccezioni o versioni. Document storage e worker/outbox
entrano nel probe soltanto nelle fasi 11 e 12.

## Lifecycle governance (FASE 15)

`POST /api/v2/admin/lifecycle/{resource_type}/{public_id}/{action}` richiede
sessione, CSRF, capability di gestione esistente e `If-Match`. I resource type
Core sono `organizations`, `locations`, `rooms`, `specialties`, `services`,
`patients`, `staff`, `practitioners`; le action sono `activate`, `inactivate`, `archive`,
`restore` e, soltanto per Patient, `mark-deceased`. L'input contiene il solo
`reason_code` amministrativo. Successo `200` con public ID, stato e versione;
`428/412` per precondition mancante/stale, `409 INVALID_STATE_TRANSITION` per
transizione non ammessa e masked `404` per risorsa fuori scope. Non esiste una
route delete/purge Core.

`POST /api/v2/admin/documents/{public_id}/archive|restore` richiede
`document.lifecycle.manage`, scope Organization, motivo e `If-Match`. Archive
preserva i bytes e revoca il download ordinario; restore torna `AVAILABLE`
soltanto dopo verifica size/SHA-256 dei bytes. Un Document in legal hold può
essere archiviato ma non cancellato; il Core non espone cancellazione.

## Auth e contesto — CURRENT POST-RC1 DESIGN CONTRACT

[ADR-021](adr/ADR-021-single-role-account-contexts.md) prevale sul contratto Identity
RC1. F30 implementa il contratto single-role e la snapshot OpenAPI versionata lo
rappresenta. Il contratto RC1 resta recuperabile dal tag `v2.0.0-rc1`.

| Path esistente (prefisso /api/v2) | Contratto implementato F30 |
|---|---|
| POST /auth/login | Credenziali e contesto di ingresso validato server-side; un solo ruolo corrente utilizzabile; nessuna scelta ruolo. Cookie solo dopo verifica di stato, ruolo e compatibilità del contesto. A throttle attivo `429 RATE_LIMITED` generico per ogni richiesta della finestra, password corretta inclusa; anche nginx può rispondere `429` con lo stesso corpo JSON (ADR-039). C04.1 F34: un account PATIENT senza `PatientAccountLink` ACTIVE riceve, solo dopo la verifica della password, `403 PORTAL_ACCESS_UNAVAILABLE` e nessuna sessione; con un secondo fattore attivo il controllo avviene al completamento (`/auth/mfa/verify`, `/auth/login/verified`). Ogni richiesta autenticata e la transazione protetta ricontrollano il collegamento: se non è più ACTIVE la sessione viene revocata (`401 SESSION_REVOKED`). |
| GET /auth/session | Principal minimo, contesto, ruolo passivo, capability del solo ruolo corrente, expiry e CSRF. Nessun elenco di ruoli alternativi. Con MFA soddisfatta e ruolo staff: `workplace {display_name, organization_name, location_name}` (`location_name=null` = tutte le sedi), solo visualizzazione (ADR-043 D5). |
| POST /auth/logout | Revoca current Session e audit nella stessa transazione; clear cookie. |
| POST /auth/password-recovery | Risposta generica, rate limit, token/delivery sicuri invariati. |
| POST /auth/password-reset | Consume single-use, aggiornamento credenziale, revoca sessioni e audit; nessun login automatico. |
| POST /auth/invitations/activate | Attivazione atomica e single-use, nessun login automatico; Patient redemption non riusa alcun User preesistente. |

`POST /auth/login` accetta esattamente `email`, `password` e `account_context`,
dove il contesto è `PATIENT`, `STAFF` o `ADMINISTRATION`; campi extra sono
rifiutati. Le route UI sono `/patient/login`, `/staff/login` e
`/administration/login` e usano lo stesso endpoint Identity.
Il backend determina workspace e capability dall'assegnazione corrente verificata,
mai dal path o da un ruolo inviato dal browser. Contesto incompatibile: deny-by-default,
nessuna sessione per il workspace richiesto e nessuna conversione o escalation.

**HISTORICAL RC1, rimosso dal runtime F30:** `POST /auth/context`,
`user_role_public_id` come selettore di login, `eligible_roles`,
`ROLE_SELECTION_REQUIRED`, ruolo scelto dall'utente e rotazione per switch.
La revoca di tutte le sessioni per reassignment amministrativo sostituisce quel
flusso; nessuna sessione passa alla nuova assegnazione. Lo storico resta leggibile.

Patient invitation redemption: collisione e-mail con QUALSIASI User, incluso
PATIENT, produce `400 INVALID_OR_EXPIRED_TOKEN`, indistinguibile da token non
utilizzabile; niente auto-link,
riuso, conversione o secondo ruolo. Occorre un indirizzo distinto.
`PatientAccountLink` resta un contratto separato. Recovery/reset non sono strumenti
per aggirare la collisione.

Le altre sezioni mantengono i contratti di dominio; le descrizioni high-level non
garantiscono campi o accessi assenti nel runtime. [Catalogo visuale](ui-mockup-catalog.md)
e [gap verificati](ui-redesign-impact-plan.md) indicano le proiezioni ancora necessarie.

## Patient e organizzazione

La superficie FASE 4 usa i path completi `/api/v2/...`; le mutation admin
richiedono rispettivamente `organization.manage`, `catalog.manage` o
`staff.manage`. Le list response seguono il wrapper comune
`items/page/page_size/total/links`. Lo scope deriva soltanto dal UserRole attivo.

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /api/v2/patients` | Reception `patient.read.demographics` in F4 | q/status/sort/page → demographic summaries | Filter and stable order before pagination within the current organization, archives excluded | 200; 403,422 |
| `POST /api/v2/patients` | Reception `patient.create` | demographics → Patient | unique identity + audit same tx; ConsentRecord resta F8 | 201; 409,422 |
| `GET /api/v2/patients/{id}` | Reception scope in F4 | — → demographic DTO; con `patient.portal.invite` anche `portal_access {status: NONE\|INVITED\|INVITATION_EXPIRED\|ACTIVE\|REVOKED, invitation_expires_at, relink_available, relink_pending}` (ADR-043 D4, solo dettaglio; `relink_available`/`relink_pending` ADR-046 D8, C04.2/C04.3) | Organization predicate; sensitive read audit | 200; 404 masked |
| `PATCH /api/v2/patients/{id}` | Reception `patient.update` | contact fields + `If-Match` → Patient; partial update: omitted field unchanged, `null` or blank clears it (BE-02, C01.2) | optimistic version + audit; ETag response; C04.3 SEC-C043-01 (ADR-046): a change of the registered e-mail (normalized key, clearing included) withdraws a pending first-time portal invitation (link PENDING without account and ISSUED invitations → REVOKED, audit `PATIENT_ACCOUNT_LINK_REVOKED` `reason_code` `PATIENT_EMAIL_CHANGED`); a pending relink is untouched | 200; 412 PRECONDITION_FAILED; 428 PRECONDITION_REQUIRED |
| `POST /api/v2/patients/{id}/portal-invitations` (FASE 8) | Reception `patient.portal.invite` | channel, reason → invite summary | primo invito crea link PENDING; re-invito riusa lo stesso PENDING; dopo REVOKED crea un nuovo link storico; IdentityDelivery/audit; con un ricollegamento pendente (ADR-046) 409 | 202; 409 |
| `POST /api/v2/patients/{id}/portal-link/revoke` | Reception `patient.portal.invite` | reason → link summary | link ACTIVE: revoca e chiusura sessioni; link PENDING (invito mai riscattato, ADR-043 D4): link REVOKED e inviti ISSUED revocati; in entrambi i casi i token di reset password ISSUED dell'account sono revocati (C04.2, ADR-046 D5); audit `PATIENT_ACCOUNT_LINK_REVOKED` | 200; 404 senza link PENDING/ACTIVE; 409 se un invito è stato attivato durante la revoca (nessuna modifica, ripetere; C04.2) |
| `POST /api/v2/patients/{id}/portal-link/relink` (C04.2, ADR-046) | Reception `patient.portal.invite` | `reason_code` solo `IDENTITY_VERIFIED_AT_DESK` (422 altrimenti) → `{patient_account_link_public_id, status: PENDING, delivery_succeeded}` | ricollega l'account precedente di QUESTO paziente (ricavato solo dallo storico dei link, mai per e-mail): ACTIVE, stessa e-mail del paziente, mai collegato ad altri pazienti, ruolo PATIENT corrente nell'organizzazione; nuovo link PENDING (o riemissione sullo stesso PENDING), invito `PATIENT_PORTAL_RELINK` 24 h all'e-mail registrata; audit `PATIENT_ACCOUNT_LINK_RELINK_ISSUED` + `INVITATION_CREATED`. Il riscatto (`POST /auth/invitations/activate`) imposta una nuova password (diversa dalla precedente), non apre sessioni (204 senza cookie), mantiene secondo fattore e codici di recupero; audit `INVITATION_USED`, `PASSWORD_RESET_COMPLETED`, `PATIENT_ACCOUNT_LINK_RELINKED`. `GET /patients/{id}` espone `portal_access.relink_available` e (C04.3 R1) `portal_access.relink_pending`: un ricollegamento pendente non più ricollegabile rifiuta reinvio e ricollegamento (409), resta il ritiro | 202; 401; 403; 404 paziente fuori perimetro/non attivo; 409 `INVALID_STATE_TRANSITION` (nessun account precedente, link ACTIVE o primo invito pendente, account non ricollegabile); riscatto: 400 `INVALID_OR_EXPIRED_TOKEN` (token usato/scaduto/revocato o account non più ACTIVE), 409 (condizioni non più valide o stessa password) |
| `GET /api/v2/services` | `catalog.read` | page → active service catalog | Organization-scoped; stable order | 200 |
| `GET /api/v2/locations` | `catalog.read` | page → active locations | Organization/Location-scoped; stable order | 200 |
| `GET /api/v2/practitioners` | `catalog.read` | page → publishable practitioners | active Staff/Practitioner + current assignment + verified current credential | 200 |
| `POST /api/v2/admin/staff-accounts` | `staff.manage` oppure `identity.user.manage` | role/scope/email → invited User | User+UserRole+Invitation atomic; IdentityDelivery post-commit | 201; 403,404,409 |
| `POST /api/v2/admin/users/{id}/roles` | `identity.user_role.manage` | staff role, organization/location, reason, `If-Match` → nuova assignment | chiude current, crea UserRole, incrementa User version, revoca tutte Session e audita nella stessa transazione | 201; 403,404,409,412,428 |
| `POST /api/v2/admin/staff` | Health Manager `staff.manage` | master/link fields → StaffMember | scoped link + audit | 201; 403,404,409 |
| `POST /api/v2/admin/{organizations,locations,rooms}` | Health Manager `organization.manage` | master fields → row | single Organization bootstrap; scope + audit | 201; 403,404,409 |
| `POST /api/v2/admin/{specialties,services,clinical-codes}` | Health Manager `catalog.manage` | catalog fields → row | scope, constraints + audit | 201; 403,404,409,422 |
| `POST /api/v2/admin/{practitioners,practitioner-roles,credentials,practitioner-services}` | Health Manager `staff.manage` | qualification fields → row | scope/range + audit | 201; 403,404,409,422 |

## Availability e appointment

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit/idempotency | Status/errori |
|---|---|---|---|---|
| `GET /availability` | Patient/Reception `appointment.search` | service, location, range, practitioner? → computed slots | max horizon, current snapshot; no mutation | 200; 422 |
| `GET /availability/first` | idem | criteria → slot/null | algoritmo deterministico definito | 200 |
| `GET /governance/availability-rules` | Health Manager `organization.manage` | kind, sede, risorsa e intervallo civile opzionali, paginazione → regole persistite | Organizzazione e sede dalla sessione. Template, eccezioni, chiusure di sola sede e blocchi di sola stanza. Proiezione senza motivo libero. Ordinamento per creazione e chiave univoca. | 200 anche per filtri senza riscontro nel perimetro; 401,403,422 |
| `POST /appointments` | Patient own/Reception `appointment.create` | patient if Reception, slot instant/token, service/practitioner pref. → Appointment | dopo lock: authorization, horizon, service/assignment/credential, availability/exception/closure/block, room compatibility e overlap integralmente rivalidati; appointment/history/occupancy/audit/outbox; **Idempotency-Key required** | 201 replay 201; 403 FORBIDDEN; 409 SLOT_ALREADY_BOOKED/IDEMPOTENCY_CONFLICT/IDEMPOTENCY_REQUEST_IN_PROGRESS/QUALIFICATION_NOT_VALID/RESOURCE_ARCHIVED; 422 VALIDATION_ERROR |
| `GET /appointments` | Patient own/Reception; permission appointment.create o appointment.manage | filters/page → summaries (+ derived `clinical_access_invalidated`, ADR-037; + derived `administratively_closed_at`, ADR-043, staff roles only). | scoped prima di conteggio e paginazione, ordinamento cronologico stabile | 200; 422 |
| `GET /appointments/{id}` | Patient own/Reception; permission appointment.create o appointment.manage | — → role DTO + ETag (+ derived `clinical_access_invalidated`; `administratively_closed_at` staff roles only, ADR-043; C03.1 F15: `administrative_history` solo staff — sequenza, evento, istante, motivo, orario prima/dopo, `after_start`; nessun autore; motivo nascosto per l'annullamento da invalidazione clinica) | field policy | 200; 404 |
| `POST /appointments/{id}/reschedule` | Patient own ≥24h/Reception | new slot, reason if staff + If-Match → Appointment | BOOKED; atomic occupancy/history/relationship/audit/outbox. C03.1 F15: dopo l'orario di inizio solo con motivo dedicato `LATE_ARRIVAL`, `PATIENT_REQUEST_AFTER_START` o `ORGANIZATIONAL_DELAY`; mai un'assenza automatica | 200; 409; 412; 422 (`RESCHEDULE_REASON_REQUIRED`, `VALIDATION_ERROR`) |
| `POST /appointments/{id}/cancel` | Patient own ≥24h/Reception | reason + If-Match → Appointment | allowed state; release occupancy/relation; audit/outbox | 200; 409 INVALID_STATE_TRANSITION |
| `POST /appointments/{id}/check-in` | Reception | If-Match → Appointment+Encounter summary | BOOKED, giorno locale della visita, paziente ACTIVE (ADR-043 D1); create Encounter/ACTIVE_CARE/history/audit | 200; 409 |
| `POST /appointments/{id}/no-show` | Reception | reason + If-Match → Appointment | BOOKED and now≥start+15m; audit | 200; 409 |
| `POST /appointments/{id}/administrative-closure` | Reception `appointment.manage` | reason (1–64) + If-Match → Appointment | CHECKED_IN con Encounter ENTERED_IN_ERROR, non già chiuso; stato e occupazione invariati; history `ADMINISTRATIVELY_CLOSED`; audit `APPOINTMENT_ADMINISTRATIVELY_CLOSED`; nessun Outbox (ADR-043 D3) | 200; 403, 404, 409, 412, 422, 428 |
| `POST /appointments/{id}/check-in-rectification` | Reception `appointment.check_in` (ADR-044) | `reason_code` ∈ {`WRONG_APPOINTMENT_SELECTED`, `WRONG_PATIENT_IDENTIFIED`, `PATIENT_NOT_PRESENT`, `DUPLICATE_ARRIVAL_REGISTRATION`} + `patient_public_id` (vincolo di destinazione) + If-Match → dettaglio staff Appointment, ETag Appointment; nessun dato o ETag dell'Encounter | CHECKED_IN, stesso giorno locale, Encounter PLANNED mai avviato, nessun infermiere mai assegnato, nessuna riga clinica/referto/documento, nessun referto del paziente dal check-in, nessun documento collegato all'Encounter o a una versione di referto del paziente creato dal check-in (CS-F1, ADR-044 D2.6), solo relazioni del check-in attive; effetti: Encounter CANCELLED, ACTIVE_CARE revocata, PRE_VISIT solo prima di `starts_at+15m`, Appointment BOOKED con slot occupato, history `CHECK_IN_RECTIFIED`; audit `APPOINTMENT_CHECK_IN_RECTIFIED` + `ENCOUNTER_CANCELLED`; nessun Outbox. Organizzazione/sede verificate prima di ogni altro esito | 200; 403, 404, 409 (`INVALID_STATE_TRANSITION`, anche per paziente non coincidente), 412, 422, 428 |

Delivery note F5/F6: gli endpoint availability, create/list/detail,
reschedule/cancel/no-show sono implementati. L'accesso Patient-own resta
fail-closed fino al binding F8; check-in resta F9 perché crea Encounter e
ACTIVE_CARE. Le colonne/event intent Outbox indicati dal contratto sono
realizzati in F12; fino ad allora F6 committa sincronicamente soltanto
AppointmentHistory, ResourceOccupancy e AuditEvent e non dichiara consegna
asincrona.

## Encounter e dossier

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `POST /appointments/{id}/check-in` | Reception `appointment.check_in` | If-Match → Appointment+Encounter, con `late` derivato dall'ultimo evento `CHECKED_IN` della history (`checked_in_at > starts_at + 10m`; dopo una rettifica conta il nuovo check-in, ADR-044) | BOOKED; giorno locale della visita (Europe/Rome) e paziente ACTIVE, altrimenti 409 senza effetti (ADR-043 D1); PLANNED Encounter, ACTIVE_CARE, history and audit in one transaction | 200; 404,409,412,428 |
| `GET /encounters` | Doctor relationship/Nurse participant | page → assigned Encounter summaries | active role + permission + resource scope | 200; 403 |
| `GET /encounters/{id}` | Doctor relationship/Nurse participant | — → field-specific Encounter | relationship + field policy; sensitive read audit | 200; masked 404 |
| `GET /encounters/{id}/participant-options` | Responsible Doctor with `encounter.manage` | page → `staff_public_id`, `display_name` | visible PLANNED/IN_PROGRESS Encounter, active Nurse assignment to the encounter site or organization, already assigned staff excluded | 200; 403/404 |
| `GET /encounters/{id}/participants` | Responsible Doctor with `encounter.manage` | page → active Nurse `public_id`, `display_name`, `task_scope`, `version` | same encounter guard as options; use version for the existing participant `If-Match` | 200; 403/404 |
| `POST /encounters/{id}/start` | responsible Doctor; authorized participant | If-Match → Encounter | PLANNED; started/history/audit | 200; 409 |
| `POST /encounters/{id}/complete` | responsible Doctor | completion fields + If-Match → Encounter+Appointment | IN_PROGRESS; fulfill appointment, FOLLOW_UP, audit same tx | 200; 409/422 |
| `POST /encounters/{id}/entered-in-error` | responsible Doctor only (ADR-037; Nurse/Health Manager 403) | reason + If-Match → Encounter | state/report preconditions (FINAL/AMENDED → 409 `INVALID_STATE_TRANSITION`); participants ended; appointment cancelled only when the encounter never started (otherwise CHECKED_IN kept, `clinical_access_invalidated` derived); audit | 200; 403, 404, 409, 412, 428 |
| `POST /care-relationships/longitudinal` | Health Manager `care_relationship.manage` | Patient, Practitioner, bounded interval, reason → CareRelationship + ETag | manual LONGITUDINAL only; no clinical access for actor | 201; 403,404,422 |
| `POST /care-relationships/{id}/revoke` | Health Manager `care_relationship.manage` | reason + If-Match → CareRelationship + ETag | active manual LONGITUDINAL only; revoke/audit atomically | 200; 404,409,412,428 |
| `GET /patients/{id}/dossier` | Doctor relationship/Nurse active task | field-specific dossier; observations ordered effective_at/recorded_at/id desc and carry `replaces_public_id`, `superseded_by_public_id`, `correction_reason_code`, `is_current`, `encounter_invalidated`; assertions carry `source_encounter_invalidated`, allergies `verification_required` (ADR-037) | no relationship/assignment means masked 404; sensitive audit. Patient Portal read remains out of F10. | 200; 403/404 |
| `POST /encounters/{id}/observations` | Doctor/Nurse participant `observation.create` | code,value,effective_at → Observation | active encounter, allowed type; audit | 201; 403,409,422 |
| `PATCH /observations/{id}` | author/qualified Doctor | correction + If-Match → Observation | no overwrite final: corrected provenance | 200; 409 |
| `POST /observations/{id}/entered-in-error` | author/qualified Doctor | reason + If-Match → Observation | preserve typed value/provenance; audit | 200; 404,409,412 |
| `POST /encounters/{id}/allergies` | responsible Doctor/Nurse `CLINICAL_RECORD` task | structured allergy assertion → Allergy | IN_PROGRESS; tri-state/code constraints; audit without body | 201; 403,404,409,422 |
| `POST /encounters/{id}/medications` | responsible Doctor/Nurse `CLINICAL_RECORD` task | structured medication assertion → MedicationStatement | IN_PROGRESS; code/value constraints; audit without body | 201; 403,404,409,422 |
| `POST /encounters/{id}/problems` | responsible Doctor/Nurse `CLINICAL_RECORD` task | structured problem assertion → Problem | IN_PROGRESS; code/value constraints; audit without body | 201; 403,404,409,422 |

## Report e documenti

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /reports` | Patient own released/Doctor relationship | page, page_size, optional encounter_public_id and status → metadata page | encounter filter is applied to the already authorized query; no body | 200; 403. Lotto 2 (ADR-038): stesso predicato del dettaglio prima di conteggio/paginazione; NURSE solo con task `CLINICAL_RECORD`; bozze e referti mai rilasciati solo all'autore |
| `POST /encounters/{id}/reports` | Doctor relationship `report.manage` | type,body → DRAFT | active/completed encounter; audit | 201; 409 |
| `PATCH /reports/{id}/draft` | author/qualified Doctor | body + If-Match → DRAFT | current DRAFT only; version++/audit | 200; 409 REPORT_ALREADY_FINAL |
| `POST /reports/{id}/finalize` | author/qualified Doctor | If-Match → FINAL version | validation; immutable version/audit/outbox | 200; 409/422 |
| `POST /reports/{id}/amendments` | qualified Doctor | reason,body,base_version → AMENDED | base final; new version, audit/outbox | 201; 409 |
| `GET /reports/{id}` | Patient own released/Doctor relationship | version? → authorized body/metadata | sensitive read audit; ENTERED_IN_ERROR non è presentato al Patient come corrente né scaricabile come referto valido; staff historical access separato/auditato | 200; 404. Lotto 2 (ADR-038): bozza o referto mai rilasciato → 404 per chi non è autore (anche con relazione longitudinale); versioni DRAFT mai a non autori; capability del Doctor filtrate per sede della relazione; diniego auditato `ACCESS_DENIED` |
| `POST /reports/{id}/entered-in-error` | qualified Doctor/governance | reason + If-Match → invalidation summary | preserve versions/current_version for history; no synthetic body; audit | 200; 403,404 masked,409 |
| `POST /documents` | authorized uploader | multipart + target public ID + kind/category → Document | stato iniziale `PENDING_UPLOAD`, poi `AVAILABLE` solo dopo store/hash/finalizzazione metadata; kind CLINICAL/ADMINISTRATIVE validato; max10MiB/type/content/hash | 201; 413,415,422 |
| `GET /documents/{id}/content` | own/relationship/task | — → authenticated stream | current authorization, AVAILABLE, audit before stream | 200; 404,409. Lotto 2 (ADR-038): allegato di referto `ENTERED_IN_ERROR` → 409 `DOCUMENT_SOURCE_INVALIDATED` salvo `?acknowledge_invalidated=true` (consultazione storica, solo staff autorizzato, auditata); decisione sotto lock `FOR SHARE` del referto prima della visibilità; diniego auditato Lotto 4 (ADR-041): la stessa regola vale per gli allegati collegati direttamente a un Encounter `ENTERED_IN_ERROR`; un documento ha un solo collegamento attivo. |

## Proiezioni UI F32

| Method/path | Auth/role/permission | Output minimizzato | Confine |
|---|---|---|---|
| `GET /api/v2/governance/organization`, `/locations`, `/rooms`, `/services` | Health Manager, permission specifica | master data scoped e paginati | nessun dato clinico |
| `GET /api/v2/governance/practitioners` | Health Manager `staff.read` | staff, credenziali, ruoli e servizi | organization scoped |
| `GET /api/v2/governance/privacy-notices` | Health Manager `privacy.notice.manage` | storico versioni e stato | body della sola informativa |
| `GET /api/v2/governance/care-relationships` | Health Manager `care_relationship.manage` | metadati di relazione | nessun dossier/referto/osservazione |
| `GET /api/v2/admin/provisioning-options` | identity manager | organizzazioni/sedi consentite con nome e codice amministrativo, ruoli staff | esclude PATIENT e SYSADMIN; nessun grant implicito |
| `GET /api/v2/admin/users/{id}/sessions` | SYSADMIN `identity.session.manage` | pagina di session metadata minimizzati | target scope; nessun token/hash/CSRF/IP |

Le proiezioni sono read-only e non sostituiscono i command lifecycle canonici.
Il loro scopo è evitare join browser tra risorse sensibili e impedire che le UI
F32 ricostruiscano scope o patient context da identificativi indipendenti.

## Privacy Core

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `POST /api/v2/privacy/notices` | Health Manager `privacy.notice.manage` | version code, title, body → DRAFT notice + ETag | organization ACTIVE; `PRIVACY_NOTICE_CREATED` | 201; 403,404,409,422 |
| `POST /api/v2/privacy/notices/{id}/publish` | Health Manager `privacy.notice.manage` | If-Match → PUBLISHED notice + ETag | retires the prior published version in the same transaction; published content remains immutable; `PRIVACY_NOTICE_PUBLISHED` | 200; 404,409,412,428 |
| `GET /api/v2/privacy/notices/current` | authenticated, organization scoped | — → current published notice or null | deterministic newest publication; no secret/clinical data | 200; 403 |
| `POST /api/v2/patients/{id}/consents` | Reception `privacy.consent.collect` | notice, purpose, decision, channel, correction reference/reason → consent event | active Patient in organization and published notice; append-only; `CONSENT_RECORDED`. C03.1 F34: canale solo `IN_PERSON` o `PHONE` (`PORTAL` → 422); contratto di correzione invariato: ogni record si corregge una volta (seconda correzione → 409 `RESOURCE_CONFLICT` da `uq_consent_single_correction`); lo stato corrente mette la correzione al posto del record corretto | 201; masked 404,409,422 |
| `GET /api/v2/patients/{id}/consents` | Reception `privacy.consent.collect` (C03.1 F34) | — → `current` (ultimo record per finalità registrata), `history` (paginata lato server con `history_page` 1–100000 e `history_page_size` 1–100, default 25; più recenti prima, con `superseded`), `history_total`, `history_page`, `history_page_size` (C04 PD-11; lo stato `current` è calcolato su tutti i record, non sulla pagina) | Patient dell'organizzazione; nessun operatore; finalità senza record non elencate (nessun catalogo); un `CONSENT_HISTORY_READ` per lettura | 200; 403, 404, 422 |
| `GET /api/v2/patients/me/consents` | Patient `privacy.read.own` | page → own consent history; each row carries `current` and `superseded` (C04 D9), computed over the whole history, never over one page | Patient derived server-side from ACTIVE account link; `CONSENT_HISTORY_READ` | 200; 404,422 |
| `GET /api/v2/patients/me/access-log` | Patient `privacy.read.own` | page → occurred_at, event_code, actor_role, own (bool, C04.2) only | own Patient/Encounter/Report/Document access events; no actor identity, request ID, IP hash or metadata; `PRIVACY_ACCESS_LOG_READ` | 200; 404,422 |

Consent correction creates a new `CORRECTED` event with `supersedes_id`; grant and
withdrawal are independent evidence events. There is no universal mutable consent
flag and no clinical export in Core.

## Audit e notification

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /api/v2/audit-events` | Auditor `audit.read` / SysAdmin `audit.read.security` | actor/event/resource/time/outcome/request/page → metadata | no clinical body; exactly one `AUDIT_QUERY` | 200; 403,422 |
| `POST /api/v2/audit-exports` | Auditor `audit.export` | bounded filters, reason → JSON result/manifest | max 1000; one `AUDIT_EXPORT_CREATED`; no Outbox/Document | 200; 403,422 |
| `GET /api/v2/notifications` | own session + `notification.read` | state/q/sort/page → own inbox | recipient scope, max page 100; filter and order precede pagination | 200; 403,422 |
| `POST /api/v2/notifications/read-all` | own session + CSRF + notification.read | updated count | atomic unread-to-read per recipient; leaves archived/read rows unchanged | 200; 401,403 |
| `POST /api/v2/notifications/{id}/read` | own session + `notification.read` | If-Match → Notification | own-only unread/read optimistic transition | 200; 404,412,428 |

## Contract testing

OpenAPI è generato e versionato come artifact CI. Test verificano schema request/response/error, security requirements, public ID, pagination/ordering, ETag, status code e assenza di campi vietati per ruolo. Cambi incompatibili richiedono nuovo version path o piano di compatibilità; aggiungere un campo sensibile non è considerato backward-compatible senza policy review.

L'artifact canonico è `docs/v2/openapi-v2.json`; si rigenera con
`.venv-v2\Scripts\python.exe scripts\export_v2_openapi.py` dopo aver fornito una
configurazione V2 valida. Il test contract confronta semanticamente lo schema
generato con l'artifact e fallisce sul drift.

Per direct-object sensibili (`Patient`, `Encounter`, `Report`, `Document`), assenza e invisibilità producono entrambe `404 RESOURCE_NOT_FOUND`. `403 FORBIDDEN` è riservato a capability nota negata o azione vietata su una risorsa già legittimamente visibile. I contract test verificano la matrice di [permission-matrix.md](permission-matrix.md), inclusi tempi/body indistinguibili nei limiti misurabili.

## SALUS-V5 — Candidate change in isolated QA ZIP (not deployed)

- `GET /api/v2/appointments/agenda?local_date=YYYY-MM-DD&page=1&page_size=100`: read-only Reception-only projection; requires authenticated `appointment.manage` and active role `RECEPTION`. Paged stable appointment order. Organization and assigned location are enforced by the established `AppointmentService.list` scope before additional joins. The response uses canonical `items`, `total`, `page`, `page_size`, `links` and returns appointment summary fields (including the derived `clinical_access_invalidated` and, from C03 / ADR-043 D3, `administratively_closed_at`) plus `service_public_id`, `practitioner_public_id`, `location_public_id`, `room_name`, `late` and `patient` limited to `first_name`, `last_name`, `date_of_birth`. No email, telephone, address, fiscal code, or clinical record. Return errors through the V2 envelope. Empty page returns `items: []`. Includes cancelled appointments as the existing list does; role scope governs visibility. C03.1 S6: instead of `local_date`, an inclusive Europe/Rome range `date_from`+`date_to` (both required, `date_to >= date_from`, `date_to - date_from` at most 366 days, i.e. up to 367 calendar days inclusive (the dashboard counter asks today-366 … today); never together with `local_date`; neither → 422); `closure_state=TO_CLOSE` returns only `CHECKED_IN` visits with an `ENTERED_IN_ERROR` Encounter and no `ADMINISTRATIVELY_CLOSED` event (queue of administrative closures, today and backlog); `location_public_id` narrows the authorized scope, never widens it (404 for a site unknown in the organization). All predicates apply before count and pagination; order is chronological and stable.
- `GET /api/v2/governance/services`: adds optional `q` (case-insensitive service name substring), `specialty` (exact displayed specialty name) and `status` (`ACTIVE` or `INACTIVE`). Filters run before pagination/count and retain the `catalog.manage` permission + organization constraint.

**Release gate:** The static OpenAPI snapshot is updated for review; it must be regenerated and compared with the actual FastAPI OpenAPI document in a configured environment before release. The isolated tests use fake SQL sessions and do not confirm live DB migrations, security headers, timing or transport.

## C02 — secondo fattore e accesso verificato (ADR-042)

Tutti i POST richiedono JSON, Origin fidato e CSRF di sessione. Fanno eccezione i due endpoint anonimi `login/verified*`, che usano Origin e JSON come il login. I corpi usano `extra="forbid"`.

| Metodo e percorso | Sessione | Corpo | Risposta |
|---|---|---|---|
| `POST /api/v2/auth/login` | — | invariato | `data` di sessione con `mfa_state` (`SATISFIED`/`CHALLENGE`/`ENROLLMENT`) e `mfa_methods`; `capabilities` vuoto finché non è SATISFIED |
| `POST /api/v2/auth/mfa/totp/enroll` | ENROLLMENT o SATISFIED (step-up) | `{label?}` | 201 `{factor_public_id, secret, otpauth_uri, qr_svg_data_uri}` |
| `POST /api/v2/auth/mfa/totp/confirm` | ENROLLMENT o SATISFIED (step-up) | `{factor_public_id, code}` | `{session, recovery_codes[]}`; i codici solo alla prima attivazione; da ENROLLMENT: nuovo cookie e nuovo `session.csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/webauthn/registration/options` | ENROLLMENT o SATISFIED (step-up) | `{}` | `{public_key}` (PublicKeyCredentialCreationOptions JSON) |
| `POST /api/v2/auth/mfa/webauthn/registration/verify` | ENROLLMENT o SATISFIED (step-up) | `{credential, label?}` | `{session, recovery_codes[]}`; da ENROLLMENT: nuovo cookie e nuovo `session.csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/webauthn/authentication/options` | CHALLENGE | `{}` | `{public_key}` (PublicKeyCredentialRequestOptions JSON) |
| `POST /api/v2/auth/mfa/webauthn/authentication/verify` | CHALLENGE | `{credential}` | sessione SATISFIED con nuovo cookie e nuovo `csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/verify` | CHALLENGE | `{method: TOTP\|RECOVERY_CODE, code}` | sessione SATISFIED con nuovo cookie e nuovo `csrf_token` (C02.1) |
| `GET /api/v2/auth/mfa/factors` | SATISFIED | — | `{factors[], recovery_codes_remaining, required, webauthn_available}`; nessun segreto o chiave |
| `DELETE /api/v2/auth/mfa/factors/{id}` | SATISFIED (step-up) | — | elenco aggiornato; 409 `MFA_LAST_FACTOR` per l'ultimo fattore dello staff |
| `POST /api/v2/auth/mfa/recovery-codes` | SATISFIED (step-up) | `{}` | 201 `{recovery_codes[]}` |
| `POST /api/v2/auth/login/verified/options` | anonimo | `{}` | `{challenge_id, public_key}` (challenge individuabile) |
| `POST /api/v2/auth/login/verified` | anonimo | `{email, password, account_context, method, challenge_id+credential \| code}` | sessione SATISFIED; 422 se manca il fattore; un codice di recupero si consuma solo ad accesso riuscito (C02.1) |
| `POST /api/v2/admin/users/{id}/mfa/reset` | SATISFIED, `identity.user.manage`, autenticazione forte negli ultimi 10 minuti (C02.1) | `{reason_code: DEVICE_LOST\|FACTOR_COMPROMISED, identity_verified: true}` | 204; 403 `REAUTHENTICATION_REQUIRED` se l'autenticazione forte è più vecchia di 10 minuti (prima di cercare l'account); 403 sul proprio account; 404 se l'account non esiste o è fuori perimetro; 422 se manca il motivo o l'attestazione non è `true`. I rifiuti per sessione non recente, proprio account e account inesistente o fuori perimetro sono auditati come `ACCESS_DENIED` con `reason_code` (C02.1); il 403 per permesso mancante è auditato dal controllo di autorizzazione; i rifiuti CSRF e di origine seguono la regola comune degli altri endpoint |

## C04.1 — Sicurezza account: password e sessioni proprie (F09, tutti i 7 ruoli)

Endpoint del proprio account: l'account è quello autenticato, nessun identificativo di account nel corpo o nel percorso, quindi nessuna capability (come i fattori MFA). Solo sessioni applicative (SATISFIED); le sessioni pendenti ricevono `401 MFA_REQUIRED`. I POST e il DELETE richiedono Origin fidato e CSRF; i corpi usano `extra="forbid"`.

| Metodo e percorso | Corpo | Risposta |
|---|---|---|
| `POST /api/v2/auth/password/change` | `{current_password, new_password}` | 200 `data` di sessione con un nuovo `csrf_token` e un nuovo cookie (rotazione della sessione corrente; il vecchio cookie e il vecchio CSRF sono rifiutati). Tutte le altre sessioni dell'account terminano; i token di reimpostazione ISSUED vengono revocati; `credential_version` +1. Errori: 422 `VALIDATION_ERROR` (policy della password), 422 `CURRENT_PASSWORD_INVALID` (password attuale errata, contata in un budget per account di 5 tentativi in 15 minuti), 429 `RATE_LIMITED` al quinto errore (la sessione che ha tentato termina), 409 `INVALID_STATE_TRANSITION` (nuova password uguale all'attuale), 403 `REAUTHENTICATION_REQUIRED` (autenticazione forte più vecchia di 10 minuti), 403 `INVALID_CSRF`/`INVALID_ORIGIN`. Audit `PASSWORD_CHANGED`, `PASSWORD_CHANGE_FAILED`, `SESSION_REVOKED` (`reason_code` `PASSWORD_CHANGED`, `session_count`), mai la password |
| `GET /api/v2/auth/sessions` | — | `{items[{public_id, created_at, last_seen_at, idle_expires_at, absolute_expires_at, current, mfa_pending}]}`: solo le sessioni vive dell'account. Nessun token, CSRF, indirizzo IP o dispositivo (Salus non li conserva) |
| `DELETE /api/v2/auth/sessions/{public_id}` | — | 204; 404 se la sessione non esiste, è già terminata o appartiene a un altro account (indistinguibili); 409 `INVALID_STATE_TRANSITION` per la sessione corrente (si chiude con il logout). Audit `SESSION_REVOKED` `OWNER_REVOKED` |
| `POST /api/v2/auth/sessions/revoke-others` | — | 200 `{revoked_count}`; la sessione corrente resta. Audit `SESSION_REVOKED` `OWNER_REVOKED_OTHERS` con `session_count` |

**Sessione revocata durante la richiesta (C04.1, review C041-S3/S4).** Se la sessione corrente viene revocata dopo l'autenticazione della richiesta e prima che l'operazione la blocchi (per esempio dalla Reception che revoca il collegamento al portale), `POST /auth/password/change`, `DELETE /auth/sessions/{public_id}` e `POST /auth/sessions/revoke-others` rispondono 401 `SESSION_REVOKED` senza modifiche, non 409. Ordine dei lock: utente → sessione corrente → altre sessioni in ordine di id; la revoca del collegamento al portale blocca prima l'account (utente → inviti → collegamento → sessioni in ordine di id). Se dopo il cambio della password (già confermato) la sessione ruotata non è più utilizzabile perché nel frattempo il collegamento al portale è stato revocato, la risposta è 401: la nuova password resta valida, ma l'accesso del Paziente segue la regola F34 (review C041-F2-6).

**Rotazione (C02.1, ADR-042 «C02.1 — E2»).** La risposta che completa una sessione pendente imposta il nuovo cookie di sessione e restituisce il nuovo `csrf_token`; il cookie e il CSRF pendenti sono rifiutati da quel momento (401 con il vecchio cookie, 403 `INVALID_CSRF` con il vecchio CSRF). Il rifiuto vale anche per una richiesta, logout compreso, autenticata con il cookie pendente prima del completamento e servita dopo: 401. Il client deve adottare la sessione restituita.

**Errori** (`error-catalog.md`):
- 401 `MFA_REQUIRED`, `MFA_CODE_INVALID`;
- 403 `REAUTHENTICATION_REQUIRED`;
- 409 `MFA_LAST_FACTOR`, `INVALID_STATE_TRANSITION` (metodo non disponibile o stato errato);
- 400 `INVALID_OR_EXPIRED_TOKEN` (challenge scaduta o consumata);
- 429 `RATE_LIMITED`.

## C04.1 — Portale Paziente: completezza (F49, F60, F32, F61, F28, F07, F08, F70)

| Metodo e percorso | Modifica | Contratto |
|---|---|---|
| `GET /api/v2/patients/me/access-log` | F49: parametro `actor` = `staff` (predefinito), `own`, `all`; valore diverso → 422 | Il filtro si applica prima di conteggio e paginazione: `staff` gli accessi degli operatori, `own` le consultazioni del paziente («Tu»), `all` entrambi. Nulla viene rimosso dall'audit interno. F37: un accesso a un documento resta elencato dopo la revoca del collegamento al paziente, salvo che il documento sia ora collegato in modo ACTIVE a un'altra destinazione. C04.2 (C041-F2-2): «Tu» (`own: true`) è deciso dal server per identità: attore = l'account autenticato, ruolo PATIENT, evento dentro una finestra di collegamento di quell'account a QUESTO paziente (`activated_at` ≤ istante < `revoked_at`); mai dal solo ruolo, dall'e-mail, dal nome o dal link attuale. Un evento PATIENT non proprio (altro account, account precedente, fuori finestra, attore assente) e un evento senza ruolo non sono mai elencati né contati. Gli accessi degli operatori a un documento che ha avuto un collegamento fuori da questo paziente non sono elencati (i collegamenti dei documenti non hanno storico: scelta prudente) |
| `GET /api/v2/reports/{id}` (PATIENT) | F60 + F49: campi aggiuntivi `service_name` (prestazione prenotata: encounter → appointment → service; omesso se non risolvibile) e `patient{first_name, last_name, date_of_birth}` | Letti nella stessa transazione e coperti dal suo `REPORT_READ`: la pagina del referto non chiama più `GET /patients/me` (che scriveva un `PATIENT_RECORD_READ` «Tu» a ogni apertura). Le letture del personale sono invariate |
| `GET /api/v2/reports` (PATIENT) | F60: `service_name` per riga, con una sola query per pagina | Nessuna identità nella lista |
| `GET /api/v2/appointments` | F32: campi aggiuntivi `service_public_id`, `practitioner_public_id`, `location_public_id` (gli stessi del dettaglio), una sola query per pagina | Il Portale risolve i nomi dal catalogo già caricato: nessun `GET /appointments/{id}` per riga. Nessun `room_public_id` per il paziente |
| `GET /api/v2/availability/locations?service_public_id=` | F61, nuovo; capability `appointment.search` | `{items[{public_id, name}]}`: le sedi ACTIVE (nel perimetro del chiamante) che offrono un servizio ACTIVE: assegnazione attiva del professionista valida in sede, modello di disponibilità attivo, stanza compatibile attiva. 404 per servizio sconosciuto o non ACTIVE |
| `GET /api/v2/availability/first` | F61: `location_public_id` ora facoltativo | Con la sede: invariato. Senza sede: ricerca sulle sedi che offrono il servizio, a finestre di `FIRST_SEARCH_WINDOW_DAYS` = 14 giorni in ordine di data, entro `FIRST_SEARCH_HORIZON_DAYS` = 60 (`date_to - date_from` < 60, altrimenti 409 `INVALID_STATE_TRANSITION`); costo massimo 5 finestre × sedi chiamate a `compute_slots(limit=1)`. Risposta `{data: slot|null, search{date_from, date_to, horizon_days}}`. Lo slot è una proposta: la prenotazione ricontrolla tutto (atomicità, idempotenza, stanza assegnata dal server) |
| `GET /api/v2/services/{id}` | F28 | Per il PATIENT un servizio non ACTIVE è 404 (il catalogo prenotabile contiene solo servizi ACTIVE); il personale è invariato |
| `GET /api/v2/rooms`, `GET /api/v2/clinical-codes` | F07 | 403 `FORBIDDEN` per il PATIENT (cataloghi del personale; la stanza è assegnata dal server). `GET /availability` e `/availability/first` non restituiscono `room_public_id` al PATIENT |
| `POST /api/v2/appointments/{id}/cancel`, `/reschedule` (PATIENT) | F08 | `reason_code` controllato: solo `PATIENT_REQUEST`; altrimenti 422 `REASON_NOT_ALLOWED`. I motivi del personale seguono le proprie regole (C03.1 F15) |
| Tutte (PATIENT) | F70 | Un ruolo PATIENT con sede memorizzata (riga legacy) resta invariato nei dati, ma il `Principal` di runtime non porta la sede: nessun percorso filtrato per sede si applica al paziente (ADR-021, C04 D3) |
