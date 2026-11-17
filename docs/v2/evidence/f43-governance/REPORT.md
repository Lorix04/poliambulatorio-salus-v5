# F43 — Governance: implementation and validation

**Date:** 2026-10-24
**Baseline:** user-provided F42 Nurse complete archive, itself based on F41 + responsive changes. This is **not** a rebase on the later F49 branch.
**Scope:** visual frontend refinement and authorized interaction for Auditor / Health Manager. Backend, database, migrations and V1 are unchanged.
**Worktree:** standalone archive without `.git` metadata. No commit or push. GitHub connector returned no accessible repositories.

## Screens implemented

| Route | Result |
|---|---|
| `/app/auditor/audit` | Audit registry: server filters by dates/event/outcome/role/request-id, server pagination, page size, metadata-only details, JSON export modal |
| `/app/auditor/exports` | Dedicated Auditor navigation entry, same authorized audit export workflow |
| `/app/manager/overview` | Scoped aggregate overview using existing projection totals |
| `/app/manager/organization` | Organization header + locations + rooms, status badges and metadata detail |
| `/app/manager/locations-rooms` | Dedicated locations and rooms read-only view |
| `/app/manager/services` | Prestazioni + Specialità layout, filter/search on current backend page, detail panel |
| `/app/manager/staff` | Staff list and search on current backend page |
| `/app/manager/practitioners` | Search/filter, list, credentials and professional-authorizations detail panel |
| `/app/manager/privacy` | Version list and current-notice panel; create draft and publish via existing endpoints and `If-Match` |
| `/app/manager/care-relationships` | Scoped list, read-only details and patient/practitioner metadata, no dossiers |

## Backend constraint / deliberate gaps

- The provided backend only implements **audit export JSON** with up to **1,000 records** and SHA-256 manifest. The CSV form shown by the visual mockup is intentionally NOT fabricated.
- Audit export needs a valid uppercase `reason_code` (1–64 chars), CSRF token from the API client and `audit.export` server capability. The export modal does not pretend to show a stored export history.
- Existing `/governance/*` projections (except privacy drafts/publication) are **read-only**. UI must not show working creation, edits, revocations, or authorization/credential updates without implemented, tested endpoints. Details use existing projection fields only.
- Governance API list endpoints support pagination but not user-driven search parameters; to avoid misleading users, frontend says that client-side search/filter is **within the loaded page**.
- No change to scope/privilege checks. Authorization still enforced by existing backend.
- Screenshots are **Chromium offline reproductions using synthetic data**, not tests against a live PostgreSQL database or clinical data. Integration test in deployed environment still required.

## Visual evidence

- 8 user-provided mockups stored in `mockups/`.
- `comparisons/` holds 8 desktop comparisons **mockup / BEFORE F42 / AFTER F43** plus 6 mobile comparisons **BEFORE / AFTER**.
- `before/` retains 24 baseline captures. `after/` holds 40 viewport captures (10 routes at 320, 390, 768, 1440px), plus export modal capture.
- `tests/visual_checks.log` captures the browser widths/console error counts.

## Responsive findings

**Baseline (before F43):** at 320px viewport, document width was 329px (Audit) and 346px (each sampled Health Manager page). Practitioners also overflowed at 768px: 805px document width.

**After F43:** all 10 sampled routes fit the 320, 390, 768 and 1440px viewport widths. Browser synthetic render reported zero JavaScript exceptions. Intended responsive table rows change to cards below 768px.

## Tests

| Test | Outcome |
|---|---|
| V2 JS frontend (`node --test tests_v2/frontend_*.test.mjs`) | **133 / 133 PASS** (includes six new F43 checks) |
| V1 JS frontend (`node --test tests/frontend_*.test.js`) | **112 / 112 PASS** |
| V1 Python safe runner (`python scripts/run_v1_tests_safely.py`) | **37 / 37 PASS**; original SQLite SHA-256 unchanged |
| F43 Chromium interactive workflow checks (`browser_actions.py` external script) | **6 / 6 PASS** |
| F43 Chromium viewport reproductions | **40 / 40 zero document overflows, 0 JavaScript page errors** |
| JS syntax `node --check` across all V2 `.mjs` | PASS |
| Python syntax AST parse across source tree | PASS |
| Original V1 `seed.py`, SQLite DB, `app/main.py`, V1 frontend | Identical to original F42 archive (SHA-256 comparison) |
| V2 database / Docker / PostgreSQL E2E | **NOT RUN** — no target environment provisioned; cannot claim production-ready |

## Evidence environment

All screenshots reproduced via Playwright with standalone CSS/JS, deterministic stubbed API data and headless Chromium. Tests live outside application source except new `tests_v2/frontend_f43_governance.test.mjs`. Original user mockups are for comparison; no image is used as a functional webpage substitute.
