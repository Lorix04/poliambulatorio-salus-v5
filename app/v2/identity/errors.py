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


class BookingWindowClosedError(IdentityError):
    code = "BOOKING_WINDOW_CLOSED"
    status_code = 409


class QualificationNotValidError(IdentityError):
    code = "QUALIFICATION_NOT_VALID"
    status_code = 409


PUBLIC_MESSAGES = {
    "UNAUTHENTICATED": "Authentication failed",
    "INVALID_CSRF": "Request verification failed",
    "INVALID_ORIGIN": "Request origin is not allowed",
    "SESSION_EXPIRED": "The session has expired",
    "SESSION_REVOKED": "The session is no longer active",
    "RATE_LIMITED": "Too many attempts; try again later",
    "INVALID_OR_EXPIRED_TOKEN": "The token is invalid or expired",
    "INVALID_STATE_TRANSITION": "The requested state transition is not allowed",
    "DOCUMENT_SOURCE_INVALIDATED": "The document belongs to an invalidated report; open it as an acknowledged historical consultation",
    "CARE_LOCATION_REQUIRED": "Select an authorized location for the care relationship",
    "FORBIDDEN": "The requested operation is not allowed",
    "RESOURCE_NOT_FOUND": "The requested resource was not found",
    "PRECONDITION_REQUIRED": "A current resource version is required",
    "PRECONDITION_FAILED": "The supplied resource version does not match",
    "SLOT_ALREADY_BOOKED": "The selected slot is no longer available",
    "IDEMPOTENCY_CONFLICT": "The idempotency key was used for a different request",
    "IDEMPOTENCY_REQUEST_IN_PROGRESS": "The request with this idempotency key is still in progress",
    "BOOKING_WINDOW_CLOSED": "The booking change window is closed",
    "QUALIFICATION_NOT_VALID": "The practitioner is not eligible for this service",
}
