# ADR-029 — Doctor workspace composition

**Status:** Accepted — F41, 2026-09-22
**Context:** post-F40 Reception; F38 owns the global Staff shell. F0–F40 remain frozen unless a concrete regression is found.

## Decision

1. F41 owns authenticated **Doctor page content** for Oggi, Accessi/Pazienti assegnati, Encounter workspace, Observations, Conditions/Allergies/declared medications, Report draft/finalized versions and Report amendment. F38 continues to own the shared Staff shell; F41 only adds Doctor-specific navigation/content composition.
2. `04_Doctor/01_Oggi_Variant_A.png` is the canonical visual reference for `/app/doctor/today`. Variant B remains an alternate board for the same route and is not implemented as a second runtime mode merely to satisfy a static screenshot.
3. Doctor navigation exposes Oggi, Accessi, Pazienti assegnati, Referti and Notifiche. Encounter summary/observations/conditions remain children of Oggi; report editor/final/amend states remain children of Referti for active-nav purposes.
4. Encounter pages preserve the existing authorized encounter binding and never query arbitrary patients outside the Doctor scope. Patient safety context is rendered only from DTOs already returned by the clinical API.
5. Observations, allergies, problems and declared medications reuse existing clinical mutation contracts. Codes/units/states are authoritative; F41 does not invent reaction text, dosage, onset dates, rooms or other clinical facts absent from the contract. Declared medication UI is not a prescribing workflow.
6. Doctor report editing preserves the existing report lifecycle and optimistic concurrency: draft edits are explicit, ETag-aware, and not autosaved to browser storage. Finalization creates an immutable finalized version; amendment creates a new version and does not mutate/delete the prior version.
7. The CURRENT mockups are visual references, not schema/capability specifications. Rich-text controls, notes, version metadata, document labels or patient demographics are shown only when supported by the existing DTO/API.
8. Responsive behavior uses flexible Grid/Flexbox and content-driven breakpoints. Multi-column clinical workspaces stack to a single column on narrow screens; tables/cards reflow without document-level horizontal overflow.
9. F41 modifies frontend V2 presentation/routes/tests/docs only. It adds no backend endpoint, migration, authorization capability, role switch or V1 behavior.

## Consequences

- Doctor receives a dedicated clinical workspace instead of the generic F32 clinical presentation while Nurse remains on the generic Nurse path.
- Mockup fidelity improves without weakening role binding, safety boundaries or report immutability.
- Variant B can continue to inform future visual experiments without creating a second hidden behavior for `/app/doctor/today`.
- Unsupported mockup-only data remain visible as deliberate contract gaps rather than fabricated clinical facts.
