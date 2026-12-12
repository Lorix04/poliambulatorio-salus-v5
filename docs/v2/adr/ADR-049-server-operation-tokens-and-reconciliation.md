# ADR-049 — Server-issued operation tokens and reconciliation for Doctor creates

Status: **Accepted as technical direction (C05.2-final, 2026-12-12)**, implementation in migration 0027
(`20261212_0027_c052f_operation_tokens.py`), `app/v2/shared/operation_tokens.py`, `app/v2/shared/idempotency.py`.
Closes the technical part of EXT-C051-01 and EXT-C052-02. The user rejected a `sessionStorage`
solution. No RBAC change: no new permission code, role or capability.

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
- Issuance: active role DOCTOR and the operation's own existing permission (otherwise 403). Issuance deliberately does
  NOT check the target, so it is no existence oracle. The binding is enforced at execution, where the normal
  authorization of the write runs, and a result is shown only while its target is visible (§3).
- Lifecycle: `ISSUED → CONSUMED`, which happens in the SAME transaction as the clinical row and its audit event, or
  `ISSUED → CANCELLED`. Both are final. The trigger `operation_token_transition_guard` keeps the binding immutable and
  makes `acknowledged_at` final.
- Expiry contract: `usable_until` = issue + **12 h**. After that an unused token never executes: 409 `OPERATION_EXPIRED`.
  `retain_until` = issue + **30 days**; after it, rows are purged by an owner job, planned for **C08** and not yet
  implemented. A purged or unknown `op_` key is 409 `OPERATION_UNKNOWN`, never a first execution.

### 2. Write path
- A key with the `op_` prefix is always resolved through the table. The token row of THIS user is locked with
  `FOR UPDATE`, which serializes two tabs or a late retry. The server answers by token state:
  - unknown, other user or purged: `OPERATION_UNKNOWN`;
  - other organization, operation, target or payload fingerprint: `IDEMPOTENCY_CONFLICT`;
  - cancelled: `OPERATION_CANCELLED`;
  - expired: `OPERATION_EXPIRED`;
  - consumed with the same fingerprint: idempotent replay (`Idempotency-Replayed: true`).
- Authorization is re-checked on every write and replay. A token alone gives no access.
- Legacy client keys (booking, Nurse) are unchanged.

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
- Nurse and Reception can reuse this pattern later; that is a separate phase and is not done here.
- The C08 purge job is still to be built. Until then, rows older than `retain_until` stay in place: an unused token is
  already refused by `usable_until`, but a CONSUMED token keeps replaying its (re-authorized) result until it is purged;
  `retain_until` is not enforced at execution (C05.2-final independent review N2, kept for C08 with OT-01).
- Tests: `tests_v2/test_c052f_operation_tokens.py` (API under the runtime role, all seven operations),
  `tests_v2/frontend_c052f_server_operations.test.mjs`, browser contracts `C052F.OPS_*` and `C052.NURSE_IDEM`.
