# Rollback e recovery plan

## Classificazione migration

`DOWNGRADE_SAFE` significa che il downgrade conserva tutti i dati introdotti o la fase non ha ancora ricevuto scritture incompatibili; include script/test di downgrade. `FORWARD_FIX_ONLY` significa che rimuovere/trasformare dati perderebbe semantica: il rollback applicativo usa versione compatibile o restore completo. La classificazione è metadata Alembic + release note, mai implicita.

## Flusso release

```text
backup verificato
→ maintenance/compatibility gate
→ alembic upgrade
→ readiness
→ smoke test
→ apertura traffico
```

Se una verifica fallisce prima dell'apertura traffico:

- DOWNGRADE_SAFE: `alembic downgrade <pre-release>` e smoke della versione precedente;
- FORWARD_FIX_ONLY: non eseguire downgrade; correggere forward se sicuro oppure ricreare PostgreSQL/storage dal backup e ridistribuire la versione precedente.

Dopo nuove scritture V2, un restore perde dati fino al backup (RPO); serve decisione incident commander, export/replay approvato degli eventi compatibili o maintenance. Non si mescolano silenziosamente database e document volume di backup ID diversi.

## Recovery database/documenti

1. isola l'ambiente e conserva evidence/log redatti;
2. crea nuova istanza, non sovrascrive l'unica copia;
3. ripristina dump PostgreSQL, document bytes e manifest dello stesso backup ID;
4. verifica migration head atteso, tutti gli hash del manifest, assenza di file mancanti/orfani, conteggi e FK; metadata DB senza bytes è `RESTORE FAILED`;
5. forza revoca sessioni/token e non riattiva job outbox già delivered senza dedupe check;
6. esegue readiness, authorization smoke, appointment/report/document smoke;
7. promuove con approvazione e registra AuditEvent/incident evidence.

## Failure matrix

| Failure | Prima risposta | Recovery |
|---|---|---|
| migration DDL fallita | transaction rollback/maintenance | fix revision o safe downgrade |
| data migration parziale | batch transaction/idempotency | resume dry-run o restore |
| app nuova non ready | traffico resta vecchio | deploy precedente; DB compatibile |
| constraint causa errori post-release | non disabilitarlo ad hoc | forward fix con evidence; restore se necessario |
| storage missing/corrotto | quarantine/download stop | restore document snapshot e verify manifest |
| outbox backlog | business resta committed | ripara worker, idempotent replay |
| credenziale/secret compromesso | revoke/rotate/isolate | rotate, session revoke, audit review |

## Prova obbligatoria

Ogni release con migration esegue in CI upgrade/downgrade quando safe e, in staging, restore rehearsal. Il release owner firma backup ID, classification, commands, expected head, smoke result e decisione go/no-go. Il runbook non usa `reset`, `seed.py` o copie V1 non verificate.
