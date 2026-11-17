# Performance plan

## Dataset standard

Dataset sintetico Core standard: 50.000 Patient, 200.000 Appointment e 500.000 AuditEvent. Practitioner, Location, Room, Service, Encounter, Report e Notification sono dimensionati e dichiarati nel profilo benchmark senza cambiare questi tre volumi di riferimento. Disponibilità: 180 giorni, template/eccezioni realistiche. Non si usa il database V1 come benchmark.

## Target Core

Misurati in staging dopo warm-up, con hardware, OS, versione PostgreSQL, dataset, durata, numero di run e profilo di concorrenza dichiarati. Metriche primarie: p50, p95 ed error rate. I target p95 congelati derivano dalla roadmap; una variazione richiede ADR motivato prima del benchmark finale.

| Operazione | Carico | Target p95 | Error rate/criterio |
|---|---:|---:|---:|
| Patient search paginata | profilo dichiarato | ≤500 ms | <0,5% |
| daily agenda | profilo dichiarato | ≤700 ms | <0,5% |
| availability | range dichiarato | ≤1.000 ms | <1% |
| Appointment creation | 20 concorrenti moderati | ≤1.000 ms | <0,5%; zero double booking |
| notification outbox | quando worker implementato | lag p95 secondario <30 s | zero duplicati |

`max` è informativo e non è release gate. `p99` è opzionale/informativo soltanto con campione sufficiente e metodologia dichiarata; non sostituisce p50/p95. L'Outbox lag viene misurato soltanto da FASE 12, quando esiste il worker.

## Metodo e osservabilità

Query plan (`EXPLAIN ANALYZE`) è catturato per availability, appointment list, care relationship e audit search. Indici devono corrispondere a [domain-model.md](domain-model.md). Query count budget per endpoint impedisce N+1. Connection pool, worker batch e timeout sono configurati dall'ambiente e dimensionati con misura; niente cache che eluda authorization corrente.

Metriche: latency/status per route template, DB pool/lock/deadlock, query slow, outbox lag/dead letter quando implementato, storage latency, memory/CPU. Label non includono public ID o PII. Alert Core: 5xx >2% per 5 min, readiness failure, DB pool saturation >90% per 5 min, outbox oldest >5 min quando il worker è installato, dead letter >0 e document integrity mismatch >0.

## Gate

Regression >20% p95 rispetto alla baseline release o target mancato blocca release salvo waiver con owner, causa e piano. Test di performance avviene dopo migration/analyze sul dataset standard e include autorizzazione/audit reali.
