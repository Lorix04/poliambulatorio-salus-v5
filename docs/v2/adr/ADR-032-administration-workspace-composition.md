# ADR-032 — Administration workspace composition

**Status:** Accepted — F44, 2026-09-22
**Context:** post-F43 Governance & Audit; F38 owns the shared shell foundation while Administration remains a dedicated SYSADMIN context. F0–F43 remain frozen unless a concrete regression is found.

## Decision

1. F44 owns the page-level composition and Administration-specific shell treatment for `/administration/users`, `/administration/users/:id` and `/administration/users/new`.
2. The three CURRENT Administration mockups are visual references, not identity, authorization or session-contract specifications. F44 reproduces hierarchy, spacing, filters, tables, cards, guidance and success states only where the current API supports the underlying data/action.
3. The account model keeps exactly one administrator-assigned current role. The detail page therefore uses **Cambia assegnazione** rather than implementing the mockup's **Aggiungi ruolo** as simultaneous multi-role membership.
4. Reassignment continues to use the existing server mutation and revokes sessions according to the existing identity contract. F44 does not introduce client-side shadow assignments.
5. Session rendering is metadata-only. Device/browser/user-agent values shown in the static reference are not synthesized when they are absent from the current projection.
6. Session revocation remains the supported bulk account action. F44 does not invent a per-session revoke endpoint or pretend a row action exists when the backend exposes only `revokeAdminUserSessions`.
7. Staff provisioning continues to require the current backend fields, including `employee_code`, `role_code`, `organization_public_id` and optional `location_public_id`. A screenshot cannot remove a required API field.
8. The provisioning success card is a real post-mutation UI state: it is shown only after the existing provisioning request succeeds and uses the returned account identifier for **Apri account**.
9. Administration remains a technical account/access workspace. It does not expose patient clinical content or widen SYSADMIN access to clinical records.
10. Form controls retain labels, data tables retain header/cell semantics, and narrow layouts reflow table records with explicit labels rather than requiring horizontal scrolling.
11. F44 modifies V2 frontend modules, styles, tests and documentation only. Backend Python, V1 behavior and existing authorization rules remain unchanged.
12. Because managed Chromium blocks local application navigation in the execution environment, F44 visual evidence uses a deterministic fixture that loads real production CSS and mirrors the final DOM/class contract. Automated frontend tests are the separate behavior gate; visual fixtures are not represented as live page-module E2E execution.

## Consequences

- Administration visually tracks the CURRENT references substantially more closely while preserving the real identity/session model.
- Mockup affordances that would imply multi-role accounts, fabricated device metadata or unsupported per-session revocation are intentionally replaced by contract-valid controls.
- The required employee code remains visible in account creation despite the visual reference omitting it.
- BEFORE, CURRENT, AFTER and responsive evidence remain available for later visual review, with the local-browser limitation documented explicitly.
