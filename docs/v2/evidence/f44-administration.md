# F44 — Administration evidence

**Status:** IMPLEMENTED — 2026-09-22
**Scope:** SYSADMIN Administration workspace

## CURRENT visual references

F44 uses the three supplied Administration boards as the visual target:

- `01_Utenti.png`
- `02_Dettaglio_Account.png`
- `03_Nuovo_Account.png`

The originals are preserved unchanged under `evidence/f44-administration/mockup/`.

## User-required visual protocol

The required UI protocol was applied for F44:

1. preserve the F43 Administration UI as **BEFORE** before editing F44 source;
2. compare each BEFORE state against the corresponding CURRENT mockup;
3. implement the F44 Administration composition;
4. capture the final **AFTER HQ** composition using the real production F44 CSS and the same DOM/class contract used by the Administration pages;
5. create CURRENT / BEFORE / AFTER comparison boards;
6. probe 320, 360, 390 and 412 CSS px for document-level horizontal overflow.

The managed Chromium runtime available in this environment blocks direct navigation to the local application target (`ERR_BLOCKED_BY_ADMINISTRATOR`). Therefore the screenshot gate uses deterministic in-browser fixtures rather than claiming a live localhost navigation. The AFTER fixture loads the real production token/base/component/shell/page CSS and markup that mirrors the final F44 page structure and API-shaped data. Production page behavior is verified separately by the frontend test suite. This limitation is recorded here so visual evidence is not confused with an end-to-end browser execution of the page modules.

Evidence folders:

- `evidence/f44-administration/before/`
- `evidence/f44-administration/mockup/`
- `evidence/f44-administration/after-hq/`
- `evidence/f44-administration/after-mobile-390/`
- `evidence/f44-administration/compare-hq/`
- `evidence/f44-administration/logs/`
- `evidence/f44-administration/harness/`

## Implemented surfaces

### Users — `/administration/users`

- Administration-specific header/context and sidebar aligned to CURRENT;
- `Utenti`, `Ruoli`, `Sessioni`, `Sicurezza` navigation and Administration support label;
- CURRENT-like page title, **Nuovo account** CTA and compact Administration information banner;
- search by name/e-mail plus state and role filters and **Azzera filtri**;
- semantic user table with avatar, e-mail, state, current role, last access, open action and pagination composition;
- role options are loaded from the existing Administration role catalog rather than hard-coded as an authorization source.

### Account detail — `/administration/users/:id`

- CURRENT-like title/back navigation and account state badge;
- account summary, creation date, state and existing employee code;
- current role/site assignment card;
- active-session metadata card;
- account lifecycle/security actions with confirmation.

The static reference shows **Aggiungi ruolo**, but the backend identity model supports one administrator-assigned current role. F44 therefore exposes **Cambia assegnazione** and preserves the existing reassignment semantics instead of introducing simultaneous roles.

The static reference also shows device/browser rows and per-session revoke. The current Administration projection exposes server-side session metadata and a bulk revoke action only. F44 therefore does not fabricate device/browser/user-agent values and exposes **Revoca tutte le sessioni** rather than a non-existent per-session mutation.

### New account — `/administration/users/new`

- CURRENT-like two-column composition with stacked form cards and right-hand guidance;
- account identity fields, role, organization and optional location assignment;
- required `employee_code` is retained because it is part of the existing staff-provisioning contract even though the CURRENT board de-emphasizes it;
- one operational role is assigned during provisioning;
- activation guidance makes clear that the administrator does not choose the user's password;
- the success panel is revealed only after `provisionStaffAccount(...)` resolves successfully, and links to the returned account.

## Contract decisions

F44 treats the mockups as visual references, not as permission/data specifications:

- one current role remains canonical;
- role reassignment replaces the current assignment and keeps server-side authorization authoritative;
- session rendering uses only projected metadata and does not synthesize client device identity;
- only the existing bulk session revocation is exposed;
- `employee_code`, organization and optional location remain part of provisioning because the real endpoint requires them;
- Administration remains a technical account/security workspace and does not expose patient clinical content;
- F44 changes V2 frontend presentation/tests/docs only; it does not widen backend permissions or schemas.

## Accessibility and responsive behavior

Forms keep programmatic labels, and Administration data grids use semantic table headers/cells before reflowing into labelled record cards on narrow screens. Mobile table cells use `data-label` relationships and long values are allowed to wrap so the 320 px layout remains usable.

`logs/visual-responsive.json` records the deterministic final CSS/DOM probe. All three F44 surfaces report no document-level horizontal overflow at:

- 320 CSS px — PASS
- 360 CSS px — PASS
- 390 CSS px — PASS
- 412 CSS px — PASS

390 px AFTER screenshots are preserved in `after-mobile-390/`.

## Fresh verification

- `node --test tests_v2/frontend_*.test.mjs` → **138/138 PASS**.
- `node --test tests/frontend_*.test.js` → **112/112 PASS**.
- `node --check frontend/v2/js/*.mjs` → **PASS** for the full V2 module set.
- targeted backend identity/authorization test collection is blocked before execution in this runtime because `pwdlib` is not installed (`ModuleNotFoundError`). The failure is preserved verbatim in `logs/backend-targeted.txt` and is **not** reported as a backend pass. F44 does not modify backend Python files.

## Visual comparison artifacts

- `compare-hq/01_users.png` — CURRENT / BEFORE F44 / AFTER F44
- `compare-hq/02_detail.png` — CURRENT / BEFORE F44 / AFTER F44
- `compare-hq/03_new.png` — CURRENT / BEFORE F44 / AFTER F44

See [ADR-032](../adr/ADR-032-administration-workspace-composition.md) for the architectural decision.
