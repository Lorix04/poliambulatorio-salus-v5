# Changelog

## v2.0.0-rc2 — candidate, not tagged

- Replaced user role selection/switching with one administrator-assigned current
  role, preserving assignment history and server-side authorization.
- Added distinct Patient, Staff, and Administration entry contexts and the
  complete Salus redesign across Reception, Patient, clinical, audit,
  governance, and Administration workspaces.
- Closed responsive, accessibility, clinical-safety, migration, performance,
  supply-chain, backup/restore, and fresh-clone self-audit gates in F33.
- Kept Administration free of clinical content and preserved V1 artifacts.
- F38 authenticated Global Shell: unified Patient/Staff/Administration headers, navigation, account disclosure, notifications drawer, footer and compact navigation without adding role switching or unsupported account actions.
- F39 Patient Portal: aligned Home, appointments/detail, own-patient booking/confirmation, reports/detail, profile and privacy content to CURRENT mockups while preserving existing scheduling, report, profile and privacy contracts.
- F39 visual fidelity follow-up: rebuilt the Patient Portal page compositions against the nine CURRENT references, added deterministic before/after comparison evidence, and kept unsupported or contract-breaking mockup affordances out of production.
- F40 Reception: aligned dashboard/agenda, patient administration, four-step assisted booking, appointment/check-in and notifications to the CURRENT Reception references, with 320–412 px responsive validation and no new backend capability or clinical exposure.
- F37 visual follow-up: Patient Login landscape now reaches the left and bottom edges of the story panel.
- Corrected the F37 Password Reset state flow: the reset form is centered on its own, and after a successful reset it is replaced by a centered “Password aggiornata” confirmation card.
- Centered the F37 Password Reset success icon, title, and subtitle while keeping the success note and login CTA full-width.
- Independent final release review, merge, tag, and publication remain pending.

## v2.0.0-rc1 — proposed, not tagged

- Completed the V2 Core modular-monolith implementation through phases 0–28.
- Added PostgreSQL/Alembic platform, Identity and authorization, organization,
  scheduling, appointments, clinical records, reports/documents, audit/outbox,
  notifications, privacy, lifecycle, operations, migration, deployment,
  observability, demo data and CI/release evidence.
- Closed final Core validation, performance, accessibility, UAT and fresh-clone
  gates. The release-candidate tag remains subject to explicit authorization.
- Preserved the V1 application, SQLite data, backup and `seed.py` unchanged.

## v2.0.0 — planned

Final release remains gated by release-candidate review and explicit approval.

## v1.0.0

Stable V1 baseline preserved at the existing `v1.0.0` tag.
