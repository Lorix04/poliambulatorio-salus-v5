# F29 — design freeze e recovery gate

**CURRENT POST-RC1 DESIGN CONTRACT — DESIGN FROZEN.** Decisione approvata
2026-09-17; completamento/recovery documentale 2026-09-18. Nessuna implementazione
F30–F33. B29-01 **RESOLVED**, zero nuovi blocker architetturali.

## Recovery e baseline

Il recovery ha trovato il branch `docs/v2-29-ui-single-role-freeze`, HEAD
`0aeb4184ba0da1168fd257899702b75219a7886e`, 29 documenti tracked modificati e
4 nuovi documenti F29; index vuoto e nessun commit dopo `v2`. Il lavoro parziale
è stato preservato e completato, senza ripetere l'audit visuale completo.
Il precheck originario era sul branch `v2` con working tree pulito.

| Riferimento | Commit verificato, invariato durante F29 |
|---|---|
| v2 | `0aeb4184ba0da1168fd257899702b75219a7886e` |
| v2.0.0-rc1, peeled | `0aeb4184ba0da1168fd257899702b75219a7886e` |
| main | `32e2168917d030d8e7fd8b41e3dc6827a11ae275` |
| v1.0.0, peeled | `32e2168917d030d8e7fd8b41e3dc6827a11ae275` |

Il commit F29 appartiene soltanto al branch documentale; il suo identificatore
è ricavabile dal log Git. Nessun merge, push, tag, reset, stash o amend.

## Decisione e artefatti

[ADR-021](../adr/ADR-021-single-role-account-contexts.md) approva modello A:
UserRole storico, corrente unico, account/e-mail distinti per Patient, Staff e
Administration, normalized_email globalmente unique. Nessun auto-link o conversione;
collisione Patient redemption con qualsiasi User, incluso PATIENT, rifiutata.
Reassignment amministrativo atomico con nuova riga, revoca globale sessioni e audit.
SYSADMIN dedicato e senza contenuto clinico; PractitionerRole/participant preservati.

- [Design system](../ui-design-system.md): tokens, shell, componenti, safety,
  responsive, accessibilità e privacy.
- [Catalogo](../ui-mockup-catalog.md): tutti i 53 CURRENT del manifest aggiornato,
  attore/shell, route/API/componenti/stati/responsive/status e discrepanze.
- [Impact plan](../ui-redesign-impact-plan.md): inventario runtime/frontend,
  classificazioni, GAP-01..13, migrazione futura e macro-fasi F30–F33.
- [Traceability](../traceability-matrix.md): 16 ID F29 univoci; duplicati storici
  preservati e qualificati, nessuna rinumerazione distruttiva.

Il precedente audit read-only aveva esaminato i visual correnti; il recovery
riusa quell'analisi e verifica la copertura manifest senza rifare l'audit.
`99_Obsolete_Do_Not_Use` esclusa; immagini e ZIP non incorporati. I visual non
concedono API/capability: JSON audit resta JSON; clinical banner richiede binding
backend; governance e dettagli account/device restano gap espliciti.

## Cross-document audit

Ricerca trasversale Markdown e ricerca dei contratti nella snapshot OpenAPI
invariata: role selection/switching, cambia/scelta/selezione ruolo, active role,
active_role, active_user_role_id, eligible_roles, ROLE_SELECTION_REQUIRED,
auth/context, ruoli simultanei e secondo submit. Classificazione dei risultati:

| Classe | Occorrenze e trattamento |
|---|---|
| CURRENT — corrette | Identity/API/error catalog/frontend, invariant, timeout, permission, audit producer, scenari futuri test/UAT/CI, scope/stakeholder: unico ruolo corrente, niente selezione/switch, nuovo login dopo cambio amministrativo |
| CURRENT — divieti/piano | ADR-021 e documenti F29 nominano i contratti obsoleti solo per vietarli o pianificarne la rimozione F30; non sono residui normativi multi-role |
| HISTORICAL RC1 | ADR-004 integralmente superseded; parti pertinenti ADR-003/020; roadmap F0–F28; vecchia tabella traceability; matrice F2 test-plan; UAT-02 e prove F23/F25; OpenAPI RC1 invariata |
| HISTORICAL inventory | v1-inventory descrive il gap originario verso V2; non definisce il prodotto post-RC1 |
| TECHNICAL NAME | Session.active_user_role_id, AuditEvent.active_role_code, reason RC1 ACTIVE_ROLE_NO_LONGER_ELIGIBLE e predicate active_role descrivono storage/snapshot o il solo ruolo verificato; non autorizzano switch |
| CURRENT — concetto diverso | PractitionerRole e EncounterParticipant.role_code non sono ruoli account; union di CareRelationship resta limitata al singolo ruolo, permission e field policy |

Nei predicate di authorization, document-storage-policy, care-relationship-policy,
ADR-005, API e state-machines, “active role” indica il solo ruolo corrente
verificato secondo ADR-021. Non occorre rinominare ogni identificatore tecnico.
La lettura di eventi storici ROLE_CONTEXT_CHANGED resta consentita entro audit
policy; il producer utente viene rimosso in F30. Nessuna prova RC1 è riattribuita
come validazione del nuovo modello o redesign. Zero contraddizioni normative MAJOR
residue rispetto alla decisione single-role approvata.

## Protezione V1 e verifiche documentali

SHA-256 riconfermati in recovery, identici al precedente audit:

| Artefatto | SHA-256 |
|---|---|
| poliambulatorio.db | `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811` |
| poliambulatorio.db.backup-20260712-190741 | `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35` |
| seed.py | `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B` |

Gate documentale: diff limitato a Markdown in docs/v2; OpenAPI, runtime,
frontend, migrations, test, dipendenze, Docker, vecchie evidence e mockup invariati.
Controlli: diff --check, link locali dei documenti modificati, copertura 53 CURRENT,
unicità nuovi ID e un solo nuovo ADR, confronto dei riferimenti Git e hash protetti.
Non sono stati eseguiti test runtime, migration, seed, installazioni, server o
operazioni database. Gli esiti F23–F28 restano esclusivamente HISTORICAL RC1.

**DoR F30: PASS documentale.** Decisioni prodotto/architettura risolte e impatto
tracciato; constraint/DTO/errore concreto, censimento e remediation sono deliverable
F30. Il PASS non certifica dati migrabili né avvia F30: restano precheck di fase,
guard DB completa, piano rollback e autorizzazione dell'implementazione.

## Final gate indipendente — 2026-09-18

Auditato il commit `bb0013f95c4425f2c193c7b573b7b4af7f2be318`, figlio diretto
della baseline RC1 sopra. Precheck pulito, 34 file Markdown in docs/v2 e nessun
delta runtime/OpenAPI; confrontati diff, policy, API e mapping permission RC1.

**FG29-01 — MINOR, RISOLTO:** la frase «Auditor non acquisisce lettura utenti»
nella permission matrix poteva essere interpretata come assenza/revoca di
capability già esistenti. La revision `20260830_0003_authorization.py` assegna
ad AUDITOR `identity.user.read` e `identity.role.read`; API e FieldPolicy ne
limitano scope/campi. Chiarita la conservazione di questi accessi metadata,
senza gestione account/sessioni, nuovo grant, pagina o contesto Administration.
Nessuna nuova decisione architetturale e nessuna modifica runtime.

Riesame: single-role, contesti, storico/validità/scope, revoca globale e auth
entry context coerenti con ADR-021. Storico RC1 separato; 53 CURRENT corrispondono
esattamente alle 53 righe, 16 ID F29 univoci, vecchia tabella traceability ed
evidence RC1 conservate. Palette, shell, safety, responsive/accessibilità e tutti
i 13 gap restano contratti di design, non implementazioni. Link locali e
diff whitespace verificati; hash V1 invariati. Zero BLOCKER/MAJOR aperti.

Il gate autorizza il merge documentale --no-ff, soggetto a nuova verifica dei
refs e dei due parent. Il risultato Git del merge è registrato nel log e nel
report di esecuzione, non anticipato da questa evidence. DoR F30 soltanto
documentale; nessun branch o lavoro F30, push o spostamento del tag RC1.
