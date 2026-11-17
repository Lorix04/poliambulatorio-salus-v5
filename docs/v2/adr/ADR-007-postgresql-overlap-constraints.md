# ADR-007 — PostgreSQL overlap constraints

**Status:** Accepted — 2026-08-22

## Context

Il controllo Python V1 può perdere una race. Appointment e ScheduleBlock competono per Practitioner/Room ma sono aggregate distinti.

## Decision

Usare `ResourceOccupancy` come proiezione tecnica persistita di Appointment o ScheduleBlock e unica superficie di due exclusion constraint GiST su `tstzrange [)` per practitioner e room quando active. Trigger/funzioni PostgreSQL gestiti via Alembic derivano la riga dall'owner nella stessa transaction; il normale ruolo applicativo non scrive occupancy arbitrarie. `btree_gist` è migration esplicita. Tutti i writer scheduling condividono lock row/version e advisory ordinati per risorsa e per tutte le date locali toccate, poi rivalidano integralmente; il constraint è ultima difesa.

## Rationale

Un'unica superficie DB impedisce overlap anche tra owner type e sotto concorrenza reale.

## Consequences

`BOOKED`, `CHECKED_IN` e `FULFILLED` hanno occupancy active (`FULFILLED` conserva uso storico e buffer); `CANCELLED` e `NO_SHOW` confermato sono inactive. Servono reconciliation, failure test, test PostgreSQL multi-connection, lock ordering e intervalli oltre mezzanotte. Failure mapping usa constraint name→`SLOT_ALREADY_BOOKED`.

## Alternatives considered/rejected

- Check applicativo soltanto: rifiutato per race.
- Constraint separati Appointment/Block: rifiutati perché non vedono l'altra tabella.
- Serializable globale: rifiutato per costo/conflitti e non sostituisce modello esplicito.
