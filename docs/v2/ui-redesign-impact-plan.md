# F29 — inventario e piano di impatto single-role/UI

> **F32 implementation e self-audit: PASS.** Vedi
> [evidence F32](evidence/f32-clinical-governance-admin.md). Le classificazioni
> F29 sotto restano la baseline storica del piano.

**CURRENT POST-RC1 DESIGN CONTRACT**, 2026-09-17. Audit read-only precedente
confermato dal recovery; B29-01 risolto da [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Baseline osservata **HISTORICAL RC1**: `0aeb4184ba0da1168fd257899702b75219a7886e`.
Nessuna voce CHANGE/REMOVE/MIGRATION NEEDED è implementata in F29.
Le classificazioni sotto restano l'audit storico F29; i punti Identity F30 sono
ora implementati come registrato in `evidence/f30-single-role-auth.md`. I gap di
shell/componenti visuali Reception/Patient sono implementati in F31; aree
cliniche, governance e Administration applicativa sono implementate in F32.

## Inventario e classificazione

I path di questa sezione sono relativi alla radice repository.

| File/superficie RC1 | Classificazione | Impatto post-RC1 |
|---|---|---|
| `app/v2/identity/models.py`: User, Role, Permission, RolePermission | KEEP | User separato dal dominio clinico; normalized_email globalmente unique |
| stesso file: UserRole | CHANGE / MIGRATION NEEDED | corrente unico e storico non sovrascritto; unique user+role attuale non consente periodi ripetuti |
| stesso file: Session ownership FK | KEEP / CHANGE | riferimento alla propria assegnazione originaria, nessun trasferimento di sessione |
| `migrations/versions/20260827_0002_identity.py` | KEEP storico / MIGRATION NEEDED | non riscrivere revision rilasciata; F30 nuova revision e vincoli |
| `20260830_0004_organization.py` nella stessa directory | KEEP | scope/FK Organization–Location; integrarli con storico |
| `20260830_0007_patient_portal.py` | KEEP / CHANGE writer | PatientAccountLink distinto, storico e unicità live invariati |
| `20260913_0011_audit_outbox_notifications.py` | KEEP | indici/grant e snapshot audit; non cancellare eventi switch storici |
| `app/v2/identity/service.py`: login, role views, eligibility, timeout | CHANGE | unico ruolo corrente, compatibilità contesto, niente scelta client; timeout senza alternative |
| stesso file: switch_context | REMOVE | nessun command utente equivalente |
| stesso file: bootstrap/provision_staff_user | CHANGE | enforcing cardinalità in tutti i writer; SYSADMIN dedicato |
| `app/v2/identity/api.py` | CHANGE / REMOVE | login/restore DTO; eliminare input role selector, eligible_roles e auth/context in F30 |
| `app/v2/identity/errors.py`, `app/v2/main.py` | REMOVE / CHANGE | errore e handler ROLE_SELECTION_REQUIRED; non-enumeration preservata |
| `app/v2/authorization/service.py` | KEEP / CHANGE | RBAC, deny, scope, field policy; verificare corrente e ownership sessione |
| `app/v2/authorization/api.py` | CHANGE | aggiunta ruoli diventa riassegnazione atomica; scope target corrente, no self-escalation |
| `app/v2/organization/service.py` e `api.py` | CHANGE | staff linking e bootstrap scope non aggirano il writer unico di assegnazione |
| `app/v2/patients/service.py` | CHANGE | collisione e-mail di QUALSIASI account rifiutata; niente aggiunta PATIENT o riuso User |
| `app/v2/identity/audit.py`, `app/v2/audit/service.py` | KEEP / CHANGE | stop producer ROLE_CONTEXT_CHANGED; nuovo cambio amministrativo auditato; lettura storico preservata |
| `app/v2/{appointments,scheduling,clinical,reports,documents,privacy,lifecycle}` | KEEP / CHANGE consumer | principal unico; nessun indebolimento policy, task o relation union clinica |
| `app/v2/demo/generator.py`, `scripts/generate_v2_performance_data.py` | KEEP / compatibilità | demo già con account separati; adeguare fixture/schema solo in F30 |
| `frontend/v2/index.html`, `js/app.mjs`, `js/identity-controller.mjs`, `js/session-store.mjs`, `js/api-client.mjs` | REMOVE / CHANGE | picker/switch/pending credentials; nuovo contesto passivo e lifecycle |
| `tests_v2/test_identity_api.py`, `test_identity_audit_fixes.py`, `frontend_identity.test.mjs` | CHANGE | test di successo switch diventano negativi; revoca/race e rollback nuovo command |
| `tests_v2/test_identity_schema.py`, `test_authorization.py`, `test_organization.py`, `test_patient_portal.py` | CHANGE | vincoli, writer concorrenti, collisioni, cross-context deny |
| `tests_v2/identity_support.py`, `scheduling_support.py`, fixture/domain/frontend suite | CHANGE | normal fixture single-role; dati legacy multi-role solo per test espliciti di remediation |
| `docs/v2/openapi-v2.json` | KEEP F29 / CHANGE F30 | snapshot RC1 intatto; diff/regeneration solo insieme al runtime |
| `docs/v2/adr`, policy, roadmap e traceability | DOCUMENTATION ONLY | norme nuove distinte dalle prove storiche |
| Account/e-mail tra contesti | POTENTIAL BLOCKER risolto | B29-01: account ed e-mail distinti approvati; nessun realm uniqueness |

`active_role_code` negli audit è snapshot storico legittimo. Non rimuovere per
ricerca testuale PractitionerRole o EncounterParticipant.role_code: sono
qualifiche e ruoli clinici di task. CareRelationship può ancora combinare le
capability di relazioni valide entro il solo ruolo operativo; non è union RBAC.

## Frontend osservato, HISTORICAL RC1

`frontend/v2` contiene un HTML, un CSS e 12 moduli ES; nessun router o vera shell
per ruolo. Nginx ha già history fallback, ma gli asset relativi vanno verificati
su deep link. La precedente documentazione architetturale descriveva anche
obiettivi non ancora presenti: non confonderli con componenti già realizzati.

| Schermata/componente | Stato RC1 | Decisione UI |
|---|---|---|
| login/activation/recovery/reset | form/pannelli | controller riusabile, restyling e tre accessi |
| role picker/switch | presenti in HTML/store/controller/client | DELETE |
| routing, app shell, header, sidebar | assenti come sistema V2 | REPLACE composizione a pannelli; nuovi componenti |
| patient navigation / admin shell | assenti | nuove shell |
| tabelle | liste di pulsanti o JSON | sostituire rendering con table/card semantici |
| form controls | nativi, label e required | riuso semantica; restyling e validation uniforme |
| error summary / summary list | assenti come componenti | creare |
| card / status pills | card generica; nessun sistema badge | estrarre card e creare badge testuali |
| modal | dialog nativo report | riusare focus/keyboard; generalizzare |
| drawer | assente | creare per notifiche |
| pagination | presente parzialmente referti | generalizzare; altri controller non oltre prima pagina |
| skeleton | assente | creare |
| empty / service error | testo locale / messaggio globale | componenti distinti per pagina e command |
| notifications | own list, singolo mark-read | controller riusabile, pagina/drawer nuovi |
| responsive CSS | una card, breakpoint principale | sostituire layout senza perdere reflow |
| accessibilità | label, focus, live region, dialog nativo | preservare, rivalidare tutte le nuove composizioni |
| clinical banner | assente; selezioni UUID indipendenti | sostituire con contesto backend autorevole |
| master-data.mjs | capability helper senza pagine | riusare helper; governance da costruire |

Controller riusabili: scheduling-appointments, reception, patient-portal,
clinical-workspace, reports, privacy, audit-notifications. Separare rendering,
stato pagina e lifecycle senza framework. ApiError, CSRF, ETag e idempotency
backend sono basi riusabili. F31 aggiunge abort/timeout centralizzati e conserva
la chiave del medesimo tentativo di booking durante retry, azzerandola dopo
commit o nuova selezione.

## Gap API/proiezioni (non endpoint inventati)

| ID | Evidenza RC1 | Decisione/piano |
|---|---|---|
| GAP-01 | `/encounters` e dettaglio espongono id/status/time/version, non binding Patient/Appointment | F32 proiezione minima autorevole per worklist e safety banner, field policy e audit; Doctor/Nurse non usano Appointment API come bypass |
| GAP-02 | session DTO ha e-mail/ruolo, non nome e contesto organizzativo; `POST /patients` richiede `organization_public_id` non ricavabile dalla sessione Reception | F31 mostra e-mail/ruolo passivi e disabilita la creazione Patient senza chiedere UUID; F32 definisce proiezione scope minima, senza catalog read generalizzato |
| GAP-03 | Administration users DTO non espone nome, assegnazione completa, ultimo accesso/device; nessuna lista sessioni | F30 contratto assegnazione, F32 projection Identity minima; revoca tutte le sessioni esiste, non promettere revoca singola/device |
| GAP-04 | SYSADMIN può usare `/admin/staff-accounts` ma non legge cataloghi organizzativi generici | F30 delimitare opzioni provisioning minimizzate; F32 rendering. Nessuna capability clinica o master-data generica aggiunta |
| GAP-05 | Governance credenziali/inattivi non coincide col catalogo publishable `/practitioners` | F32 read projection amministrativa minima entro staff/manage policy; non mostrare righe inventate |
| GAP-06 | Privacy ha current/create/publish, non lista storica amministrativa | F32 read contract versioni minimizzato prima della pagina completa |
| GAP-07 | CareRelationship ha create longitudinal/revoke, non lista amministrativa | F32 proiezione governance senza dossier/body; filtri solo contrattualizzati |
| GAP-08 | timeline appuntamento, certi filtri e contatori non sono nei DTO disponibili | F31/F32 ridurre UI al contratto o definire proiezione minima; mai totale calcolato dalla sola prima pagina |
| GAP-09 | Patient/Reception visual mostrano stato portale, consensi e campi non sempre disponibili | F31 limitare i campi; non sostituire own API con query di altri Patient né promettere nuova gestione consensi |
| GAP-10 | Audit export corrente è JSON sincrono max1000 + manifest SHA-256 | mantenere JSON; CSV non implementato e fuori freeze funzionale, futura decisione esplicita |
| GAP-11 | Notifiche: own list e mark-read singolo; solo eventi Core | niente bulk-read/search/reminder/tipi aggiuntivi impliciti |
| GAP-12 | Account tools visual: settings/cambia password, invito con e-mail mostrata e promessa e-mail | riusare recovery/reset/activation; nessuna API password-change o introspezione pubblica invito inventata; copy aderente a IdentityDelivery |
| GAP-13 | Patient Appointment DTO omette room, vari master omettono indirizzi/stati del visual | UI ridotta ai campi autorizzati; eventuale estensione esplicita, non allargamento automatico |

I gap non sono nuovi blocker architetturali: i confini di sicurezza e il trattamento
sono congelati, lo schema delle proiezioni necessarie viene definito nella fase
owner prima del codice. Se richiedesse nuove capability o principi, STOP e nuova
decisione; i mockup da soli non la autorizzano. Il catalogo indica esattamente
quali API esistono e dove il dato è GAP/PROJECTION NEEDED.

## Migrazione/refactor F30

1. Censimento guarded della baseline PostgreSQL destinata al cutover: zero/multiple
   assegnazioni, scope/periodi, User status, PatientAccountLink, StaffMember e sessioni.
   Nessun DB è stato aperto da F29: cardinalità reale non dichiarata.
2. Remediation esplicita per conflitti; niente ruolo scelto per ordine, privilegio
   o ultima sessione. Nessun account split/merge, e-mail inventata o auto-link.
3. Nuova migration senza modificare revision rilasciate: storia ripetibile per
   stesso Role, corrente unico e account utilizzabile con una sola assegnazione.
   Constraint e locking sono deliverable F30; test anche con writer concorrenti.
4. Centralizzare enforcement per bootstrap, admin roles, staff accounts,
   StaffMember link e Patient redemption; status/time/current separati.
5. Cambio amministrativo con nuova riga, revoca globale sessioni e audit atomico.
   Verificare login/reassignment e mutation/revocation race, no stale privileges.
6. Rimuovere contratto switch e client corrispondente, aggiungere validazione dei
   tre entry context; niente finestra deploy con vecchio client abilitante.
7. Regeneration OpenAPI, fixture e regressioni solo con runtime F30 autorizzato;
   backup, upgrade da RC1/fresh e classificazione rollback secondo ADR-018.
   Dopo dati incompatibili non dichiarare downgrade sicuro: forward fix/restore.

## Sequenza F30–F33 e DoR

| Fase | Scope | Gate di uscita |
|---|---|---|
| F30 | persistence/session/auth single-role, remediation/migration, tre auth entry context, provisioning amministrativo, test security/regression | vincoli e race, collisioni non enumerative, deny cross-context, nuova sessione dopo reassignment, nessun bypass SYSADMIN; DTO/OpenAPI coerenti |
| F31 | design system, routing/shell/global components, Authentication, Reception, Patient Portal | IMPLEMENTED/SELF-AUDITED: componenti condivisi, ETag/idempotency, deep link, baseline keyboard/reflow; GAP-02 esplicito |
| F32 | Doctor, Nurse, Auditor, Health Manager, Administration e minime proiezioni backend necessarie | safety binding, task/relationship, report immutability, governance senza body, admin solo Identity/security |
| F33 | responsive/accessibility/visual regression, funzionale/security completa, fresh-clone, verifica migration e RC2 final gate | evidenze reali complete; nessun gate rosso; tag/merge/push solo su autorizzazione separata |

**DoR F30: PASS documentale, 0 BLOCKER architetturali.** Baseline verificata,
B29-01 e modello A approvati, confini contesto/assignment/sessione/provisioning e
collisioni definiti, test e remediation pianificati. Il dettaglio di constraint,
codice errore, DTO e strategia concreta di migration è esplicitamente lavoro F30,
non una decisione prodotto lasciata aperta. Prima delle mutation F30 restano
obbligatori autorizzazione della fase, precheck Git/ambiente, guard DB completo,
remediation senza conflitti irrisolti e piano rollback. PASS non avvia F30 né
certifica readiness dei dati o implementazione single-role.
