# F43 — Governance & Audit evidence

**Status:** IMPLEMENTED — 2026-09-22
**Scope:** Auditor Registry + Health Manager governance workspaces

## CURRENT visual references

F43 uses the eight supplied Governance/Audit boards as the visual target:

- `01_Registro_Audit_Variant_A.png`
- `02_Registro_Audit_Variant_B.png`
- `03_Health_Manager_Organizzazione.png`
- `04_Audit_Export.png`
- `05_Health_Manager_Prestazioni.png`
- `06_Health_Manager_Professionisti.png`
- `07_Health_Manager_Privacy.png`
- `08_Health_Manager_Relazioni_Assistenziali.png`

The originals are preserved unchanged under `evidence/f43-governance/mockup/`.

## User-required visual protocol

The required protocol was applied before finalizing F43:

1. capture the F42 governance UI **BEFORE** any F43 source edit;
2. compare each CURRENT board with the existing route;
3. implement the F43 governance composition;
4. capture **AFTER HQ** using the production `staffShell`, production F43 page functions and production CSS;
5. create CURRENT / BEFORE / AFTER comparison boards;
6. probe 320, 360, 390 and 412 CSS px for document-level horizontal overflow.

The managed Chromium runtime available in this environment rejects direct navigation to the local HTTP/file application target. For reproducible evidence, screenshots use deterministic in-browser fixtures. The AFTER fixture executes the real F43 governance page functions plus the real production `staffShell` and CSS, with mocked API payloads shaped exactly like the current governance projections. It does not substitute alternative page markup for the implementation being reviewed.

Evidence folders:

- `evidence/f43-governance/before/`
- `evidence/f43-governance/mockup/`
- `evidence/f43-governance/after-hq/`
- `evidence/f43-governance/after-mobile-390/`
- `evidence/f43-governance/compare-hq/`
- `evidence/f43-governance/logs/`

## Implemented surfaces

### Auditor — `/app/auditor/audit`

- compact two-item Auditor navigation: **Registro audit / Esportazioni**;
- CURRENT-like title, minimization notice and filter card;
- filters for date interval, event, outcome, role and Request ID;
- semantic results table with outcome pills, resource icons, request-id display and row details;
- pagination composition aligned to the references;
- export overlay with reason, current-filter summary, estimate, close affordance and success/download state;
- export remains the canonical **JSON** contract and does not introduce CSV.

### Health Manager — Organization

Route: `/app/manager/organization`.

- full CURRENT-like Health Manager navigation;
- organization summary, governance notice, locations and rooms composition;
- **Nuova sede** uses the already-supported `POST /api/v2/admin/locations` action;
- no legal name, VAT number, medical director or other attributes are fabricated when absent from the current projection.

### Health Manager — Services

Route: `/app/manager/services`.

- search + specialty/status filters;
- service list, selected-row treatment and right-hand details;
- specialties side card and management dialog;
- **Nuova prestazione** and **Gestisci specialità** use already-supported catalog endpoints;
- specialty lifecycle/status is not fabricated because it is absent from the current specialty projection.

### Health Manager — Practitioners

Route: `/app/manager/practitioners`.

- search + specialty/site/credential filters;
- CURRENT-like list with credential and expiry information;
- right-hand professional summary, roles/sites/services/credential information;
- **Nuovo professionista** links an existing staff member through the already-supported endpoint;
- `#staff` remains the Staff navigation entry without inventing a second backend projection.

### Health Manager — Privacy

Route: `/app/manager/privacy`.

- version search and history table;
- right-hand current notice summary;
- draft creation, publication and text view reuse existing Privacy controllers;
- the table uses **Ritirata il**, not a fabricated “Valida dal” derived from `published_at`.

### Health Manager — Care relationships

Route: `/app/manager/care-relationships`.

- search + type/state/practitioner filters;
- CURRENT-like selected-row detail panel;
- existing revoke action is exposed with confirmation/reason;
- **Nuova relazione** is intentionally disabled: the current Health Manager contract does not expose an authorized patient-selector projection. F43 does not work around that boundary with manual public IDs or wider patient permissions.

## Accessibility and information architecture checks

F43 keeps labels bound to form controls, renders table headers as column headers, preserves row labels when tables reflow into mobile record cards, and retains keyboard row selection. Audit content stays metadata-oriented and avoids introducing clinical body content into the governance registry.

## Responsive result

`logs/responsive.txt` records the production Staff shell + production governance DOM/CSS probe. All six runtime pages report no document-level horizontal overflow at:

- 320 CSS px — PASS
- 360 CSS px — PASS
- 390 CSS px — PASS
- 412 CSS px — PASS

390 px AFTER screenshots are stored in `after-mobile-390/`.

## Fresh verification

- `node --test tests_v2/*.test.mjs` → **132/132 PASS**.
- `node --test tests/*.test.js` → **112/112 PASS**.
- `node --check frontend/v2/js/*.mjs` → **PASS** for the full V2 module set.
- targeted backend Governance/Privacy/Audit collection is blocked before execution in this runtime because `pwdlib` is not installed (`ModuleNotFoundError`). F43 does not modify backend Python files; the failure is preserved verbatim in `logs/backend-governance-tests.txt` and is not reported as a backend pass.

## Contract decisions visible in the final screenshots

- CURRENT visual composition is followed where the backend projection supports it.
- JSON audit export remains canonical despite the reference showing CSV.
- missing organization legal attributes are omitted instead of invented.
- missing specialty status is omitted instead of invented.
- Privacy does not synthesize a validity date.
- Care Relationship creation does not bypass the missing Health Manager patient selector.

See [ADR-031](../adr/ADR-031-governance-workspace-composition.md) for the architectural decision.
