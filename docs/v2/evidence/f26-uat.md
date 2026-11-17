# FASE 26 — Core UAT evidence

Date: 2026-09-15/16. Branch: `feat/v2-23-28-validation-release`.
Baseline checkpoint before F26: `1cc8f9a053b54189ec091bd92a2d081f0860c375`.
Environment: isolated Docker project `salus-f26`, PostgreSQL 17.11 database
`salus_demo`, deterministic F20 seed `20260915`, synthetic reference time
`2026-09-08T09:30:00Z`, frontend `http://127.0.0.1:8088`.

No real patient data was used. The four journeys were executed as structured,
agent-assisted acceptance because human participants were not realistically
available during this gate. Human completion time, assistance-request and
qualitative-feedback metrics are therefore recorded as *not collected* rather
than invented. API/browser steps completed without operator workaround after
the defects below were fixed.

## Journey results

| Journey | Requirement/checklist | Preconditions and steps | Expected and actual | Result |
| --- | --- | --- | --- | --- |
| Patient | UAT-01, UAT-03, UAT-04, UAT-10, UAT-11; IDN-029, REP-005 | Activate the invited second synthetic Patient; log in through the real browser; verify own profile/binding; search availability; book and cancel; read own notification/report/document; probe another Patient's report/document. | Own profile, appointment mutation and notification/report surfaces succeeded; successful cancel displayed `Visita annullata.` without a JavaScript false error. Patient A received only its own report and cross-Patient report/document probes returned masked 404. | PASS |
| Reception | UAT-05, UAT-06; AUTH-003, APP-006, SCHED-005 | Real Reception session and CSRF; search/select Patient; issue portal invitation; search availability; book with backend room allocation; check in one appointment; mark an eligible appointment no-show; attempt clinical report read. | Patient/invitation and administrative transitions succeeded; room was allocated by backend; check-in created an Encounter; no-show succeeded; clinical body access returned 403. | PASS |
| Doctor | UAT-07, UAT-09, UAT-10, UAT-11; CLIN-007, REP-001..005, PRIV-004 | Real Doctor session/browser; open PRE_VISIT and FOLLOW_UP/ACTIVE_CARE Patients; start and complete assigned Encounter; create/finalize/amend Report; upload and download an authorized synthetic PNG document. | PRE_VISIT returned only minimal demographics and alerts (zero observations/medications/problems); fuller relationship returned the dossier; Encounter reached COMPLETED; Report preserved FINAL v1 and AMENDED v2 with provenance; document upload/download returned 201/200 and appeared under version 2. | PASS |
| SysAdmin | UAT-14; AUTH-001..003, IDN-008 | Real SysAdmin session; list Users/Roles; invite a Reception account; activate it; assign Auditor role; create then revoke its sessions; probe dossier/report/document; inspect rendered browser capabilities. | Account invite/activation and role/session governance succeeded; revoked session returned 401. StaffMember/Practitioner master remained forbidden; dossier/report/document returned 403; browser exposed audit/notifications but no clinical workspace. | PASS |

Unresolved Severity 1: **0**. Unresolved Severity 2: **0**. Browser console
errors/warnings on the final SysAdmin surface: **0**. Human usability metrics:
not collected; this evidence does not claim a 3–5 participant moderated study.

## Findings corrected during UAT

1. Demo container lacked a private IdentityDelivery path. The image and Compose
   now create/mount a web-only private volume; deployment regression enforces it.
2. Standalone SysAdmin bootstrap did not import the Organization/Patient model
   registry required by referenced foreign keys. The CLI now loads both model
   modules and a subprocess regression proves standalone metadata completeness.
3. The deterministic Report/Notification belonged to a different Patient than
   the linked Patient user. F20 now aligns PatientAccountLink, Report Patient and
   Notification recipient, with an aggregate regression.
4. Async submit handlers reused `event.currentTarget` after `await`, producing a
   false UI error after a successful mutation. Each handler captures its form
   before awaiting; a static deployment regression and the real cancel journey
   prove the corrected behavior.
5. PRE_VISIT was underexposed as masked 404. The dossier projection now permits
   minimal demographics and alerts while explicitly suppressing observations,
   medications and problems; the relationship and unknown-Patient masks remain.
6. SysAdmin could govern roles/sessions but could not issue the canonical staff
   account invitation. Only that endpoint now accepts `identity.user.manage` in
   addition to `staff.manage`; StaffMember/Practitioner master endpoints remain
   denied and the regression proves both sides of the boundary.

## Regression evidence

- F26 focused backend/authorization/field-policy suite: `115 passed`.
- Frontend V2 Node suite: `25 passed`.
- Targeted PRE_VISIT and SysAdmin boundary tests: PASS.
- Real browser sessions: Patient, Reception, Doctor and SysAdmin; final console
  warning/error list empty.
- V1 SQLite, backup and `seed.py` SHA-256 values remained canonical.

## Verdict

FASE 26 PASS. No BLOCKER or MAJOR finding remains in the four Core journeys.
