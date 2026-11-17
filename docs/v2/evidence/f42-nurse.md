# F42 — Nurse evidence

**Status:** IMPLEMENTED — 2026-09-22
**Mockup CURRENT:** `05_Nurse/01_Attivita_Oggi.png`

## Scope

F42 replaces the generic Nurse clinical presentation with a dedicated assigned-activity workspace while preserving the F38 Staff shell and existing clinical authorization contracts.

Runtime surfaces:

- `/app/nurse/today` — Attività di oggi, assigned/in-progress/completed work, next activity and role-scope notice;
- `/app/nurse/encounters/:id` — assigned activity detail with patient-safety context;
- `VITAL_SIGNS` — catalog-backed vital-sign entry using the existing Observation API;
- `CLINICAL_RECORD` — read-only support-activity composition without report writes.

## Visual protocol

The user-required protocol was applied before finalizing F42:

1. capture F41 Nurse **BEFORE**;
2. inspect the supplied CURRENT mockup;
3. implement the Nurse-specific layout;
4. capture **AFTER HQ** in the same Chromium environment;
5. compare CURRENT / BEFORE / AFTER;
6. probe responsive widths 320, 360, 390 and 412 CSS px.

The supplied board is composite: its upper area represents the daily worklist and its lower area represents the activity-detail state. Evidence therefore stores both runtime routes separately while retaining the original mockup unchanged.

Folders:

- `evidence/f42-nurse/before/`
- `evidence/f42-nurse/mockup/`
- `evidence/f42-nurse/after-hq/`
- `evidence/f42-nurse/after-mobile-390/`
- `evidence/f42-nurse/compare-hq/`
- `evidence/f42-nurse/logs/`

## Contract/safety notes

- Worklist scope is the existing Nurse EncounterParticipant projection; no new Task resource exists.
- No report create/update/finalize/amend capability is added.
- Observation controls are enabled only when an existing clinical catalog code can be resolved.
- Viewing a PLANNED activity has no mutation side effect; start remains explicit.
- Mockup-only data are not invented.

## Responsive result

Chromium probes show `scrollWidth == clientWidth` on both F42 runtime surfaces at 320, 360, 390 and 412 CSS px. Detailed metrics are stored in `logs/responsive.json`.

## Verification

Fresh frontend gates and syntax logs are stored under `logs/`. See ADR-030 for the composition decision.

### Fresh gates

- `node --test tests_v2/*.test.mjs` → **126/126 PASS**.
- `node --test tests/*.test.js` → **112/112 PASS**.
- `node --check frontend/v2/js/*.mjs` → **PASS** for the complete V2 module set.
- Targeted backend collection (`tests_v2/test_encounters.py`, `tests_v2/test_clinical_record.py`) is blocked in this runtime before test execution because `pwdlib` is not installed (`ModuleNotFoundError`). F42 does not modify backend Python files; the collection failure is preserved verbatim in `logs/backend-clinical-tests.txt` rather than being reported as a pass.
