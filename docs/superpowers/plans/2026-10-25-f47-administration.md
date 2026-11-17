# F47 Administration Account Management Implementation Plan

**Goal:** Match the three supplied Administration mockups while retaining the real single-role account model and server authorization.

**Architecture:** Update the existing Vanilla ES-module Administration page builders, add isolated Administration CSS imported into identity.css, and minimally extend the Administration shell context. Keep every backend endpoint, permission, and persistence model unchanged. Use synthetic browser fixtures for visual QA only.

**Stack:** Vanilla JS ES Modules, HTML/CSS, Python Playwright/Chromium, Node.js test runner.

**Input mockups:** 01_Utenti(1).png, 02_Dettaglio_Account(1).png, 03_Nuovo_Account(1).png (1487×1058).

**Global constraints:** No fake device, browser, per-session role, or per-session revoke. No password set by an administrator. No test-account writes against a real backend. One current role. Mutations remain server-authorized.

## Task 1 — User list
- [x] Capture original page at mockup resolution.
- [x] Write the failing browser contract test.
- [x] Add Administration banner, name/email search, status and role filters, functional pagination, detail links and new-account navigation.
- [x] Verify responsive captures and simulated API filtering.

## Task 2 — Detail view
- [x] Capture original page and find geometric differences.
- [x] Add account profile, single assignment, sessions, security actions and confirmations.
- [x] Preserve global revocation only, show explicitly unavailable session metadata.
- [x] Reject non-existent status transitions (DISABLED cannot be reactivated by this API).
- [x] Verify the security panel fits near the reference and the sensitive-action confirmation gate.

## Task 3 — Account creation
- [x] Capture original page and use red-green tests.
- [x] Add split-column form and post-API success card, with mandatory employee code.
- [x] Retain invitation-based activation and duplicate-submission protection.
- [x] Exercise empty/invalid/API-error/API-success cases using synthetic responses only.

## Task 4 — Delivery
- [x] Generate screenshots on 1487×1058, 1440×900, 768×1024, 390×844, 360×800.
- [x] Produce visual overlays and diff images, record limitations.
- [x] Run all available frontend suites, browser scenarios and geometry checks.
- [ ] Test against a dedicated PostgreSQL backend with real SYSADMIN test account (not available in this isolated environment).
