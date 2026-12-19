# Permission matrix e field visibility

**CURRENT POST-RC1 DESIGN CONTRACT:** [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Active role nei predicate legacy significa il solo ruolo corrente verificato,
non una scelta utente. Reassignment solo amministrativo entro capability/target
scope corrente, no self-escalation, revoca tutte Session. La matrice di alto
livello non concede permission mancanti al runtime: F30 riallinea le superfici
alla matrice implementata senza nuovi grant clinici. SYSADMIN dedicato conserva
Identity/security; Staff è RECEPTION/DOCTOR/NURSE/HEALTH_MANAGER/AUDITOR.
PatientAccountLink separato da Staff, niente auto-link o accesso da scope storico.

## Motore di autorizzazione

Ogni decisione usa congiuntamente:

```text
authenticated user
+ active role
+ permission esplicito
+ organization/location/resource scope
+ relationship o ownership
+ field visibility policy
= ALLOW; altrimenti DENY
```

Il controllo avviene nel backend prima della query o mediante filtro strutturale non aggirabile; la UI usa capability solo per chiarezza. Endpoint non elencati, campi nuovi e relazioni mancanti sono negati per default. Accessi negati a risorse sensibili producono audit minimizzato.

## Matrice Core

Le righe di dominio sono una sintesi high-level storica; non ampliano capability
o field projection RC1. Per i gap UI prevalgono i predicate runtime inventariati
nell'[impact plan](ui-redesign-impact-plan.md). Le due righe Identity aggiornate
qui esplicitano il target F30: Health Manager non acquisisce gestione generale
di UserRole/sessioni tramite staff.manage. Auditor conserva le capability RC1
`identity.user.read` e `identity.role.read`, limitate a metadata, target scope e
field policy; non acquisisce gestione di account, assegnazioni o sessioni.
Questo non lo rende un account Administration e non introduce nuove pagine o grant.
SYSADMIN non acquisisce catalog.read/organization.read o accesso clinico per
alimentare un form: servono opzioni di provisioning minimali autorizzate.


Legenda: `O` proprio, `R` Reception scope, `C` CareRelationship/worklist, `M` gestione, `A` audit metadata, `—` deny.

| Capacità | PATIENT | RECEPTION | DOCTOR | NURSE | HEALTH_MANAGER | AUDITOR | SYSADMIN |
|---|---:|---:|---:|---:|---:|---:|---:|
| propria sessione/logout, nessun cambio ruolo utente | O | O | O | O | O | O | O |
| leggere/modificare profilo Patient | O limitato | R demografico | C demografico | C minimo | M metadata | — | — |
| creare/archiviare Patient | — | R | — | — | — | — | — |
| invitare portale Patient; ricollegare l'account precedente dello stesso paziente (ADR-046) | — | R | — | — | — | — | — |
| invitare account staff | — | — | — | — | M staff.manage | — | M identity.user.manage |
| gestire assegnazione corrente / revocare sessioni | — | — | — | — | — | — | M identity.user_role.manage / identity.session.manage |
| gestire master StaffMember/Practitioner | — | — | — | — | M | A read | — |
| gestire sedi/stanze/servizi | — | — | — | — | M | A read | — |
| gestire disponibilità/block | — | R limitato | O propria se concesso | — | M | A read | — |
| consultare slot pubblicabili | O | R | O | O worklist | — (DEC-C07-11: nessun `appointment.search`) | — | — |
| creare Appointment | O proprio | R | — | — | — | — | — |
| cancel/reschedule Appointment | O con policy | R con reason | — | — | — (DEC-C07-11: restano a Reception; il servizio rifiuta l'HM) | A read | — |
| check-in/no-show | — | R | C check-in read | C read | — | A read | — |
| leggere dossier clinico | O proprio | — | C | C assegnato | — | — | — |
| inserire Observation | — | — | C | C assegnato | — | A metadata | — |
| gestire Encounter | — | — | C responsabile | C start se assegnato, non complete salvo policy | — | A metadata | — |
| draft/final/amend Report | — | — | C autore/qualificato | — | — | A metadata | — |
| leggere Report/documento clinico | O proprio | metadata stato | C | C se necessario al task | metadata | A metadata | — |
| CareRelationship manuale | — | — | — | — | M con reason | A read | — |
| audit query/export | — | — | proprio accesso limitato | — | — | A | sicurezza/config, non corpo clinico |
| notifiche in-app | O | O | O | O | O | O | O |

FASE 2 crea soltanto gli schemi Permission/RolePermission. FASE 3 crea deterministicamente il catalogo Permission e i mapping RolePermission tramite migration/configuration data versionata, senza usare `seed.py`, e ne implementa l'enforcement. Il nome ruolo non viene codificato nei router.

FASE 12 aggiunge il solo codice `audit.read.security` al SysAdmin per un
catalogo chiuso identity/security; non è equivalente a `audit.read` e non
concede eventi clinici né export. Auditor conserva `audit.read` e `audit.export`.

La revision FASE 3 `20260830_0003` materializza i codici atomici necessari alla
matrice Core e mapping versionati. L'evaluator risolve Permission soltanto dalla
singola assegnazione `Session.active_user_role_id`; le superfici non dichiarate
restano negate. I codici relativi a risorse future sono reference data e non
abilitano endpoint o accesso prima della fase proprietaria.

FASE 13 aggiunge tre capability atomiche: `privacy.notice.manage` soltanto a
Health Manager, `privacy.consent.collect` soltanto a Reception e
`privacy.read.own` soltanto a Patient. L'ultima deriva il Patient dal binding
ACTIVE server-side; non accetta un Patient UUID arbitrario. Auditor continua a
vedere soltanto gli AuditEvent consentiti dalla policy F12 e non ottiene il
corpo dell'informativa, il dettaglio del consenso o identità aggiuntive tramite
una capability implicita.

## Field visibility

| Campo/categoria | Patient | Reception | Doctor | Nurse | Health Manager | Auditor | SysAdmin |
|---|---|---|---|---|---|---|---|
| Patient identifiers/contact | proprio; alcuni non editabili | read/write necessari | read nello scope C | minimo nello scope C | aggregato/metadata | public ID in audit | solo il tipo di risorsa; public ID di utenti, sessioni e assegnazioni di ruolo (C09) |
| codice fiscale completo | proprio | necessario | solo se giustificato dal workflow | masked | masked | masked | masked |
| privacy/consent | proprio storico | raccolta e stato | stato minimo se richiesto | stato minimo | governance | audit metadata | metadata tecnico |
| appuntamento: orario/servizio/stato | proprio | completo amministrativo | C | worklist | aggregato/completo gestione | metadata | metadata tecnico |
| motivo libero appuntamento | proprio | amministrativo se necessario | C | worklist minimo | non predefinito | no body | no body |
| Observation/problem/allergy/medication | proprio secondo release | nessuno | C | C assegnato e task | nessuno | metadata evento | nessuno |
| Report body/version | proprio final/amended | nessuno | C/author | solo se task esplicito, read | nessuno | nessuno | nessuno |
| Document content | proprio autorizzato | solo documenti amministrativi | C | task assegnato | nessuno | nessuno | nessuno |
| storage key/hash interno | nessuno | nessuno | nessuno | nessuno | nessuno | audit metadata controllato | operazioni tecniche senza contenuto |
| Audit metadata | propri eventi limitati | nessuno | propri eventi limitati | nessuno | eventi governance | completo consentito | eventi sicurezza/config |

Le response model sono specifiche per capability; non si serializza un ORM completo per poi nascondere campi nel browser. Export, ricerca e log rispettano la stessa policy.

## Resource scope e relazioni

- Patient (da FASE 8): esiste un `PatientAccountLink.status == ACTIVE` con `user_id == principal.user_id`; `PENDING` e `REVOKED` non concedono accesso.
- Reception/Health Manager (da FASE 4): scope organization/location aggiunto al modello di assegnazione appropriato; FASE 2 UserRole è soltanto User↔Role.
- Doctor: CareRelationship efficace con il Patient e, per write, partecipazione/ownership dell'Encounter.
- Nurse: assegnazione attiva a Encounter/worklist e campi necessari al task. Dal C06 (C06-AUTH-01, decisione PD-02) le letture e le scritture derivate dall'assegnazione richiedono anche una CareRelationship valida del Doctor responsabile dell'Encounter (vedi `care-relationship-policy.md`, «Nurse e partecipanti»); altrimenti 404 mascherato. Nessun nuovo permesso. Dal C06.1 (decisione PD-10) la creazione di allergie, problemi e terapie è riservata al DOCTOR: un NURSE riceve 403, anche con un compito `CLINICAL_RECORD`, con `ACCESS_DENIED` in audit; il permesso `observation.create` resta al Nurse per i parametri (restrizione nel servizio, nessuna modifica della matrice RBAC).
- Auditor/SysAdmin: soltanto superfici esplicite, mai bypass globale.

CareRelationship può concedere capability cliniche soltanto a un Practitioner che opera con active role clinico e permission corrispondente. Reception, Health Manager e SysAdmin non ottengono corpo clinico tramite una CareRelationship, neppure se la creano o amministrano.

## Matrice 403/404

| Condizione | Esito |
|---|---|
| Direct-object con public UUID di Patient, Encounter, Report o Document inesistente | `404 RESOURCE_NOT_FOUND` |
| Stesso direct-object esistente ma non visibile a principal/active role | `404 RESOURCE_NOT_FOUND` masked |
| Capability nota ma non concessa, senza identificare una risorsa sensibile arbitraria | `403 FORBIDDEN` |
| Record già legittimamente visibile nel contesto autorizzato, azione vietata | `403 FORBIDDEN` |
| List/search | soltanto righe visibili; nessun conteggio o marker delle righe escluse |

Questa policy impedisce enumeration. Un Doctor che prova un Patient/Report/Document UUID arbitrario senza relazione riceve 404; un Doctor che vede legittimamente un Report ma non può emendarlo riceve 403. `ACCESS_DENIED` viene auditato in modo minimizzato senza confermare l'esistenza della risorsa.

## Token di operazione (C05.2-final, ADR-049)

| Endpoint | Chi | Condizione |
|---|---|---|
| `POST /api/v2/operations` | ruolo attivo DOCTOR con il permesso già esistente dell'operazione (`observation.create`, `encounter.manage`, `report.manage`, `document.upload`); dal C06 (ADR-049 Rev2) anche NURSE, solo per `clinical.observation.create` con `observation.create` | altrimenti 403 (NURSE per ogni altra operazione, compresa `clinical.allergy.create`); un token non chiuso dello stesso account su stessa operazione e bersaglio: 409 `OPERATION_PENDING`; il bersaglio non è verificato all'emissione (nessun oracolo di esistenza): il vincolo bersaglio/relazione è verificato alla scrittura dalla normale autorizzazione |
| `GET /api/v2/operations`, `GET /api/v2/operations/{id}` | lo stesso account che ha emesso il token, ruolo attivo con uno dei permessi sopra | token di altri account: 404; sola lettura, nessun audit |
| `POST /api/v2/operations/{id}/cancel`, `POST /api/v2/operations/{id}/acknowledge` | lo stesso account che ha emesso il token | token di altri account: 404 |

Nessun nuovo permesso né modifica RBAC: il token non conferisce accesso a dati clinici; la scrittura richiede sempre sessione, ruolo, permesso e relazione di cura validi.

## Classificazione documenti

`Document.kind` è `CLINICAL` o `ADMINISTRATIVE`; `category` può dettagliare la classe. La sensibilità non è mai dedotta dal filename. Reception accede ai documenti `ADMINISTRATIVE` secondo permission. Per `CLINICAL` riceve soltanto metadata minima quando amministrativamente necessaria e non può leggere/scaricare il body salvo una futura policy clinica esplicita. Doctor e Patient seguono ownership, CareRelationship e field policy cliniche.

## Lifecycle governance FASE 15

Le transizioni riusano esclusivamente capability già congelate:
`organization.manage` per Organization/Location/Room, `catalog.manage` per
Specialty/HealthcareService, `staff.manage` per StaffMember/Practitioner e
`patient.update` per il lifecycle amministrativo Patient e
`document.lifecycle.manage` (Health Manager) per archive/restore Document. La capability è
sempre combinata con active role, scope Organization/Location, `If-Match` e
motivo. Nessuna concede accesso al corpo clinico o hard delete/purge.

## C07 — Perimetro del Health Manager (DEC-C07-01, 02, 12; nessun nuovo grant)

Nessuna capability è stata aggiunta né tolta alla matrice. Le restrizioni seguenti sono applicate nel servizio, in base allo scope dell'assegnazione attiva (`location_id`).

| Operazione | Health Manager di sede | Health Manager di organizzazione | Ruolo autorizzato per l'effetto globale |
|---|---|---|---|
| Creare sedi; disattivare o archiviare l'organizzazione | 403 `FORBIDDEN` | consentito (`organization.manage`) | — |
| Stato di una sede, anche la propria: disattivare, archiviare, riattivare, ripristinare (C08.1, C08-Q10) | 403 `FORBIDDEN` | consentito (`organization.manage`) | — |
| Prestazioni condivise (creazione, stato, lifecycle) | 403 | consentito (`catalog.manage`) | — |
| Professionisti e credenziali (creazione); stato globale di StaffMember e Practitioner (lifecycle) | 403 | consentito (`staff.manage`) | — |
| Codici clinici dell'organizzazione | 403 | consentito (`catalog.manage`) | — |
| Specialità (catalogo globale): creazione e lifecycle | 403 | 403 | nessun contratto: indisponibile, backlog C08 |
| Pubblicazione dell'informativa privacy dell'organizzazione | 403 | consentito (`privacy.notice.manage`) | — |
| Archiviazione/ripristino documenti | 403 | consentito (`document.lifecycle.manage`) solo per documenti amministrativi non collegati a dati clinici | governance documentale di sede: C08 |
| Staff, account staff, stanze, ruoli e prestazioni del professionista, blocchi e chiusure | solo nella propria sede | intera organizzazione | — |
| Elenchi `GET /staff` e `GET /practitioners` (C08, Q04) | solo le persone pertinenti alla sede, con totale e pagine coerenti | intera organizzazione | — |
| Primo legame tra un professionista e una sede: ruolo, prestazione, template, eccezione (C08, Q03) | 404, come un identificativo inesistente; registrato `OUT_OF_SCOPE` | consentito | — |
| Inviti `POST /admin/staff-accounts` | solo RECEPTION, DOCTOR, NURSE | solo RECEPTION, DOCTOR, NURSE | HEALTH_MANAGER e AUDITOR: SysAdmin (`identity.user.manage`) |
| Anteprima e disattivazione delle regole di disponibilità (DEC-C07-05) | solo regole della propria sede; regole di organizzazione 403 | intera organizzazione (`organization.manage`) | — |
| Anteprima d'impatto della disattivazione di professionisti e staff (DEC-C07-06) | 403 `FORBIDDEN` | consentita (`staff.manage`), soli conteggi | — |
| Elenco dei professionisti `GET /governance/practitioners` (`staff.read`, R01 F24) | soli professionisti con un legame vivo con la propria sede, proiezione minima senza numeri di iscrizione o credenziale | intera organizzazione, proiezione completa | C09.1 (C09-Q02): l'Auditor di sede ha le letture dell'Health Manager di sede (personale, professionisti, sedi e stanze della propria sede; prestazioni e specialità comuni); l'Auditor di organizzazione quelle di organizzazione. Nessun grant cambiato |
| Filtro di sede degli aggregati (DEC-C07-10) | solo la propria sede (altre 404) | qualsiasi sede della propria organizzazione | sottoinsiemi arbitrari: C08 |
| Aggregati della Panoramica: credenziali (`staff.read`) e struttura (`organization.read`) (C07 chiusura definitiva, EXT-C07-05) | struttura limitata alla propria sede per sedi, stanze e professionisti; credenziali sui soli professionisti pertinenti alla sede (R01, F24); prestazioni dell'organizzazione | intera organizzazione | — (soli conteggi, nessun nuovo grant) |

Nell'interfaccia il comando «Pubblica questa bozza» è offerto solo a chi ha `privacy.notice.manage` e nessuna sede di lavoro (C07-F60); il rifiuto 403 del servizio per il Health Manager di sede resta la regola.

I rifiuti di questa tabella sono auditati come `ACCESS_DENIED` con `permission_code` e `reason_code=OUT_OF_SCOPE`. Da C09 vale anche per creazione di stanze e di staff in un'altra sede, template ed eccezioni su una sede altrui e relazioni di cura. Un Health Manager di sede che nomina un'altra sede riceve la stessa risposta per una sede della propria organizzazione, di un'altra organizzazione o inesistente; un Health Manager di organizzazione riceve 404 per una risorsa estranea e per una inesistente. Le guardie di pagina del frontend (INT-06) nascondono le pagine senza la capability necessaria; restano cosmetiche, il server resta l'unica autorità.
