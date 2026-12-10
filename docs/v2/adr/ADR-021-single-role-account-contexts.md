# ADR-021 — Single-role accounts, account contexts e storico UserRole

**Status:** Accepted — FASE 29, 2026-09-17.
**Authority:** decisione esplicita del product owner nel recovery F29; B29-01 RISOLTO.
**Parzialmente superato da:** ADR-046 (C04.2), solo per il ricollegamento verificato dell'account precedente allo stesso paziente; la regola «niente riuso di User» resta per gli inviti di prima attivazione.
**Supersedes:** ADR-004 integralmente; ADR-003 e ADR-020 limitatamente a multi-role,
selezione/cambio ruolo, session transfer e classificazione timeout tramite ruoli alternativi.
**CURRENT POST-RC1 CONTRACT:** implementato in F30 dalla revision
`20260918_0015` e dal runtime account-context; non descrive RC1.

## Decisione

Ogni account Salus ha un solo ruolo operativo assegnato amministrativamente.
Patient, Staff e Administration sono contesti di account distinti:

| Contesto | Unico ruolo ammesso nell'account | Login UI |
|---|---|---|
| Patient | PATIENT | `/patient/login` |
| Staff | uno fra RECEPTION, DOCTOR, NURSE, HEALTH_MANAGER, AUDITOR | `/staff/login` |
| Administration | SYSADMIN | `/administration/login` |

La stessa persona fisica usa account distinti con e-mail di login distinte se opera
in più contesti. `User.normalized_email` resta GLOBALMENTE UNIQUE, con la
normalizzazione esistente; non diventa unique per `(context,email)`. Non si
introducono Person globale, matching automatico, federation, account merge,
sessioni cross-context o collegamenti fra account della stessa persona. Questi
sono fuori scope/Advanced e richiederebbero una nuova decisione.

StaffMember e Practitioner restano distinti da User e PatientAccountLink. Una
corrispondenza anagrafica fra Staff e Patient non concede accesso al portale.
SYSADMIN usa sempre un account Administration dedicato, non compare fra i ruoli
staff assegnabili nel provisioning ordinario e non riceve capability cliniche.

Una redemption Patient con e-mail già usata da QUALSIASI account Salus, anche
PATIENT, fallisce con errore di dominio non enumerativo: niente riuso di User,
conversione, auto-link o aggiunta di ruolo. L'operatore deve invitare un indirizzo
di login distinto. Codice/status pubblico e dettaglio runtime dell'errore sono
deliverable F30. Il reissue di un invito ancora PENDING non crea un altro account;
non deroga al controllo globale durante redemption. Lo storico dei link REVOKED
resta conservato e non autorizza a riutilizzare automaticamente il vecchio User.

## Modello A approvato: assegnazioni storiche

UserRole resta l'entità di assegnazione. Un User può avere più righe storiche nel
tempo, ma al massimo UNA assegnazione operativa corrente. Un account utilizzabile
deve averne esattamente una, compatibile col proprio contesto. Non introdurre
`User.role_id` in sostituzione di UserRole.

Account status, designazione corrente, `Role.active` e validità temporale sono
concetti distinti. Una sospensione/disabilitazione o un'assegnazione non utilizzabile
nega accesso senza scegliere un altro ruolo. Restano Clock e intervalli half-open.
Organization/Location appartengono all'assegnazione e rispettano lo scope canonico;
nessuna multi-organizzazione o selezione scope privilegiata è introdotta da F29.

La riassegnazione amministrativa chiude la vecchia assegnazione e crea una NUOVA
riga, anche tornando in seguito allo stesso Role. Non sovrascrive ruolo, scope o
periodo precedente per rappresentare la nuova mansione. La chiusura di lifecycle
è ammessa; lo storico risultante e i suoi riferimenti devono restare preservati.
Sessioni e audit storici mantengono il contesto originario. PractitionerRole e
EncounterParticipant.role_code restano qualifiche/task clinici, non ruoli account.

Il cambio mansione ordinario opera all'interno del contesto Staff; non converte
un account Patient o Administration in staff né viceversa. Servono account distinti.
Per SYSADMIN bootstrap/provisioning privilegiato restano separati dal normale staff.

## Cambio amministrativo e sessioni

Un command autorizzato, con controllo server-side di capability, target e scope,
esegue atomicamente: chiusura vecchia assegnazione → nuova UserRole → revoca di
TUTTE le sessioni dell'account → audit del cambio → commit. Richiede motivo e
protezione da aggiornamenti concorrenti; nessuna auto-assegnazione privilegiata.
Se audit o revoca falliscono, il cambio non committa. Il nuovo ruolo richiede
nuovo login; nessuna sessione esistente viene trasferita alla nuova assegnazione.
Il controllo per richiesta deve negare un riferimento non più corrente/usabile,
anche in presenza di concorrenza con login o altre mutation.

Sessioni opache, token hash-only, CSRF, Origin, cookie, throttle, reset con revoca e
audit sincrono restano. I timeout sono derivati dal solo ruolo assegnato: Patient
60 minuti idle/24 ore absolute; Staff e Administration 30 minuti/8 ore, secondo
la configurabilità già canonica. Nessun fallback e nessuna union di ruoli.

## Accessi e contratto client

Identity service può essere condiviso. Il backend verifica la compatibilità fra
entry context richiesto e ruolo assegnato; URL, header o stato browser non provano
autorizzazione. Una combinazione incompatibile è negata senza accesso o selezione
alternativa. La destinazione workspace viene risolta dal contesto/ruolo verificati
server-side e dalle capability. Recovery conserva risposta non enumerativa.

Nel nuovo contratto non esistono role picker, role switcher, scelta ruolo al login,
`eligible_roles`, `ROLE_SELECTION_REQUIRED`, input utente per selezionare UserRole
o `POST /api/v2/auth/context`. Il ruolo può comparire solo come informazione
passiva. La UI non è mai security boundary. F30 definisce i DTO finali e il piano
di rimozione incompatibile coordinato con client e snapshot OpenAPI; F29 non li cambia.

## Alternative e motivazione

| Criterio | A: UserRole storico, corrente unico (scelto) | B: User.role_id diretto | C: puntatore corrente + storico |
|---|---|---|---|
| Migration | Evoluzione vincoli e remediation | Trasferisce scope e molti riferimenti | Nuovo puntatore e coerenza aggiuntiva |
| Audit/storia | Preserva assegnazioni e FK | Serve comunque storico separato | Storia esplicita |
| Scope org/location | Sull'assegnazione | Da rimodellare | Sull'assegnazione |
| Provisioning | Evoluzione writer esistenti | Maggiore riscrittura | Writer coordinati col puntatore |
| Sospensione | Stato distinto dalla corrente | Possibile, ma storia separata | Stato distinto |
| Revoca sessioni | Preserva assignment originario | Versione/snapshot equivalente necessario | Preserva assignment originario |
| Authorization | Minore distanza da RC1 | Refactor trasversale | Lookup e vincoli aggiuntivi |
| Semplicità/regressioni | Miglior compromesso; rischio medio | Semplice solo ignorando storia; rischio alto | Maggior complessità strutturale |

A è approvata per continuità con scope, audit e session ownership. C non viene
congelata come schema aggiuntivo; l'enforcement concreto è responsabilità F30.
La policy e-mail distinta conserva il principio di identificazione globale e
risolve B29-01 senza introdurre un identity realm per contesto.

## Migration, sicurezza ed evidence

RC1 consente più UserRole, unique `(user_id,role_id)`, riassegnazioni in-place e
Patient activation che riusa User. Sono HISTORICAL RC1, non norme future.
F30 deve censire tutte le assegnazioni, binding e sessioni; nessuna scelta
automatica del ruolo da mantenere né split/merge silenzioso di account. Casi
ambigui richiedono remediation amministrativa esplicita prima del cutover.
Unique parziale da sola non prova l'esistenza di una assegnazione utilizzabile.
Constraint PostgreSQL, ordine lock, rappresentazione corrente, storage del
contesto, rollback e trasformazione dati sono decisioni implementative F30,
con prove concorrenti e vincoli coerenti col contratto qui approvato.

Nessuna riscrittura di audit append-only, nessun dato clinico/SYSADMIN bypass.
Vedi [impact plan](../ui-redesign-impact-plan.md), [UI](../ui-design-system.md),
[catalogo](../ui-mockup-catalog.md), [traceability](../traceability-matrix.md).
