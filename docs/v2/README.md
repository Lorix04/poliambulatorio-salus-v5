# Poliambulatorio Salus V2 — specifica canonica

**Delta locale V5, 2026-10-29:** collaudo HTTP/Playwright e correzioni di
isolamento in corso. [ADR-036](adr/ADR-036-care-relationship-site-snapshot.md)
registra lo snapshot di sede e la migrazione di test autorizzata. Il dossier
`REPORT_QA_SALUS_V5_WORK.md` distingue i nuovi risultati dalle prove storiche.

> **RC2 funzionale congelata; F37 Authentication implementata localmente.**
> F0–F33 restano chiuse. F34 introduce Tailwind solo build-time, F35 consolida
> il design-system contract, F36 aggiunge asset/iconografia locali e F37 applica
> il redesign alle sei superfici Authentication senza cambiare Identity. Vedi
> [evidence F37](evidence/f37-authentication.md).

## Contratto corrente post-RC2 — FASE 36

**CURRENT POST-RC2 IMPLEMENTATION:** [ADR-021](adr/ADR-021-single-role-account-contexts.md),
[ADR-022](adr/ADR-022-tailwind-build-time-layer.md),
[ADR-023](adr/ADR-023-salus-design-system-token-contract.md),
[ADR-024](adr/ADR-024-local-asset-and-icon-system.md),
[ADR-025](adr/ADR-025-authentication-visual-composition.md),
[design system](ui-design-system.md), [catalogo completo 53 visual](ui-mockup-catalog.md),
[impact plan](ui-redesign-impact-plan.md) ed [evidence F30](evidence/f30-single-role-auth.md).
B29-01 è risolto: account ed
e-mail distinti per contesto, normalized_email globalmente unique, UserRole
storico con corrente unico. F30 implementa persistenza, autenticazione contestuale,
provisioning, reassignment amministrativo e OpenAPI. F31 implementa il design
system Salus, router e shell, Authentication, Reception e Patient Portal; vedi
[evidence F31](evidence/f31-ui-core.md). Clinical/governance/Administration
applicativa sono completate in F32; vedi
[evidence F32](evidence/f32-clinical-governance-admin.md). F33 completa
responsive/accessibilità, regressione, performance e rehearsal RC2; vedi
[evidence F33](evidence/f33-final-validation.md). F34/F35/F36/F37 sono lavoro visuale
post-RC2 e non riaprono capability, API o autorizzazioni.

**HISTORICAL RC1:** roadmap F0–F28, evidence e OpenAPI descrivono la baseline
`0aeb4184ba0da1168fd257899702b75219a7886e`, tag `v2.0.0-rc1` verificato.
Non sono prove di implementazione del nuovo contratto. Le vecchie norme Identity
superseded non autorizzano scelta/switch ruolo. Vedi [gate F29](evidence/f29-design-freeze.md).

## Autorità e gate

Questa directory è la fonte autoritativa per progettare e implementare Salus V2. Le sessioni successive devono iniziare da qui, verificare il Definition of Ready della fase in [roadmap.md](roadmap.md) e non usare la cronologia della chat come specifica. In caso di conflitto prevalgono, nell'ordine: requisito approvato più recente, ADR accettato, policy di dominio, contratto API, roadmap.

La correzione preflight Identity del 2026-08-27 è consolidata in [ADR-020](adr/ADR-020-stateful-identity-security-model.md), [identity-policy.md](identity-policy.md) e nella sequenza FASE 2/3/4/8/9/12/18 di [roadmap.md](roadmap.md). La FASE 2 è account foundation, non Patient/Staff provisioning né Authorization completo.

La FASE 0 congela decisioni e piano, ma non implementa V2. Lo stato originario FASE 0 era **FROZEN FOR REVIEW**; per il contratto post-RC1 prevalgono stato e decisione F29 sopra. Le errata richieste dall'audit pre-implementazione sono registrate in [decisions.md](decisions.md); dopo il re-audit, una modifica architetturale richiede un nuovo ADR che sostituisca esplicitamente la decisione precedente e aggiorni la matrice di tracciabilità.

## Baseline V1 protetta

| Elemento | Valore congelato |
|---|---|
| Branch baseline | `main` |
| Commit baseline | `32e2168917d030d8e7fd8b41e3dc6827a11ae275` |
| Commit subject | `docs: add final application screenshots` |
| Tag | `v1.0.0` annotato |
| Database runtime | SQLite, `poliambulatorio.db` |
| Hash database | `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811` |
| Hash backup V1 | `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35` |
| Hash `seed.py` | `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B` |
| Hash albero `app/` | `60C9A830B681C2B80A6035049DDB00F3275B6D70808546B5A52C042B8E6334D1` |
| Hash albero `frontend/` | `9C80D63119920C95F7D0EB904175DAE87A3EBF1DD37E97E0F1C38973CF23C0B1` |
| Hash screenshot | `1992729DE9C98AC09F817D0111C8B87052404B8D546D836BD1FB5746237DD297` |
| Hash report | `8938AADD6F14EF7BB2947EA1F9C361DD1DC6EECC691EA0FA5863582604526669` |
| Hash README principale | `B8B81FE6AD86E6D4C74216E26775E351482A45E5E6C8DA57558B60DA4C592246` |

Gli hash di albero sono SHA-256 del manifesto ordinato `percorso:SHA256`. La V1 resta recuperabile dal tag e non deve essere riscritta.

## Evidenza V1 reale

La V1 è un monolite FastAPI/SQLAlchemy con SQLite, `create_all`, cinque entità (`Specialita`, `Medico`, `Paziente`, `Visita`, `Referto`) e API root non versionata. Il database contiene 4 specialità, 5 medici, 9 pazienti, 29 visite e 10 referti. Le visite sono 11 `PRENOTATA`, 15 `EFFETTUATA`, 3 `ANNULLATA`.

Il frontend è una SPA senza URL router, costruita con HTML, CSS, Bootstrap, Chart.js e due script globali (`app.js`, `api.js`). Il selettore Paziente/Medico è una simulazione client-side, non un confine di sicurezza. I test contengono 37 funzioni pytest su SQLite in-memory e 112 test Node su helper frontend. Non esistono autenticazione, RBAC server-side, Alembic, PostgreSQL, Docker, audit, outbox o storage documentale controllato.

## Indice della specifica

- Intento e baseline: [V1 inventory](v1-inventory.md), [scope](scope.md), [objectives](objectives.md), [stakeholders](stakeholders.md)
- Architettura: [backend](architecture.md), [frontend](frontend-architecture.md), [decisioni](decisions.md), [ADR](adr/)
- Sicurezza e identità: [identity](identity-policy.md), [permission matrix](permission-matrix.md), [CareRelationship](care-relationship-policy.md), [threat model](threat-model.md)
- Dominio: [domain model](domain-model.md), [state machines](state-machines.md), [invariants](invariants.md), [ownership](data-ownership.md), [lifecycle](data-lifecycle.md)
- Tempo e agenda: [time policy](time-policy.md), [scheduling](scheduling-policy.md)
- Interfacce: [API contracts](api-contracts.md), [error catalog](error-catalog.md)
- Affidabilità: [audit](audit-policy.md), [outbox](outbox-policy.md), [documents](document-storage-policy.md)
- Evoluzione: [migration](migration-plan.md), [rollback](rollback-plan.md), [release](release-plan.md)
- Qualità: [test](test-plan.md), [performance](performance-plan.md), [accessibility](accessibility-plan.md), [UAT](uat-plan.md), [CI](ci-plan.md), [operations](operations-plan.md)
- Piano: [roadmap](roadmap.md), [traceability](traceability-matrix.md)

## Regola di prosecuzione

La FASE 1 può iniziare solo dopo revisione umana della FASE 0. Un valore `NOT READY` o una decisione bloccante aperta impone l'arresto; non autorizza l'agente a improvvisare. PostgreSQL, modelli runtime e codice applicativo iniziano esclusivamente nella fase autorizzata.
