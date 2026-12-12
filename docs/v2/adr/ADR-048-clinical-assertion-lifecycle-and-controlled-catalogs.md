# ADR-048 — Clinical assertion lifecycle (verify, correct, invalidate, resolve) and controlled catalogs

Status: **Accepted as product/architecture direction (user decision C05.2, 2026-12-12); clinical content PENDING
professional validation** (`artifacts/qa-salus-v5-claude-c05_2-20261212/C05_2_CLINICAL_VALIDATION_MATRIX.md`).
Supersedes the «deferred» parts of ADR-037 §7 and ADR-047 §4 (assertion correction contract) for the DOCTOR role only.
CS-02/MB-01 stays **High OPEN** until the matrix is validated by a clinician.
Revision 2 (2026-12-12) adopts the technical reviews RV01 (database/security) and RV02 (clinical-safety, technical —
not a professional validation) recorded in `artifacts/qa-salus-v5-claude-c05_2-20261212/evidence/reviews/`.

## Context
- ADR-037 §7: an allergy known only from an invalidated encounter is shown «Da verificare» and never feeds the confirmed
  alert; no verification API existed. ADR-047: closed reason lists; writes are episode-bound.
- Runtime role: `allergies`, `problems`, `medication_statements` are append-only (INSERT, no UPDATE) — privileges.py.
- User decisions (C05.2): A verify, B correct, C invalidate, D resolve are complementary goals for allergies, problems
  and declared medications; DOCTOR only; no new clinical authority for Nurse, HM, Reception, SysAdmin, Auditor;
  provenance ≠ verification state; original author, verifier, corrector, time, reason and history kept; no automatic
  confirmation of existing rows; invalidated-origin allergies never auto-confirmed; existing alerts must not disappear;
  REFUTED ≠ ENTERED_IN_ERROR; B, C, D have distinct meanings; originals stay in history; integrity, audit and optimistic
  concurrency preserved.

## Decision
### 1. Data model (migration 0026, additive)
- Each assertion table gains `verification_status text NOT NULL DEFAULT 'UNCONFIRMED'`
  CHECK ∈ {UNCONFIRMED, CONFIRMED, REFUTED}: existing rows become UNCONFIRMED (no implicit confirmation, no alert lost:
  §4 keeps valid-origin UNCONFIRMED allergies in the alert).
- `replaces_<kind>_id` → same table, UNIQUE, `CHECK (replaces_<kind>_id <> id)`, composite FK
  `(patient_id, replaces_<kind>_id)` → `(patient_id, id)` (new UNIQUE(patient_id, id)): a replacement always belongs to
  the same patient. Status vocabularies gain `SUPERSEDED` (technical value of a corrected original).
- **Provenance** stays what it is today and is never changed by A–D: recorder, source encounter, its validity and
  `recorded_at`. It is kept distinct from `verification_status`. A source-type vocabulary (patient-reported,
  clinician-assessed, document) is NOT invented here: matrix M11.
- Content columns stay immutable. Runtime privileges: table-level `SELECT, INSERT` unchanged plus a **column-level**
  UPDATE only on lifecycle columns — allergies (`clinical_status`, `verification_status`, `version`), problems
  (`status`, `verification_status`, `version`, `resolved_at`), medication_statements (`status`, `verification_status`,
  `version`, `ended_at`). `privileges.py` gains `RUNTIME_COLUMN_UPDATE_PRIVILEGES` so `apply_runtime_privileges`
  re-grants them after `REVOKE ALL` (restore safety); the catalog test reads `information_schema.column_privileges`.
- Guard trigger `assertion_lifecycle_guard` (BEFORE UPDATE OR DELETE, `SET search_path = pg_catalog, pg_temp`):
  DELETE raises; `to_jsonb(NEW) - lifecycle_keys IS DISTINCT FROM to_jsonb(OLD) - lifecycle_keys` raises;
  `NEW.version = OLD.version + 1`; the (status, verification) edge must be in §3. Error code 23514.
  The assertion tables have no `updated_at` column, so the lifecycle keys above are complete (checked in the
  migration test: an ORM-generated UPDATE touches only granted columns).
- Every lifecycle change has its assessment: a separate `CONSTRAINT TRIGGER ... AFTER UPDATE ... DEFERRABLE INITIALLY
  DEFERRED` checks at commit that an `assertion_assessments` row exists for (target, `target_version = NEW.version`,
  `to_status`, `to_verification`). Deferred because a correction must SUPERSEDE the original before inserting the
  replacement (unique index) while the assessment references the replacement: the service may write the three rows in
  that order and the check still runs on the committed state. UNIQUE (target FK, `target_version`) per kind.
- New append-only table `assertion_assessments` (runtime `SELECT, INSERT`; BEFORE UPDATE OR DELETE raises):
  `assertion_kind`, three nullable FKs `allergy_id`/`problem_id`/`medication_statement_id` with
  `CHECK (num_nonnulls(...) = 1)` and a CHECK tying `assertion_kind` to the populated FK; `acting_encounter_id`
  NOT NULL; `actor_staff_member_id`; `operation` ∈ {VERIFY, CORRECT, ENTER_IN_ERROR, RESOLVE}; `method_code`;
  `reason_code`; `from_status`, `to_status`, `from_verification`, `to_verification`; `target_version`;
  `replacement_*` (same-kind FK); `effective_at`; `recorded_at`. **No free-text note** (ADR-047 SEC-F3).
  All FKs ON DELETE RESTRICT; partial indexes on each target FK and on `acting_encounter_id`.
- `uq_allergies_active_coded_item` is recreated with `AND verification_status <> 'REFUTED'` (create new, drop old,
  same migration).

### 2. Cross-episode assessment (EXT-C051-04)
Every operation is performed **from the acting encounter** in the URL: IN_PROGRESS, managed by the doctor, with
`observation.create` from an ACTIVE_CARE relationship (same `_write_context` rules as other Doctor writes) and
`active_role_code == "DOCTOR"` (no RBAC change, no new permission rows). The target is resolved **through the acting
encounter's patient and organization** (`patient_id = acting.patient_id`); it may come from any encounter of that
patient, including an invalidated one, or have no encounter. The old encounter is never written, locked or reopened;
provenance is never changed. Masking: unknown target, other patient, other organization, revoked/expired relationship
→ the same 404, decided before any 403/409/412. Endpoint:
`POST /api/v2/encounters/{acting}/assertions/{kind}/{id}/{verification|correction|entered-in-error|resolution}`
with `If-Match: "<kind>:<public_id>:<version>"`.

### 3. Operations (transitions; clinical content pending validation — matrix M1–M10)
| op | allowed from (status / verification) | result | required |
|---|---|---|---|
| A VERIFY | ACTIVE / UNCONFIRMED; allergy only when `assertion = PRESENT` | verification CONFIRMED or REFUTED | `method_code` (QA/demo list, M2) |
| B CORRECT | ACTIVE / UNCONFIRMED or CONFIRMED; if `verification_required`, only after A | original SUPERSEDED; new row (same patient, acting encounter, `replaces_*`, UNCONFIRMED) with the corrected content | `reason_code` ∈ {TRANSCRIPTION_ERROR} (M3) |
| C ENTER_IN_ERROR | any except ENTERED_IN_ERROR, SUPERSEDED | ENTERED_IN_ERROR (verification unchanged) | `reason_code` ∈ ADR-047 EIE list |
| D RESOLVE | ACTIVE / UNCONFIRMED or CONFIRMED; if `verification_required`, only after A; allergy only when PRESENT | allergy/problem RESOLVED, medication COMPLETED; problem `resolved_at`, medication `ended_at`, allergy date in the assessment | `effective_at` not in the future and not before onset/start when present (M5) |

Not allowed: anything out of REFUTED except C; anything out of SUPERSEDED or ENTERED_IN_ERROR; A on a non-PRESENT
allergy statement (M9); automatic transitions; any operation by NURSE/HM/RECEPTION/SYSADMIN/AUDITOR. C on a replacement
is allowed (deliberate, reasoned, audited); whether it should restore the original is M3b. Correction payload = the
create payload of the kind (code, assertion/status-independent content, note/dosage, dates).

### 4. Projection (server computes, UI renders)
Each assertion DTO carries `verification_status`, `is_current` (= status ACTIVE and verification ≠ REFUTED) and
`replaces_public_id`. Every server read of «current» assertions (including the Nurse `current_only` view) uses
`is_current`; REFUTED rows are history. Allergy tiers (three, mutually exclusive; ADR-037 §7 preserved):

| tier | condition | banner/label |
|---|---|---|
| to-verify | PRESENT, ACTIVE, UNCONFIRMED, invalidated origin (`verification_required`) | «Da verificare (da accesso invalidato)» warning — never «documentata» |
| documented-unverified | PRESENT, ACTIVE, UNCONFIRMED, valid origin | «Allergia documentata, non verificata» (alert kept) |
| documented-verified | PRESENT, ACTIVE, CONFIRMED (any origin) | «Allergia documentata e verificata» |
| history | REFUTED, RESOLVED, SUPERSEDED, ENTERED_IN_ERROR | no alert; history with state label |

Revision 4 (C05.2 final review RV11 CSR-10, documentation of the implemented M15 rule): the to-verify set also holds
(i) any non-SUPERSEDED PRESENT allergy whose last assessment came from an encounter later invalidated (CONFIRMED,
REFUTED, RESOLVED or ENTERED_IN_ERROR there: kept, flagged, never reverted) and (ii) non-PRESENT statements with an
invalidated origin. Each item states its recorded state and its true causes; the notice asks for an authorized clinical
assessment (VERIFY is offered only on ACTIVE/UNCONFIRMED/PRESENT). Open clinical questions: M3c (an original superseded by a
correction made in an encounter later invalidated leaves the alert), M15 (only the last assessment is checked).

Revision 5 (C05.2-final, M3c/M3b; technical mitigation, clinical rule still OPEN): a correction chain of allergy
statements (X→Y→…, linked by `replaces_public_id`/`superseded_by_public_id`) is shown as «Informazioni sulle allergie da
rivalutare» in the Doctor banner and the Nurse panel («Da rivalutare») when (a) a correction was recorded in an encounter
later invalidated (`source_encounter_invalidated` on a member after the first one, or `assessment_encounter_invalidated` on
a SUPERSEDED member), or (b) the chain head is ENTERED_IN_ERROR. The item lists the statements of the chain oldest
first, joined by «corretta in» (each earlier statement is superseded by the next), states the recorded state of the last
statement («stato registrato dell’ultima voce»: annullata per errore, risolta, esclusa dopo verifica, verificata or non
verificata) and its causes; a statement with assertion other than PRESENT is quoted as «dichiarazione «…»» (RV23
CSF-03/04/06). The UI computes this from fields the server already returns, in
`clinical-projections.mjs` (`allergyChainReview`). Nothing is deleted, restored or confirmed automatically, and no
conclusion is drawn: the notice asks for an authorized clinical assessment. Provenance, recorded state and
verification stay distinct; audit and RBAC are unchanged. Precedence of the overview: confirmed > to-verify >
to-review > none known > unavailable. Whether the original statement should count again as current, and which
wording and alert strength apply, are clinical questions for the professional validation document (M3c, M3b).
Removing the scenario from the demo does not resolve it.

Problems and medications: current list = `is_current`; REFUTED/RESOLVED/COMPLETED/SUPERSEDED/ENTERED_IN_ERROR are
history with their state label; the «Da accesso invalidato» origin label stays as provenance next to the verification
label (it is not removed by CONFIRMED). Wording and whether a to-verify allergy should alert more strongly: M7.

### 5. Concurrency and audit
Lock order: acting encounter, then the ACTIVE rows of `care_relationships` for (patient, responsible practitioner)
FOR SHARE before the capabilities are computed — every revoker takes FOR UPDATE on those rows
(`revoke_for_appointment`, used by encounter invalidation, completion, reschedule and cancellation;
`on_check_in_rectified`; `revoke_longitudinal`; runtime role holds UPDATE on `care_relationships`), and time-based
expiry is evaluated at transaction time, so a revocation and an assessment serialize
even when the revoked episode is not the acting one — then the target FOR UPDATE with `populate_existing`; the target's origin
encounter is never locked. Version is checked after the lock (412). A correction's IntegrityError on the unique index
→ 409 RESOURCE_CONFLICT. No Idempotency-Key: If-Match makes a retry after success a 412; the UI then re-reads and
reports the current state (never «stale» as a failure of an operation already applied). Audit codes:
ASSERTION_VERIFIED, ASSERTION_REFUTED, ASSERTION_CORRECTED, ASSERTION_ENTERED_IN_ERROR, ASSERTION_RESOLVED; a correction also
appends CLINICAL_ASSERTION_CREATED (empty metadata) for the replacement row (revision 4, RV10 AUD01-R1). Revision 3
(implementation): audit metadata stays inside the existing ADR-039 allowlist (`reason_code` only, for B and C); target type
and public id are the audit columns. Kind, operation, method, acting encounter, actor and replacement are recorded in the
append-only `assertion_assessments` row and exposed to authorized staff as the assertion `history` (never free text).

### 6. Controlled catalogs (D-15)
`observation_definitions(organization_id NOT NULL, clinical_code_id, value_type, status)` UNIQUE(organization_id,
clinical_code_id), child `observation_definition_units(definition_id, unit_code)` UNIQUE, and
`report_types(organization_id NOT NULL, code, label, status)` UNIQUE(organization_id, code). Runtime role: SELECT only
(content managed by the owner/seed script; no admin panel). New writes are validated only when an ACTIVE definition
exists for the principal's organization (legacy codes keep the old behaviour; legacy data untouched; no conversion; no
ranges or thresholds). An INACTIVE definition refuses new writes (422 VALIDATION_ERROR). Content is a **QA/demo-only
seed** outside migrations, pending clinical validation (M12). D-15 is not «resolved» by that seed.

## Consequences
- CS-02/MB-01: path implemented, clinical content (methods, reasons, transitions, wording) needs professional validation.
- Nurse: read-only; consumes the same projection (regression-tested); C06 must decide Nurse interactions.
- Downgrade of 0026 refuses (before any DDL) while any assessment row, non-UNCONFIRMED verification, SUPERSEDED status,
  `replaces_*` value, definition, unit or report type exists.

### Revision 3 — implementation review (RV03 DB/security, RV04 clinical safety; agent reviews, not clinical validation)
- INSERT guard (`assertion_insert_guard`): a row is born UNCONFIRMED, version 1, with a creation status; a replacement
  is ACTIVE and may only point at an origin already SUPERSEDED in the same transaction.
- Relationship locks are taken in `id` order (assessment FOR SHARE, `revoke_for_appointment`, `on_check_in_rectified`).
- Residual risk (RV03 F3): the origin encounter status is read without a lock; a concurrent invalidation of the origin
  encounter by another doctor can, within milliseconds, let one B/D operation skip the verification-first gate.
- B never changes allergy polarity (422; clinical question M16). PRESENT without a coded allergen: 422.
- An assessment whose acting encounter is later invalidated is kept, never reverted automatically, and flagged
  (`history[].acting_encounter_invalidated`, `assessment_encounter_invalidated`); the UI shows «Da verificare»
  (clinical question M15). `verification_required` is exposed for every kind.
- Alert-only readers (Nurse with `alerts.read`, task views) receive lifecycle flags but no staff names or history.
