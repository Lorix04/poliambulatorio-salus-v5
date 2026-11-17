# ADR-005 — CareRelationship policy

**Status:** Accepted — 2026-08-22

## Context

Il solo ruolo Doctor non giustifica accesso a tutti i Patient. V1 invia tutti i dati e filtra nel browser.

## Decision

L'accesso clinico Doctor richiede CareRelationship efficace con scope PRE_VISIT, ACTIVE_CARE, FOLLOW_UP o LONGITUDINAL, finestra temporale e source. Le capability concesse da tutte le relazioni valide della coppia Patient/Practitioner si uniscono, senza precedenza implicita, e restano limitate da active role, permission, field policy e ownership. Appointment/Encounter generano i primi tre; Health Manager crea LONGITUDINAL motivata con `valid_from`/`valid_until` obbligatori e audit, senza secondo approver e senza acquisire accesso clinico. Dopo follow-up il Core nega l'accesso al dossier; un eventuale accesso storico authored/participated richiederebbe una futura permission Advanced separata. Nurse usa EncounterParticipant/worklist.

## Rationale

La regola traduce il need-to-know in predicate backend deterministico e auditable.

## Consequences

Ogni list/detail/download clinico valuta Clock, stato, relationship e field policy. Revoche hanno effetto immediato. Servono test temporali e query efficienti.

## Alternatives considered/rejected

- Doctor vede tutti: rifiutato per privacy.
- Relazione manuale permanente di default: rifiutata per overreach.
- Solo ownership del report: insufficiente durante pre-visita/cura attiva.
