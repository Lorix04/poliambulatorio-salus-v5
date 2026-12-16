"""Stable Identity errors mapped to the V2 public error envelope."""

from __future__ import annotations


class IdentityError(RuntimeError):
    code = "INVALID_STATE_TRANSITION"
    status_code = 409


class UnauthenticatedError(IdentityError):
    code = "UNAUTHENTICATED"
    status_code = 401


class InvalidCsrfError(IdentityError):
    code = "INVALID_CSRF"
    status_code = 403


class InvalidOriginError(IdentityError):
    code = "INVALID_ORIGIN"
    status_code = 403


class SessionExpiredError(IdentityError):
    code = "SESSION_EXPIRED"
    status_code = 401


class SessionRevokedError(IdentityError):
    code = "SESSION_REVOKED"
    status_code = 401


class MfaRequiredError(IdentityError):
    """C02 / ADR-042 D4: the session has verified the password only; the required second factor is pending."""

    code = "MFA_REQUIRED"
    status_code = 401


class MfaCodeInvalidError(IdentityError):
    """C02: the submitted second-factor code (TOTP or recovery code) was not accepted."""

    code = "MFA_CODE_INVALID"
    status_code = 401


class MfaLastFactorError(IdentityError):
    """C02: a staff account cannot remove its last active second factor (MFA is mandatory for staff roles)."""

    code = "MFA_LAST_FACTOR"
    status_code = 409


class ReauthenticationRequiredError(IdentityError):
    """C02 / ADR-042 D8: changing second factors needs an authentication completed within the last few minutes."""

    code = "REAUTHENTICATION_REQUIRED"
    status_code = 403


class CurrentPasswordInvalidError(IdentityError):
    """C04.1 F09: the current password supplied to the own password change is wrong (counted in a per-account budget)."""

    code = "CURRENT_PASSWORD_INVALID"
    status_code = 422


class PortalAccessUnavailableError(IdentityError):
    """C04.1 F34 (ADR-003, IDN-INV-01): verified credentials of a PATIENT account without an ACTIVE portal link.
    Raised only after the password (and the second factor, when the account has one) is verified: no enumeration."""

    code = "PORTAL_ACCESS_UNAVAILABLE"
    status_code = 403


class RateLimitedError(IdentityError):
    code = "RATE_LIMITED"
    status_code = 429


class InvalidTokenError(IdentityError):
    code = "INVALID_OR_EXPIRED_TOKEN"
    status_code = 400


class InvalidStateError(IdentityError):
    code = "INVALID_STATE_TRANSITION"
    status_code = 409


class DocumentSourceInvalidatedError(IdentityError):
    """Lotto 2 / MB-15: an attachment of an ENTERED_IN_ERROR report needs an acknowledged historical consultation."""
    code = "DOCUMENT_SOURCE_INVALIDATED"
    status_code = 409


class CareLocationRequiredError(IdentityError):
    code = "CARE_LOCATION_REQUIRED"
    status_code = 422


class RescheduleReasonRequiredError(IdentityError):
    """C03.1 F15: after its start time a BOOKED visit is moved only with a dedicated reason from a closed list."""
    code = "RESCHEDULE_REASON_REQUIRED"
    status_code = 422


class ReasonNotAllowedError(IdentityError):
    """C04.1 F08: a Patient change carries a controlled reason only (PATIENT_REQUEST)."""
    code = "REASON_NOT_ALLOWED"
    status_code = 422


class CatalogValidationError(IdentityError):
    """C05.2 ADR-048 §6 / D-15: a write refused by the organization's controlled catalog (INACTIVE definition or report
    type, value type or unit not allowed by an ACTIVE definition)."""
    code = "VALIDATION_ERROR"
    status_code = 422


class ForbiddenError(IdentityError):
    code = "FORBIDDEN"
    status_code = 403


class ResourceNotFoundError(IdentityError):
    code = "RESOURCE_NOT_FOUND"
    status_code = 404


class PreconditionRequiredError(IdentityError):
    code = "PRECONDITION_REQUIRED"
    status_code = 428


class PreconditionFailedError(IdentityError):
    code = "PRECONDITION_FAILED"
    status_code = 412


class SlotAlreadyBookedError(IdentityError):
    code = "SLOT_ALREADY_BOOKED"
    status_code = 409


class IdempotencyConflictError(IdentityError):
    code = "IDEMPOTENCY_CONFLICT"
    status_code = 409


class IdempotencyInProgressError(IdentityError):
    code = "IDEMPOTENCY_REQUEST_IN_PROGRESS"
    status_code = 409


class OperationUnknownError(IdentityError):
    """C05.2-final EXT-C051-01: an ``op_`` key that is not a live token of this caller (forged, another user's, purged)."""
    code = "OPERATION_UNKNOWN"
    status_code = 409


class OperationExpiredError(IdentityError):
    """C05.2-final EXT-C051-01: an unused operation token past its usable window (never a new write)."""
    code = "OPERATION_EXPIRED"
    status_code = 409


class OperationCancelledError(IdentityError):
    """C05.2-final EXT-C051-01: a cancelled operation token (a late in-flight request never writes)."""
    code = "OPERATION_CANCELLED"
    status_code = 409


class OperationPendingError(IdentityError):
    """C06 ADR-049 Rev2: this caller already has an unsettled token for the same operation and target (issued and still
    usable, or consumed and not acknowledged). Only the opaque operation ids are returned; the client reconciles them."""
    code = "OPERATION_PENDING"
    status_code = 409

    def __init__(self, operation_ids: list[str]) -> None:
        super().__init__(self.code)
        self.public_details = {"operation_ids": operation_ids}


class BookingWindowClosedError(IdentityError):
    code = "BOOKING_WINDOW_CLOSED"
    status_code = 409


class QualificationNotValidError(IdentityError):
    code = "QUALIFICATION_NOT_VALID"
    status_code = 409


class CareRelationshipConflictError(IdentityError):
    """C07 DEC-C07-15: an effective MANUAL LONGITUDINAL relationship for the same patient, practitioner and site already
    overlaps the requested interval. No identifier of the existing row is disclosed."""
    code = "CARE_RELATIONSHIP_CONFLICT"
    status_code = 409


class AvailabilityRuleConflictsChangedError(IdentityError):
    """C07 DEC-C07-05: the number of future appointments left uncovered changed since the preview; look again."""
    code = "AVAILABILITY_RULE_CONFLICTS_CHANGED"
    status_code = 409


class AvailabilityRuleOverlapError(IdentityError):
    """C07 RV03-05: a new template overlaps an ACTIVE template of the same practitioner, site and weekday."""
    code = "AVAILABILITY_RULE_OVERLAP"
    status_code = 409


class LifecycleImpactChangedError(IdentityError):
    """R01-C (EXT-C07-06): the activities a deactivation leaves behind are no longer the ones the operator confirmed (more,
    fewer, or the professional link of the staff member changed). Nothing was changed; read the impact and confirm again."""
    code = "LIFECYCLE_IMPACT_CHANGED"
    status_code = 409


class LockWaitTimeoutError(IdentityError):
    """R01 closure Q05: a bounded write waited too long for a lock held by another operation; its transaction was rolled back
    before this answer (app/v2/shared/lock_wait.py). Nothing was registered; only an explicit new attempt may follow."""
    code = "LOCK_WAIT_TIMEOUT"
    status_code = 409


class LifecycleCountsError(IdentityError):
    """R01-C: the confirmed counts are missing where they are required, or sent to an operation that does not check them."""
    code = "VALIDATION_ERROR"
    status_code = 422


class PrivacyNoticeCurrentChangedError(IdentityError):
    """C07 DEC-C07-16: the notice in force is no longer the one the operator confirmed; re-read and confirm again."""
    code = "PRIVACY_NOTICE_CURRENT_CHANGED"
    status_code = 409


class CareRelationshipIntervalError(IdentityError):
    """C07 DEC-C07-03: a new manual relationship must end after the server's current time."""
    code = "VALIDATION_ERROR"
    status_code = 422


class CareRelationshipStartError(IdentityError):
    """C07 final closure: a SCHEDULED start must be strictly later than the server clock read inside the creation
    transaction (no backdating, no tolerance, never turned into an immediate activation)."""
    code = "VALIDATION_ERROR"
    status_code = 422


PUBLIC_MESSAGES = {
    "UNAUTHENTICATED": "Authentication failed",
    "INVALID_CSRF": "Request verification failed",
    "INVALID_ORIGIN": "Request origin is not allowed",
    "SESSION_EXPIRED": "The session has expired",
    "SESSION_REVOKED": "The session is no longer active",
    "RATE_LIMITED": "Too many attempts; try again later",
    "CURRENT_PASSWORD_INVALID": "The current password is not correct",
    "PORTAL_ACCESS_UNAVAILABLE": "Patient portal access is not available for this account",
    "MFA_REQUIRED": "Complete the second authentication factor to continue",
    "MFA_CODE_INVALID": "The verification code is not valid",
    "MFA_LAST_FACTOR": "The last second factor of a staff account cannot be removed",
    "REAUTHENTICATION_REQUIRED": "Sign in again to change the second authentication factors",
    "INVALID_OR_EXPIRED_TOKEN": "The token is invalid or expired",
    "INVALID_STATE_TRANSITION": "The requested state transition is not allowed",
    "DOCUMENT_SOURCE_INVALIDATED": "The document belongs to an invalidated report; open it as an acknowledged historical consultation",
    "CARE_LOCATION_REQUIRED": "Select an authorized location for the care relationship",
    "RESCHEDULE_REASON_REQUIRED": "A visit already started can be moved only with a dedicated reason",
    "REASON_NOT_ALLOWED": "The reason is not allowed for this change",
    "FORBIDDEN": "The requested operation is not allowed",
    "RESOURCE_NOT_FOUND": "The requested resource was not found",
    "PRECONDITION_REQUIRED": "A current resource version is required",
    "PRECONDITION_FAILED": "The supplied resource version does not match",
    "SLOT_ALREADY_BOOKED": "The selected slot is no longer available",
    "IDEMPOTENCY_CONFLICT": "The idempotency key was used for a different request",
    "IDEMPOTENCY_REQUEST_IN_PROGRESS": "The request with this idempotency key is still in progress",
    "OPERATION_UNKNOWN": "The operation is not known for this account",
    "OPERATION_EXPIRED": "The operation can no longer be executed",
    "OPERATION_CANCELLED": "The operation was cancelled",
    "OPERATION_PENDING": "An earlier operation of the same kind must be reconciled first",
    "BOOKING_WINDOW_CLOSED": "The booking change window is closed",
    "QUALIFICATION_NOT_VALID": "The practitioner is not eligible for this service",
    # F41 (C07): CatalogValidationError and CareRelationshipIntervalError share the request-validation message.
    "VALIDATION_ERROR": "Request validation failed",
    "CARE_RELATIONSHIP_CONFLICT": "An effective care relationship already covers this period",
    "PRIVACY_NOTICE_CURRENT_CHANGED": "The published notice changed; review it and confirm again",
    "LIFECYCLE_IMPACT_CHANGED": "The affected activities changed; review the impact and confirm again",
    "LOCK_WAIT_TIMEOUT": "Another operation was using the same data; this request registered nothing, try again",
    "AVAILABILITY_RULE_CONFLICTS_CHANGED": "The affected appointments changed; review the impact and confirm again",
    "AVAILABILITY_RULE_OVERLAP": "The schedule overlaps an active schedule of the same practitioner",
}
