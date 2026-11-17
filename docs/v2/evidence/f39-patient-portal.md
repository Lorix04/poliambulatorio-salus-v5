# Evidence F39 — Patient Portal

**Data:** 2026-09-21
**Target branch:** `v2`
**Input package:** F38 package after the accepted F37 Patient Login/Password Reset fixes.
**Protected RC2 reference:** `v2.0.0-rc2` / `359dd74347619e474753e07c40d3704eee9c2430` is not moved by this exported package.

## Scope

F39 restyles and consolidates the Patient Portal content while preserving the F38 Global Shell:

- Home/dashboard;
- Appointments list;
- Appointment detail and Patient actions;
- own-patient booking, slot selection, review and confirmation;
- Reports list and client-side filters;
- Report detail and protected document download;
- Profile/contact update;
- Privacy notice, own consent history and minimized own access log.

Decision: [ADR-027](../adr/ADR-027-patient-portal-content-composition.md).

## Contract-preserving implementation

### Home

The dashboard now follows the CURRENT visual hierarchy: greeting, next appointment, profile summary, booking CTA, latest report and latest notifications. Values are loaded only from `portal.loadProfile()`, `scheduling.listAll()`, report and notification APIs. Enrichment with catalog/detail data is best-effort; missing optional data is omitted rather than invented.

### Booking

F39 introduces a dedicated `patientBook()` page. It still delegates slot search, slot selection and booking to the existing scheduling controller, so retry/idempotency behavior remains unchanged. The browser never supplies a patient selector/public id. The visual flow is Prestazione → Disponibilità → Conferma, with an explicit review before commit and a success state only after `scheduling.book()` resolves.

### Appointments

The Patient list is separated into upcoming/past/all visual filters and uses date tiles plus authorized detail links. Detail keeps `appointmentActions(... actor: "PATIENT")`, existing reschedule behavior and `PATIENT_REQUEST` cancellation. F39 does not expose Reception check-in/no-show commands to Patient.

### Reports

The list renders only `FINAL`, `AMENDED` and `ENTERED_IN_ERROR`, with year/type filters over the already-authorized projection. Detail reads the existing report endpoint, renders only consultable versions, and downloads documents through the protected document API. No missing clinician/specialty/location metadata is fabricated.

### Profile and Privacy

Profile continues to use the server-derived own-patient endpoint and the existing ETag-aware update controller. Account settings/password change are not invented. Privacy uses current notice, own consents and own minimized access log; the F39 UI intentionally does not expose staff identity or sensitive technical audit fields.

## Accessibility/reflow

- Booking/profile/filter controls use visible native labels.
- Booking instructions remain adjacent to the form and dynamic availability/review regions use `aria-live="polite"`.
- Existing validation summary/error association remains unchanged.
- Desktop two-column layouts collapse to one column below the shell breakpoint; compact content rules exist below 48rem.
- Patient Privacy tables preserve relationships with an overflow container rather than dropping columns.

## Screenshot protocol

Before modification, deterministic desktop snapshots of the F38 Patient content were captured into `evidence/f39-patient-portal/before/`.

After modification, the same Patient routes were captured into `evidence/f39-patient-portal/after/` using a deterministic static visual harness backed by the real F39 design tokens/CSS class contract. The current runner cannot complete reliable browser navigation to the local Docker application, so these are **visual regression evidence, not E2E/backend proof**. Real Docker screenshots remain mandatory in the later manual role review.

CURRENT mockups remain the reference; they are not copied into production assets.

## Tests

Commands:

```text
node --test tests_v2/frontend_f39_patient_portal.test.mjs
node --test tests_v2/frontend_*.test.mjs
node --test tests/frontend_*.test.js
```

Final results:

- F39-specific: **9/9 PASS**;
- all V2 frontend: **94/94 PASS**;
- V1/legacy frontend regression: **112/112 PASS**.

The F39 gate additionally checks that Patient booking has no patient selector/public-id input, report state exposure remains bounded, Profile keeps the ETag-aware controller, Privacy uses only own projections, no fake phone/contact is introduced, semantic tokens are preserved and the local icon subset covers the new Patient visual language.

## Boundary

F39 changes frontend Patient content only. It adds no schema/migration, no backend route, no new authorization capability, no role switching and no change to V1. F40 remains responsible for Reception-specific page content.
