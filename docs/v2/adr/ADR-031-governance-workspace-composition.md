# ADR-031 — Governance & Audit workspace composition

**Status:** Accepted — F43, 2026-09-22
**Context:** post-F42 Nurse; F38 owns the shared Staff shell. F0–F42 remain frozen unless a concrete regression is found.

## Decision

1. F43 owns the page-level composition of the **AUDITOR** registry/export surface and the **HEALTH_MANAGER** governance surfaces. F38 continues to own the shared Staff shell.
2. The eight CURRENT Governance/Audit mockups are visual references, not authorization or data-contract specifications. F43 may reproduce their hierarchy, spacing, filtering, table/detail and modal patterns only with data/actions already exposed by the current backend contract.
3. Auditor navigation exposes `Registro audit` and `Esportazioni`. The export destination is the existing audit route with an export overlay; it is not a second audit data model.
4. Audit remains a metadata-only governance surface. F43 does not add clinical body fields to audit events and does not use the static mockup to widen the auditor projection.
5. Audit export remains **JSON**, the canonical server contract. The CSV affordance in the static reference is intentionally not implemented. Export requires the existing reason code and remains bounded by the server export limit.
6. Health Manager navigation follows the CURRENT information architecture: Panoramica, Organizzazione, Sedi e stanze, Prestazioni, Staff, Professionisti, Privacy and Relazioni assistenziali. Hash destinations may identify a subsection of an existing route; they do not create new server resources.
7. Organization, locations, rooms, services, practitioners, privacy notices and care relationships render only fields present in their current minimized governance projections. Mockup-only legal, clinical or lifecycle attributes are not synthesized.
8. F43 reuses only existing mutation endpoints for location, specialty, service, practitioner, privacy publish/create and care-relationship revoke. No new backend endpoint, capability or schema is added.
9. `Nuova relazione` remains unavailable to Health Manager until an authorized patient-selector projection exists. F43 does not accept arbitrary patient public IDs as a UI substitute and does not grant `patient.read.demographics` to make the mockup actionable.
10. Privacy history uses `published_at` and `retired_at` according to their actual semantics. It does not relabel publication time as an invented `valid_from` field.
11. Specialty rows do not display a fabricated active/inactive status because the current specialty projection has none.
12. Responsive governance tables reflow to labelled record cards on narrow screens. Form controls retain programmatic labels, table headers retain column semantics, and selected-row/detail behavior remains keyboard accessible.
13. F43 modifies frontend V2 presentation/routing/client bindings/tests/docs only. V1 behavior and backend Python code remain unchanged.

## Consequences

- Governance and Audit now visually track the CURRENT references much more closely than the generic F32 workspaces.
- Static-reference affordances that contradict the runtime contract remain visibly constrained instead of being silently implemented as shadow behavior.
- Audit export, care-relationship creation and missing projection fields remain explicit examples where contract fidelity takes priority over screenshot imitation.
- The visual regression protocol retains BEFORE, CURRENT, AFTER and responsive evidence for later review.
