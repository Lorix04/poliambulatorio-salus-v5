# ADR-030 — Nurse assigned-activity workspace composition

**Status:** Accepted — F42, 2026-09-22
**Context:** post-F41 Doctor; F38 owns the shared Staff shell. F0–F41 remain frozen unless a concrete regression is found.

## Decision

1. F42 owns authenticated **Nurse page content** for the assigned activity worklist and the activity/encounter workspace. F38 continues to own the global Staff shell; F42 only adds Nurse-specific navigation/content composition.
2. `05_Nurse/01_Attivita_Oggi.png` is a composite visual reference covering two runtime states: `/app/nurse/today` for the daily worklist and `/app/nurse/encounters/:id` for the assigned activity detail. No hidden single-page mode is introduced only to reproduce the static board.
3. Nurse work is derived from the existing authorized Encounter/EncounterParticipant projection and `task_scope`. F42 does **not** introduce a new Task entity or bypass participant assignment.
4. The only task scopes interpreted by the Nurse UI are the existing values `VITAL_SIGNS` and `CLINICAL_RECORD`. Unknown scopes degrade to an assigned-activity label without creating new clinical semantics.
5. `VITAL_SIGNS` uses only existing Clinical Catalog entries and the existing Observation API. A value is writable only when an authorized catalog code can be resolved. Missing codes leave the corresponding control disabled; the frontend never invents a clinical code, unit or observation meaning.
6. `CLINICAL_RECORD` remains an assigned support activity and does not grant Doctor report/assertion capabilities. Nurse F42 does not create, edit, finalize or amend reports and does not create problems/allergies/medications.
7. A PLANNED encounter is started only by an explicit user action through the existing start-encounter controller. Merely viewing the page never mutates encounter state.
8. Patient identity, service, time, work state and visible observations come only from the authorized DTOs. Mockup-only facts are not fabricated to improve screenshot similarity.
9. Responsive behavior uses flexible Grid/Flexbox plus content-driven breakpoints. Worklist tables become record cards on narrow screens; the patient-safety banner, vital form and instructions stack without document-level horizontal overflow.
10. F42 modifies frontend V2 presentation/routing/tests/docs only. It adds no backend endpoint, migration, capability, role switching or V1 behavior.

## Consequences

- Nurse receives a dedicated workspace matching the CURRENT visual language instead of the generic clinical F32 presentation.
- The visual fidelity improvement does not widen Nurse authorization or create a shadow clinical workflow.
- The composite mockup remains traceable to two real routes and can be regression-tested independently.
- Unsupported catalog fields remain visibly unavailable rather than silently persisting invented clinical data.
