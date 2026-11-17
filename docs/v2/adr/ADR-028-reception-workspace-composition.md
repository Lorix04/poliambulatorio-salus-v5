# ADR-028 — Reception workspace composition

**Status:** Accepted — F40, 2026-09-21
**Context:** post-F39 Patient Portal; F38 owns the global Staff shell. F0–F33 remain frozen unless a concrete regression is found.

## Decision

1. F40 owns authenticated **Reception page content** for Panoramica, Agenda, Patients, assisted booking, Appointment detail/check-in and Notifications. F38 continues to own the shared Staff shell.
2. The CURRENT Reception mockups are visual references, not authorization or schema specifications. F40 must not invent fields, states, history, rooms, wait-list commands, bulk notification actions or clinical content when they are absent from the existing DTO/API contract.
3. Reception dashboard and Agenda may enrich authorized appointment summaries with existing Appointment detail, Patient and Catalog endpoints to render patient, practitioner, location and service context. Optional enrichment failures degrade gracefully rather than fabricating values.
4. Patient search/detail remain administrative. Contact update preserves the existing Reception controller/ETag flow. Portal invite/revoke reuse the existing portal commands. No clinical dossier/report body is exposed from Reception.
5. Reception booking is presented as a four-step assisted flow — Patient → Service/location → Availability → Confirmation — while delegating slot search, selection, idempotent booking and conflict handling to the existing scheduling controller. Mockup-only administrative notes are omitted because no supported booking field exists for them.
6. Appointment detail derives available commands from `appointmentActions(... actor: "RECEPTION")` and current capabilities. Check-in, reschedule, cancel and no-show are not shown when forbidden by state/permissions. A check-in success banner is UI state derived from the persisted appointment status.
7. The CURRENT check-in mockup contains an administrative timeline, but F40 does not render one because the Reception DTO does not expose authoritative history. Room/ambulatory labels are likewise omitted unless supplied by the API.
8. Reception Notifications use the existing paginated list/read contract. F40 may add client-side All/Unread/Read presentation but does not add a bulk-mark-read command.
9. Responsive behavior uses flexible Grid/Flexbox plus content-driven breakpoints. Reception data tables reflow to labelled cards on narrow screens; booking, rails and action groups collapse to a single column. No horizontal overflow is accepted at 320–412 CSS px.
10. F40 modifies frontend V2 presentation/tests/docs only. It adds no backend route, database migration, authorization capability, role switch or V1 behavior.

## Consequences

- Reception now follows the same Salus visual language as F37–F39 while keeping administrative/clinical boundaries explicit.
- Mockup fidelity can improve without falsifying unsupported operational data.
- Scheduling and optimistic-concurrency behavior stay centralized in existing controllers.
- Later Doctor/Nurse/Governance phases can restyle their content without reusing Reception-only markup.
