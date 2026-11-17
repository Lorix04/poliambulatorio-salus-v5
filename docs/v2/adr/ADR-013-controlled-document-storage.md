# ADR-013 — Controlled document storage

**Status:** Accepted — 2026-08-22

## Context

I documenti clinici non possono essere file statici pubblici né blob senza policy; devono seguire authorization, audit, backup e integrità.

## Decision

Metadata/relazioni in PostgreSQL, bytes in storage privato separato con key server-generated. `Document.kind` (`CLINICAL`/`ADMINISTRATIVE`) guida la policy e non è dedotto dal filename. Upload max 10 MiB, PDF/JPEG/PNG coerenti e SHA-256. Download avviene solo tramite endpoint autenticato che rivaluta ownership/relationship/field policy e audita.

Il lifecycle usa come stato iniziale canonico `PENDING_UPLOAD`, seguito da `AVAILABLE`, `QUARANTINED` o `ARCHIVED`; nessun alias `PENDING` è ammesso per Document.

## Rationale

Separa transazioni/query da streaming, evita path pubblico e rende possibile object storage futuro senza cambiare API.

## Consequences

Backup/restore deve coordinare DB, bytes, manifest e verifica hash; metadata senza file è restore fallito. Upload usa temp/move/compensation; integrity job e quarantine gestiscono mismatch. Antivirus/object storage sono Advanced.

## Alternatives considered/rejected

- File sotto frontend/static: rifiutato per bypass auth.
- Bytes PostgreSQL: rifiutati Core per backup/streaming e crescita DB.
- URL firmati diretti: rinviati; complicano revoca/audit immediato.
