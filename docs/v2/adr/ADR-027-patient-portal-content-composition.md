# ADR-027 — Patient Portal content composition

**Status:** Accepted — F39, 2026-09-21
**Context:** post-RC2 visual work; F34–F38 accepted locally. F0–F33 remain frozen unless a concrete regression is found.

## Decision

1. F39 owns only authenticated **Patient Portal page content**. F38 remains the owner of the global Patient shell (header, navigation, account disclosure, notifications and footer).
2. The CURRENT Patient Portal mockups are the visual reference for Home, Appointments, booking, booking confirmation, Reports, Report detail, Profile, Privacy and Appointment detail. They do not authorize new backend fields, states, permissions or commands.
3. Patient booking receives its own `patientBook()` composition instead of reusing the Reception booking page presentation. It continues to use the existing scheduling controller and own-patient contract; no patient selector or patient public id is accepted from the browser.
4. Appointment actions remain server/capability/state constrained. Patient cancellation uses the existing `PATIENT_REQUEST` reason and rescheduling keeps the current optimistic concurrency/idempotency behavior.
5. Reports expose only states already visible to the Patient contract (`FINAL`, `AMENDED`, `ENTERED_IN_ERROR`). Report bodies and documents come only from the existing report/document APIs; no clinician/specialty/location information is invented when it is absent from the projection.
6. Profile preserves the existing server-derived Patient profile and optimistic ETag update flow. F39 may edit only fields already accepted by the Patient profile API; it does not add mockup-only account settings or password-change controls.
7. Privacy uses only current notice, own consent history and own minimized access-log projections. The UI must not infer or expose staff identity from audit metadata.
8. All Patient form controls retain visible labels; contextual instructions remain associated with the relevant form or control. Dynamic booking/search/result regions use non-disruptive status/live-region semantics.
9. Responsive behavior is implemented in the Patient page layer without changing the F38 shell contract. Tables may remain horizontally scrollable where preserving column relationships is safer than lossy card conversion.
10. F39 does not modify backend, API schemas, database migrations, authorization policy, role model or V1.

## Consequences

- Patient pages can match the CURRENT mockups without coupling their visual hierarchy to Reception markup.
- Data shown to the Patient stays truthful to existing authorized projections.
- Booking and appointment commands remain reusable controller/domain behavior while presentation is Patient-specific.
- F40+ can restyle Staff workspaces without reopening Patient content or the Global Shell.
