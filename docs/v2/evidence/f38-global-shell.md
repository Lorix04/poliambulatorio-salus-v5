# Evidence F38 — Global Shell

**Data:** 2026-09-21
**Branch target:** `v2`
**Input package:** latest F37 package including Password Reset centering and Patient Login landscape edge correction.
**RC2 protected reference:** `v2.0.0-rc2` / `359dd74347619e474753e07c40d3704eee9c2430` remains outside this package and is not moved.

## Scope

F38 consolidates the authenticated shell shared by Patient, Staff and Administration:

- brand/header lockup;
- passive organization/location context;
- account trigger and account popover;
- capability-aware notification trigger/drawer;
- desktop navigation;
- Staff/Administration sidebar and compact off-canvas navigation;
- Patient compact bottom navigation;
- persistent global footer;
- shell-level responsive/accessibility behavior.

Page-specific content remains unchanged and belongs to F39–F44. Decision:
[ADR-026](../adr/ADR-026-global-shell-composition.md).

## Concrete fixes and implementation

### Patient shell

- fixes the previously missing `PATIENT_NAV` symbol with the five already-routed destinations: Home, Appuntamenti, Referti, Profilo and Privacy;
- desktop top navigation uses active underline; compact layout becomes a five-item icon bottom navigation fixed to the viewport (compact headers disable backdrop-filter so fixed descendants are not captured by a containing block);
- shared Patient brand includes the existing Salus mark/wordmark plus passive tagline;
- account trigger uses the compact given-name presentation from the CURRENT mockup while the expanded account identity remains complete;
- account context is available without exposing a role switch;
- Patient Privacy remains a real routed footer destination and the legal line matches the CURRENT Patient shell copy.

### Staff shell

- brand, passive organization/location context, notification trigger and user context are one shared header;
- capability-filtered sidebar uses the local F36 SVG icon system;
- selected route gets a mint surface and left Salus indicator;
- Supporto helper is pinned to the sidebar footer;
- below 64rem the sidebar becomes an off-canvas navigation with backdrop, close button, Escape and focus containment.

### Administration shell

- reuses the same safe shell mechanics but has an explicit `Administration` lockup;
- preserves separation from clinical navigation/content;
- SYSADMIN still receives only existing Administration routes and server-authorized capabilities.

### Account menu

- renders name, assigned role and organization only from the current session projection;
- the only command is `Esci`;
- uses disclosure semantics (`aria-expanded` + `aria-controls`), closes on Escape and outside pointer activation, and restores focus when keyboard-closed;
- F38 intentionally does not render mockup-only Settings or Change Password actions because no canonical route/contract exists.

### Notification drawer

- uses `listNotifications()` and `markNotificationRead()` from the existing API client;
- renders read state, type icon, title, minimized message and timestamp;
- supports the already-existing per-item mark-read command and pagination;
- `Vedi tutte` is shown only for roles with an existing notifications route;
- no `Segna tutte come lette` control is created because bulk-read is not part of the current contract.

## Landmark/accessibility contract

The global shell uses native header/footer and labelled navigation regions. Patient and Staff navigation are labelled separately; account controls expose expanded/controlled state; compact Staff navigation is keyboard closable and focus-contained. These decisions follow the WAI-ARIA landmark guidance that landmarks identify major page regions and that multiple instances of the same landmark type should have distinguishable labels.

## Screenshot protocol

The shell had not changed during F37, so the last exact pre-F38 authenticated-shell captures from F36 are copied into:

- `evidence/f38-global-shell/before/`.

They cover Patient, Reception, Doctor, Health Manager and Administration desktop plus Patient/Reception/Administration compact samples. This preserves the required **before** state without regenerating a modified baseline.

The current runner cannot complete Chromium localhost/headless capture reliably. `after/` therefore uses a deterministic static snapshot harness with the **real F38 shell CSS, local Salus assets and the same shell class/landmark composition**. This is frontend visual evidence, not an E2E/backend proof. Runtime Docker screenshots remain part of the final manual review.

## Tests

Run:

```text
node --test tests_v2/frontend_*.test.mjs
```

Result after final F38 verification: **85/85 PASS**, including **10/10 F38-specific shell tests**.

The F38 tests assert:

- canonical Patient navigation exists and the missing-symbol bug cannot regress;
- no role switch/settings/password-change action is invented;
- notification drawer uses real data/per-item read and no bulk-read control;
- labelled navigation/footer shell contract exists;
- Staff off-canvas and Patient bottom navigation responsive contracts exist;
- account disclosure semantics do not claim an ARIA menu role;
- account/drawer surfaces use the local icon/design system;
- Patient header/footer fidelity is locked to the CURRENT shell copy without weakening the full account identity;
- no F38 visual harness is shipped from the production `frontend/v2/` root;
- Patient document-level account listeners receive the route AbortSignal for cleanup.

Legacy frontend tests are also executed before packaging. Backend/API/schema/migrations are not modified by F38.

## Boundary

F38 does not modify authentication, appointment/clinical/governance/Admin page data contracts, server authorization, database schema, migrations or F0–F33 behavior. It does not infer new functionality from mockup-only controls.
