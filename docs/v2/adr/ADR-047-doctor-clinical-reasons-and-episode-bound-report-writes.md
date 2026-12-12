# ADR-047 — Closed clinical reasons and episode-bound report writes (C05 Doctor)

Status: accepted for C05 (user decisions D-C05-01, D-C05-02, D-C05-04 of 2026-12-10). Production remains BLOCKED.

## Context
- The Doctor UI offered no correction or invalidation of observations, encounters or reports (FE-42/CS-01, High), although
  the endpoints exist (ADR-037). Their `reason_code` was free text (1–64 characters): text typed by a clinician could carry
  clinical or identifying content into audit metadata, `Encounter.error_reason_code` and observation provenance (SEC-F3).
- Report and document writes checked the care relationship at patient level (`ClinicalReportContext.resolve`): any other
  relationship with the patient (a LONGITUDINAL one, a later visit) reopened report creation, editing, finalization,
  amendment, invalidation and uploads on an old COMPLETED encounter whose FOLLOW_UP had expired (SEC-F1). Observation
  writes were already bound to the encounter. care-relationship-policy.md: after FOLLOW_UP expires the relationship
  "non concede più alcuna capability"; LONGITUDINAL "non abilita report o modifiche senza episodio".

## Decision
1. **Closed reason lists** at the API boundary (422 `VALIDATION_ERROR` otherwise), mirrored by the UI
   (`frontend/v2/js/doctor-logic.mjs`):
   - invalidation of encounter, observation and report: `WRONG_PATIENT`, `WRONG_ENCOUNTER`, `DATA_ENTRY_ERROR`, `DUPLICATE_RECORD`;
   - observation correction: `TRANSCRIPTION_ERROR`, `MEASUREMENT_ERROR`, `UNIT_ERROR`;
   - report amendment: `CLINICAL_CORRECTION`, `ADDENDUM`, `TRANSCRIPTION_ERROR`.
   Rows recorded before C05 keep their historical codes; the UI shows a readable fallback. The Health Manager's
   administrative revocation of a LONGITUDINAL relationship keeps its own administrative code.
2. **Episode-bound report writes.** Every report write (create, draft, finalize, amendment, entered-in-error) and every
   upload to an Encounter or ReportVersion target requires the encounter to be visible through a valid relationship
   bound to that encounter (ACTIVE_CARE, or FOLLOW_UP inside `[completed_at, completed_at + 30 days)`), plus the existing
   responsible-practitioner and credential checks. Otherwise a masked 404. Continuity reads through LONGITUDINAL are
   unchanged. A late correction after the window needs a future governance path (not built).
3. **Confirmations**: finalize and complete are confirmed explicitly; open drafts are reported in the completion dialog
   without blocking it (no new clinical rule).
4. Assertions (allergies, problems, medications) are never created already `ENTERED_IN_ERROR`; their correction contract
   remains deferred (D-C05-03).

## Consequences
- Requests with any other reason code get 422 before authorization; a well-formed request keeps the 403/404 semantics.
- A Doctor who wants to amend a report after the FOLLOW_UP window gets 404 (D-C05-02 accepts this trade-off).
- The observation DTO carries `encounter_public_id`, so the UI acts only on rows recorded in the encounter on screen.

## References
care-relationship-policy.md; state-machines.md (Encounter, Report); ADR-037; ADR-038; C05_PRODUCT_DECISIONS.md;
tests `tests_v2/test_c05_report_episode_scope.py`, `tests_v2/test_c05_doctor_api_contracts.py`,
`tests_v2/frontend_c05_doctor_logic.test.mjs`, `tests_v2/frontend_c05_doctor_contracts.test.mjs`.

## C05.1 addendum (2026-12-11)
- **BR-02, option C (user decision):** when a parameter has no current definitive value, the Doctor keeps the Q-F05
  notice «Nessun valore definitivo corrente» and sees, separately, «Ultimo valore valido — Storico»: the most recent
  FINAL/CORRECTED value of the same parameter that is still current (never invalidated, superseded, preliminary or from an
  invalidated encounter), read only from the dossier the server returned. It is history: never current, never used by
  indicators or calculations. The «Ultimi parametri» summary no longer lists that older value as current (AD-C051-06,
  pending clinical-safety confirmation). No clinical rule is added: the predicate is the one of Q-F05/ADR-037.
- **Lists stay episode-bound:** the staff report list now names patient, author and current version, with the same
  visibility as before (drafts to their author only; no report of another doctor's episode, even with LONGITUDINAL).
- **ARC-15c:** an invalidation that cancels a never-started appointment writes the administrative cancellation trail
  (audit + Patient notification) in the same transaction; no new transition.
- **Idempotency (FE-50):** Doctor clinical creates accept an optional `Idempotency-Key`; a replay is re-authorized, so
  the episode-bound rule applies to replays too.
Tests: `tests_v2/frontend_c051_br02_last_valid.test.mjs`, `tests_v2/test_c051_cs10_report_list.py`,
`tests_v2/test_c051_arc15c_eie_cancellation.py`, `tests_v2/test_c051_clinical_idempotency.py`,
`tests_v2/test_c051_ext03_revocation_races.py`.
