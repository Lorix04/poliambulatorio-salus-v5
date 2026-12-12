# CareRelationship policy

## Delta V5 autorizzato: ambito geografico

Prevale [ADR-036](adr/ADR-036-care-relationship-site-snapshot.md) per il solo ambito
di sede. Le nuove relazioni registrano una sede esplicita; LONGITUDINAL manuale
non perde la continuità nello scope assegnato. Le manuali storiche UNRESOLVED
richiedono sostituzione esplicita e non concedono accesso clinico.

Questa policy resta normativa, ma schema ed enforcement resource-aware sono implementati in FASE 9, dopo Patient master FASE 4, Practitioner FASE 4 e Appointment FASE 6. FASE 3 prepara soltanto Permission/RolePermission e l'authorization engine senza FK placeholder.

## Modello deterministico

Una CareRelationship collega un Patient a un Practitioner, ha `source`, `scope`, finestra temporale, stato, riferimenti sorgente e reason/provenance. È efficace solo se:

```text
status == ACTIVE
AND valid_from <= clock.now < valid_until (se presente)
AND practitioner attivo
AND active_role autorizzato
AND source non revocata
```

Per una coppia Patient/Practitioner, l'accesso clinico efficace è l'unione delle capability esplicitamente concesse da tutte le CareRelationship valide. Non esiste precedenza implicita né uno scope “vincente”. L'unione non può superare active role, permission, field policy, resource ownership e task/Encounter scope; in assenza di una capability esplicita vale DENY.

## Capability per scope

| Scope | Capability esplicite | Nascita/cambio e durata | Revoca/scadenza |
|---|---|---|---|
| `PRE_VISIT` | leggere demografica minima, motivo, allergie/alert strettamente necessari; nessuna scrittura dossier | nasce da Appointment `BOOKED`; da booking a check-in/start, non oltre no-show eligibility | cancel/no-show, cambio practitioner o scadenza |
| `ACTIVE_CARE` | leggere dossier e storico pertinenti all'episodio; gestire Encounter/Observation secondo ownership | nasce al check-in/Encounter; fino a terminalità Encounter | entered-in-error, riassegnazione, completion o rettifica del check-in (ADR-044, motivo `CHECK_IN_RECTIFIED`) |
| `FOLLOW_UP` | leggere dossier necessario al follow-up e report/documenti dell'episodio; creare amendment o azioni follow-up solo se permission/ownership lo consente | nasce a Encounter `COMPLETED`; `[completed_at, completed_at + 30 giorni)` | scadenza o revoca motivata |
| `LONGITUDINAL` | leggere dossier necessario alla continuità; nessuna scrittura clinica senza Encounter valido e ownership | creazione manuale Health Manager; `[valid_from, valid_until)` obbligatorio | scadenza o revoca motivata |

Il cambio practitioner in reschedule revoca la relazione precedente e ne crea una nuova; non riutilizza silenziosamente il record. Appointment `CANCELLED` o `NO_SHOW` revoca immediatamente PRE_VISIT. `ENTERED_IN_ERROR` revoca l'accesso derivato salvo obblighi di autore/storico. La rettifica del check-in (ADR-044) revoca solo le relazioni create da quel check-in (stesso `encounter_id`, `source=ENCOUNTER`) e, tornando l'appuntamento `BOOKED`, ricrea la PRE_VISIT con il limite originale `starts_at + 15 min` soltanto se quel limite è ancora futuro: dopo la soglia di no-show non nasce alcuna PRE_VISIT.

Dopo la scadenza di FOLLOW_UP, quella relazione non concede più alcuna capability. Il Core non assegna una permission separata di historical access: anche l'autore o partecipante perde quindi l'accesso al dossier tramite quella relazione scaduta. Una futura capability field-limited richiederebbe una fase Advanced esplicita; non riattiva mai implicitamente l'accesso generale. Ogni lettura consentita resta auditable.

## `LONGITUDINAL` manuale

Solo `HEALTH_MANAGER` con `care_relationship.manage` può creare una relazione manuale, indicando practitioner, patient, `valid_from`, `valid_until` obbligatorio (massimo 365 giorni), reason code e nota amministrativa non clinica. La creazione produce AuditEvent. Non è richiesto un secondo approver; il ruolo Health Manager non acquisisce accesso clinico per aver creato la relazione.

Consente al Doctor il dossier necessario alla continuità di cura e le scritture soltanto dentro un Encounter valido; non abilita report o modifiche senza episodio. Dal C05 ([ADR-047](adr/ADR-047-doctor-clinical-reasons-and-episode-bound-report-writes.md)) questo vale anche per Referti e upload: ogni scrittura richiede che l'Encounter sia visibile tramite una relazione legata a quell'episodio (ACTIVE_CARE o FOLLOW_UP nella finestra di 30 giorni); altrimenti 404 mascherato. Può essere revocata anticipatamente da Health Manager, su richiesta Patient validata secondo obblighi di cura, alla disattivazione del Practitioner o archiviazione del Patient. Revoca e scadenza sono immediate al successivo accesso e auditate.

## Nurse e partecipanti

La CareRelationship doctor-oriented non concede automaticamente accesso ai Nurse. `EncounterParticipant` assegna uno StaffMember a uno specifico Encounter/worklist, con ruolo, intervallo e task scope. Il Nurse vede e scrive solo quanto previsto dalla matrice durante l'assegnazione; la rimozione termina l'accesso immediatamente. Questo evita di modellare ogni Nurse come Practitioner longitudinalmente collegato.

## Enforcement

La query policy riceve principal, patient, resource kind, action e `Clock`; restituisce decisione e reason code. Non usa timestamp del browser. Le liste includono solo Patient/resource autorizzati tramite join/predicate backend. La serializzazione applica field visibility dopo la decisione di risorsa. Cache di decisioni non supera la request.

## Audit e test obbligatori

Creazione, promozione, scadenza materializzata, revoca, lettura sensibile consentita e negata producono AuditEvent senza corpo clinico. Test minimi: unione di scope validi, confini temporali esatti, cancel/no-show/reschedule, completion+30 giorni, revoca concorrente, practitioner inattivo, ruolo non attivo, field masking, diniego dopo scadenza, nurse assegnato/non assegnato, Health Manager senza accesso clinico e default deny.
