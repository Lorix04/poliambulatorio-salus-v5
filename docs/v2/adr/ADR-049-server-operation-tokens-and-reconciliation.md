# ADR-049 — Server-issued operation tokens and reconciliation for Doctor creates

Status: **Accepted as technical direction (C05.2-final, 2026-12-12)**, implementation in migration 0027
(`20261212_0027_c052f_operation_tokens.py`), `app/v2/shared/operation_tokens.py`, `app/v2/shared/idempotency.py`.
Closes the technical part of EXT-C051-01 and EXT-C052-02. The user rejected a `sessionStorage`
solution. No RBAC change: no new permission code, role or capability.
**Rev2 (C06, 2026-12-12, user decision PD-01 «A + Nurse»)**: atomic issuance per account, operation and target
(409 `OPERATION_PENDING`) and Nurse vital-sign tokens; see «Rev2» below. No new migration.

## Context
- C05.1 (FE-50) gave the seven Doctor creates an optional client `Idempotency-Key`. The key lived in page memory only, so it was lost on
  reload, tab close, browser restart or re-authentication. A retry after a lost response could then create a duplicate
  clinical record (EXT-C051-01).
- EXT-C052-02: several pending operations, an account switch and back. Associating an outcome by «same payload» is not
  acceptable: two identical measurements can both be intentional.
- Constraint: no clinical data, passwords or credentials in `localStorage` or other persistent browser storage; a token
  alone must never grant access to clinical information.

## Decision
### 1. Token
- `POST /api/v2/operations` issues a token for ONE logical create. The token is bound to `user`, `organization`,
  `operation` and `target`. The response returns `operation_id` (public handle) and `key` (`op_` +
  `secrets.token_urlsafe(32)`). The server stores only the SHA-256 digest of the key; the key is shown once.
- Operations (closed list, `Literal`): `clinical.participant.assign`, `clinical.observation.create`,
  `clinical.allergy.create`, `clinical.problem.create`, `clinical.medication.create`, `report.create` (target
  `Encounter`), `document.upload` (target `ReportVersion` or `Encounter`, the two target types of the single upload endpoint
  `POST /api/v2/documents`). A known
  operation with a target type it does not accept: 422 `REASON_NOT_ALLOWED`; an unknown operation or target type,
  or any extra field in the body: 422 `VALIDATION_ERROR` (closed body, C05.2-final review OT-04/OT-05).
- Issuance: active role DOCTOR (every operation) or, since Rev2, NURSE (`clinical.observation.create` only), and the
  operation's own existing permission (otherwise 403). Issuance deliberately does
  NOT check the target, so it is no existence oracle. The binding is enforced at execution, where the normal
  authorization of the write runs, and a result is shown only while its target is visible (§3).
- Lifecycle: `ISSUED → CONSUMED`, which happens in the SAME transaction as the clinical row and its audit event, or
  `ISSUED → CANCELLED`. Both are final. The trigger `operation_token_transition_guard` keeps the binding immutable and
  makes `acknowledged_at` final.
- Expiry contract: `usable_until` = issue + **12 h**. After that an unused token never executes: 409 `OPERATION_EXPIRED`.
  `retain_until` = issue + **30 days**; after it, rows are purged by an owner job, planned for **C08** (written
  in C08 and C08.1, not scheduled: see the status notes below). A purged or unknown `op_` key is 409 `OPERATION_UNKNOWN`, never a first execution.

### 2. Write path
- A key with the `op_` prefix is always resolved through the table. The token row of THIS user is locked with
  `FOR UPDATE`, which serializes two tabs or a late retry. The server answers by token state:
  - unknown, other user or purged: `OPERATION_UNKNOWN`;
  - other organization, operation, target or payload fingerprint: `IDEMPOTENCY_CONFLICT`;
  - cancelled: `OPERATION_CANCELLED`;
  - expired: `OPERATION_EXPIRED`;
  - consumed with the same fingerprint: idempotent replay (`Idempotency-Replayed: true`).
- Authorization is re-checked on every write and replay. A token alone gives no access.
- Legacy client keys (booking) are unchanged. Since Rev2 the Nurse vital-sign editor uses operation tokens (one per
  recorded parameter); a Nurse write without a key is still accepted by the server (keys stay optional on this endpoint).

### 3. Reconciliation (read-only)
- `GET /api/v2/operations?target_public_id=` lists this account's unsettled tokens on a target.
  `GET /api/v2/operations/{id}` reads one. Status values:
  - `NOT_EXECUTED`: issued, unused, still usable.
  - `IN_PROGRESS`: a write holds the row lock; checked with `FOR KEY SHARE SKIP LOCKED`.
  - `COMPLETED`: the result reference (type and public id of the record the caller's own write produced) is given
    only while the **target** of the token (the Encounter, or the ReportVersion for an upload) is still visible to
    the caller. The visibility of the result itself is not re-checked (C05.2-final review OT-02): the reference is an
    opaque id, carries no clinical content and opens nothing; every read of the result goes through its own
    authorization.
  - `NOT_RECONCILABLE`: consumed, but the target is no longer visible, for example after a care-relationship
    revocation.
  - `EXPIRED`.
  - `CANCELLED`.
- «Rejected» is not persisted: a write refused by validation leaves the token `NOT_EXECUTED`. This is documented.
- A status read from the SAME session as an in-flight write waits for that write's session-row lock and then returns
  the final outcome.
- These reads never write clinical data, change no token state and add no audit event.
- `POST …/cancel` (only `ISSUED`, otherwise 409) and `POST …/acknowledge` (only once settled) are state changes on the
  token only.

### 4. Frontend (`createServerOperation`, `doctor-logic.mjs`)
Before every create the page lists the pending tokens of the same operation and target, then:
- `COMPLETED`: no write. «Un invio precedente … risulta già registrato (ore HH:MM)». A new value needs the explicit
  action «Registra come nuovo valore», which acknowledges the earlier token and issues a new one. This is how an
  intentional identical new measurement is told apart from a retry.
- `IN_PROGRESS`: no write; wait.
- `NOT_RECONCILABLE`: no write until «Ho controllato lo storico».
- `NOT_EXECUTED`: cancel on the server, so a late copy can never write; then issue a new token.
- Success: acknowledge.
The key is kept in memory only. Nothing is stored in the browser and nothing is associated by payload. The recovery
state lives on the server, so it survives a 401 followed by re-authentication, a reload, a tab close and a browser
restart. It is per account: after an account switch, the other account's tokens are invisible (`OPERATION_UNKNOWN`).

## Consequences
- New table and runtime column grants. Runtime role: SELECT, INSERT, and UPDATE on the state columns only. This is a
  database privilege change, not an RBAC change.
- New public endpoints `/api/v2/operations*` and three error codes (`docs/v2/error-catalog.md`).
- Reception can reuse this pattern later; that is a separate phase and is not done here (Nurse: Rev2).
- The C08 purge job is still to be built (superseded: see the status notes C08 and C08.1 below). Until then, rows older than `retain_until` stay in place: an unused token is
  already refused by `usable_until`, but a CONSUMED token keeps replaying its (re-authorized) result until it is purged;
  `retain_until` is not enforced at execution (C05.2-final independent review N2, kept for C08 with OT-01).
- Tests: `tests_v2/test_c052f_operation_tokens.py` (API under the runtime role, all seven operations),
  `tests_v2/frontend_c052f_server_operations.test.mjs`, browser contracts `C052F.OPS_*` and `C052.NURSE_IDEM`.

## Rev2 (C06, 2026-12-12) — atomic issuance and Nurse vital signs
Decision of the user (PD-01, option A + Nurse). Closes EXT-C052F-01 (two tabs of the same account both read an empty
pending list, both obtained a token, both writes committed: reproduced in C06 evidence B03, test G3).

### R1. Atomic issuance
- `issue()` takes `pg_advisory_xact_lock(k)` in its transaction, where `k` is the first 8 bytes of
  SHA-256(`operation-issue|organization|user|operation|target_type|target_public_id`) (`issue_lock_key`). The lock is
  held by PostgreSQL, so issuers in different application processes are serialized as well; it is released at commit
  or rollback.
- Under the lock, an **unsettled** token of the same user, organization, operation and target refuses the issue with
  **409 `OPERATION_PENDING`**, `details.operation_ids` = the opaque ids of those tokens (no clinical data, no key).
  Unsettled: `ISSUED` and still usable, or `CONSUMED` and not acknowledged, within `retain_until`. Cancelled, expired
  (unused past `usable_until`) and acknowledged tokens never block.
- No token row is locked by issuance: an issue never waits for an in-flight write (the write holds its token row lock,
  not the advisory lock), so there is no lock-order cycle with the write path (test: issue during a paused write).
- Other users, other organizations and other operations or targets are independent (different lock key, different
  filter). Two intended identical measurements stay possible: complete and acknowledge the first, then issue again.
- Hash collisions of the 64-bit key can only serialize two unrelated issuers briefly; they never refuse one (the
  refusal is decided by the row filter, not by the lock).

### R2. Client behaviour on `OPERATION_PENDING`
- `createServerOperation.prepare()` never issues another token and never cancels anything in reaction to this refusal.
  It re-reads the pending list and reports it: `IN_PROGRESS`, `NOT_RECONCILABLE` and `COMPLETED` as in §4, otherwise
  the new outcome `pending-elsewhere` («Un altro invio dello stesso tipo su questo accesso è stato avviato, forse in
  un’altra scheda … Nessun nuovo dato è stato inviato»). The user checks the history and resubmits explicitly; that
  explicit resubmission follows §4 (a still unused token of the other tab is cancelled, so its late copy cannot write).
- `settle()` returns a promise (true once acknowledged), so callers that write several values in sequence can wait
  for the acknowledgement before asking the next token.

### R3. Nurse: one token per recorded parameter
- NURSE may obtain a token for `clinical.observation.create` only (`ROLE_OPERATIONS`); any other operation, including
  `clinical.allergy.create` which shares the `observation.create` permission, is 403. No permission code is added.
- Issuance stays target-blind (no existence oracle). An unassigned Nurse can obtain a token but can never write with
  it: the write runs the normal Nurse authorization (active participation and, since C06-AUTH-01, a valid care
  relationship of the responsible Doctor) and answers the masked 404; a token issued before a revocation cannot write
  after it, and its replay is refused as well (status `NOT_RECONCILABLE` once the target is no longer visible).
- The vital-sign editor sends the readings one at a time: token → write → acknowledged. Each reading gets its own
  outcome on screen: *salvata*, *non salvata, rifiutata dal server*, *esito incerto, potrebbe essere stata salvata*,
  *non inviata*. The batch stops at the first reading that is not saved. A saved reading is cleared from the form, so a
  resubmission never sends it again; an uncertain one blocks saving until the readings are re-read; nothing is resent
  automatically. If the acknowledgement of a reading saved by this same batch is lost, the next reading acknowledges
  exactly that operation id (and only ids this batch saved) before asking its token.

### R4. Limits (unchanged, documented)
- Retention: once a token is purged (C08, OT-01; not implemented at Rev2, see the status notes below), its outcome is no longer verifiable
  («esito non più verificabile»); until then `retain_until` is not enforced at execution (N2).
- Tests: `tests_v2/test_c06_operation_tokens_rev2.py`, `tests_v2/test_c06_ext_c052f01_concurrent_issue.py` (G3 now
  asserts the closed behaviour), adapted `tests_v2/test_c052f_operation_tokens.py` and
  `tests_v2/test_c052f_operation_token_guards.py` (setups only; every original assertion kept),
  `tests_v2/frontend_c06_operation_pending.test.mjs`, browser contracts `C06.N02_*`.

## Status note — C08 (OT-01)

- The retention process exists: `app/v2/operations/retention.py`, run by the schema owner, dry run by default, tested only on
  isolated databases. On the shared QA database only the dry run has been executed, never a deletion; nothing schedules it.
- A per-user issue limit exists, off by default. The thresholds are a product decision (C08-Q1; QA values below).
- `retain_until` is still not enforced at execution: until a run removes the row, a CONSUMED token replays its re-authorized result.
- C08.1: initial QA thresholds approved and configured for the QA stack only (50 usable tokens, 300 issues in one hour, per user).
  They stop new issues only; execution, replay, status, acknowledgement and cancellation are never limited. Usability (12 h), retention
  (30 days) and the absence of automatic resend are unchanged.
- C08.1: the daily run (03:30 Europe/Rome) is prepared and proven on isolated databases (`retention_job.py`, `compose.retention.yml`):
  it is not scheduled and has deleted nothing on the shared QA database. Production thresholds and the delivery of the notices are open.
- OT-01 stays open until the thresholds are decided and the first scheduled run is authorized.
