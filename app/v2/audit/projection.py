"""C09 (EXT-C08-03): what a reader of the audit register receives. Applied by the server to consultation and export alike; the
stored events are append-only and are never changed, so a value that must not be shown is replaced here, not in the history."""
from __future__ import annotations

import re
from uuid import UUID

from app.v2.appointments.service import AFTER_START_RESCHEDULE_REASONS, PATIENT_CHANGE_REASONS
from app.v2.clinical.care_relationships import LONGITUDINAL_CREATE_REASONS, LONGITUDINAL_REVOKE_REASONS
from app.v2.clinical.service import ASSERTION_CORRECTION_REASONS, ASSERTION_EIE_REASONS, RECTIFICATION_REASONS
from app.v2.lifecycle.service import PRACTITIONER_DEACTIVATION_REASONS, PROFESSIONAL_REASONS
from app.v2.scheduling.service import SchedulingService

# The SysAdmin reads the security catalogue for a technical purpose: only these targets are technical. The identifier of any
# other resource (clinical, administrative, or of a type added later) is withheld; its type stays visible (audit-policy.md).
TECHNICAL_TARGETS = frozenset({"User", "Session", "UserRole"})

UNCODED_REASON = "UNCODED_REASON"             # a reason typed by hand, or not known: it may name a person or a health condition
UNRECOGNIZED_VALUE = "UNRECOGNIZED_VALUE"     # a value that does not have the shape of its key

# C09 (RV-C09-02-1): a reason is shown only when the application knows it. Several commands accept any capitalised code typed by
# an operator (an appointment, a portal invitation, a lifecycle change, a consent, an export...), and a surname or a fiscal code
# has the same shape as a code: every other value is UNCODED_REASON, for every reader and in every event.
KNOWN_REASONS = frozenset({
    # refusals (scope_denial.py, authorization/api.py)
    "OUT_OF_SCOPE", "REAUTHENTICATION_REQUIRED", "SELF_RESET", "SELF_TARGET",
    # sign-in, second factor, sessions and passwords (identity/*)
    "TOTP", "WEBAUTHN", "RECOVERY_CODE", "CHALLENGE", "ENROLLMENT", "ALT_CODE", "ALT_PASSKEY", "ALT_CODE_FACTOR_ACCEPTED",
    "PATIENT_LINK_NOT_ACTIVE", "ACTIVE_ROLE_NO_LONGER_ELIGIBLE", "PASSWORD_RECOVERY", "PASSWORD_RESET", "PASSWORD_CHANGED",
    "CURRENT_PASSWORD_INVALID", "PASSWORD_CHANGE_BUDGET", "MFA_BUDGET", "NEW_LOGIN", "OWNER_REVOKED", "OWNER_REVOKED_OTHERS",
    "STATUS_CHANGE", "ADMIN_REQUEST", "DEVICE_LOST", "FACTOR_COMPROMISED", "FIRST_SYSADMIN", "SYSADMIN_REISSUE", "STAFF_PROVISIONING",
    "CAMBIO_REPARTO", "SECURITY_CHECK",
    # patients and portal (patients/*, organization/service.py)
    "PATIENT_REQUESTED", "IDENTITY_VERIFIED_AT_DESK", "PATIENT_LINK_REVOKED", "PATIENT_RELINKED", "PATIENT_EMAIL_CHANGED",
    # appointments, encounters, reports, documents
    "ENCOUNTER_ENTERED_IN_ERROR", "NO_SHOW", "CHECKED_IN", "RESCHEDULED", "APPOINTMENT_CANCELLED", "CHECK_IN_RECTIFIED",
    "ENCOUNTER_COMPLETED", "SOURCE_INVALIDATED", "HISTORICAL_ACKNOWLEDGED", "CLINICAL_CORRECTION", "ADDENDUM",
    "WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD",
    "TRANSCRIPTION_ERROR", "MEASUREMENT_ERROR", "UNIT_ERROR",           # clinical/api.py ObservationCorrectionReason (RV-C09-09-1)
    # structure lifecycle (frontend structure-commands.mjs offers these only)
    "TEMPORARY_UNAVAILABILITY", "DISCONTINUED", "BACK_IN_USE", "ARCHIVED_IN_ERROR", "RETURN_TO_ORGANIZATION",
    "RETURN_TO_SERVICE", "SUSPENSION_ENDED", "LEFT_ORGANIZATION", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION",
}) | PATIENT_CHANGE_REASONS | AFTER_START_RESCHEDULE_REASONS | LONGITUDINAL_CREATE_REASONS | LONGITUDINAL_REVOKE_REASONS \
    | ASSERTION_CORRECTION_REASONS | ASSERTION_EIE_REASONS | RECTIFICATION_REASONS | PRACTITIONER_DEACTIVATION_REASONS \
    | frozenset().union(*PROFESSIONAL_REASONS.values()) | SchedulingService.DEACTIVATION_REASONS

# C09.1 (EXT-C09-03): reasons recognised for ONE event type only. The export page offers VERIFICA_ACCESSI and the export stores
# the reason typed by the Auditor: the code is shown on the export event and nowhere else; any other value stays UNCODED_REASON.
# The API still accepts any code of the documented shape (no new constraint on codes already admitted).
EVENT_REASONS = {"AUDIT_EXPORT_CREATED": frozenset({"VERIFICA_ACCESSI"})}

_CODE = re.compile(r"[A-Z0-9][A-Z0-9_]{0,63}")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})")
_SHAPES = {
    "role_code": _CODE, "failure_category": _CODE, "delivery_channel_kind": _CODE,
    "permission_code": re.compile(r"[a-z_]+(\.[a-z_]+)+(\|[a-z_]+(\.[a-z_]+)+)*"),
    "blocking_layer": re.compile(r"[A-Za-z_]{1,64}"), "bucket_ref": re.compile(r"[0-9a-f]{8,64}"),
    "first_blocked_at": _INSTANT, "last_blocked_at": _INSTANT, "window_started_at": _INSTANT, "window_end": _INSTANT,
}
_COUNTS = frozenset({"session_count", "blocked_count"})


def is_server_request_id(value: str | None) -> bool:
    """A UUID-shaped value: the middleware generates one, and also keeps a client value of the same shape; anything else was chosen by a client and may carry any text."""
    try:
        return value is not None and str(UUID(value)) == value
    except ValueError:
        return False


def _value(event_code: str, key: str, value: object) -> object:
    if key == "reason_code":
        if not isinstance(value, str) or not _CODE.fullmatch(value):
            return UNCODED_REASON
        return value if value in KNOWN_REASONS or value in EVENT_REASONS.get(event_code, ()) else UNCODED_REASON
    if key in _COUNTS:
        return value if type(value) is int else UNRECOGNIZED_VALUE
    shape = _SHAPES.get(key)
    return value if shape is not None and isinstance(value, str) and shape.fullmatch(value) else UNRECOGNIZED_VALUE


def metadata(event_code: str, stored: dict[str, object]) -> dict[str, object]:
    return {key: _value(event_code, key, value) for key, value in stored.items()}


def event(row, *, security_only: bool) -> dict[str, object]:
    target = str(row.target_public_id) if row.target_public_id else None
    request_id = row.request_id
    if security_only:
        target = target if row.target_type in TECHNICAL_TARGETS else None
        request_id = request_id if is_server_request_id(request_id) else None
    return {
        "public_id": str(row.public_id), "occurred_at": row.occurred_at.isoformat(), "event_code": row.event_code, "outcome": row.outcome,
        "actor_public_id": str(row.actor_public_id) if row.actor_public_id else None, "active_role_code": row.active_role_code,
        "target_type": row.target_type, "target_public_id": target, "request_id": request_id,
        "metadata": metadata(row.event_code, dict(row.metadata_json)), "schema_version": row.schema_version,
    }
