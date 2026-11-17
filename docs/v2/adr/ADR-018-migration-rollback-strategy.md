# ADR-018 — Migration rollback strategy

**Status:** Accepted — 2026-08-22

## Context

Non tutte le migration sono reversibili senza perdita. Un `downgrade` nominale può dare falsa sicurezza, soprattutto con transform clinici/documenti.

## Decision

Ogni Alembic revision è `DOWNGRADE_SAFE` o `FORWARD_FIX_ONLY`. Release segue backup→migration→readiness→smoke. Safe può fare downgrade testato prima/in compatibilità; forward-only richiede forward fix o restore PostgreSQL+document bytes+manifest dello stesso backup ID con verifica hash e app precedente. Metadata senza bytes è restore fallito.

## Rationale

Rende esplicito il costo reale del rollback e obbliga backup/restore rehearsal.

## Consequences

Migration metadata/release note/test sono gate. Dopo scritture incompatibili, restore implica RPO e decisione incident. V1 import resta script/batch separato e read-only sulla fonte.

## Alternatives considered/rejected

- Ogni downgrade dichiarato safe: rifiutato perché può perdere semantica.
- Solo forward sempre: rifiutato per operazioni semplici reversibili e recovery lento.
- Schema auto-create: rifiutato per drift e assenza history.
