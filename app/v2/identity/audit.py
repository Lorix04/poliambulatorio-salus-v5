"""Minimal synchronous, privacy-allowlisted Identity audit writer."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.v2.identity.models import AuditEvent
from app.v2.identity.security import hash_client_address
from app.v2.shared.clock import Clock


IDENTITY_AUDIT_CODES = frozenset(
    {
        "LOGIN_SUCCESS",
        "LOGIN_FAILED",
        # C02 / ADR-042 D9: second factor lifecycle and verification
        "MFA_CHALLENGE_STARTED",
        "MFA_FACTOR_ENROLLED",
        "MFA_FACTOR_REVOKED",
        "MFA_CHALLENGE_SUCCEEDED",
        "MFA_CHALLENGE_FAILED",
        "MFA_RECOVERY_CODE_USED",
        "MFA_RECOVERY_CODES_REGENERATED",
        "MFA_FACTORS_RESET",
        "LOGIN_VERIFIED_ALTERNATIVE",
        "AUTH_THROTTLE_ACTIVATED",
        "AUTH_THROTTLE_SUMMARY",
        "LOGOUT",
        # ROLE_CONTEXT_CHANGED is historical; no future writer.
        "USER_CREATED",
        "USER_ACTIVATED",
        "USER_LOCKED",
        "USER_UNLOCKED",
        "USER_SUSPENDED",
        "USER_DISABLED",
        "USER_REENABLED",
        "SESSION_REVOKED",
        "INVITATION_CREATED",
        "INVITATION_USED",
        "PASSWORD_RESET_REQUESTED",
        "PASSWORD_RESET_COMPLETED",
        "PASSWORD_CHANGED",  # C04.1 F09: own password change (no secret in metadata)
        "PASSWORD_CHANGE_FAILED",  # C04.1 F09: wrong current password, counted in the per-account budget
        "ACCESS_DENIED",
        "USER_ROLE_ASSIGNED",
        "USER_ROLE_REASSIGNED",
        "ORGANIZATION_CREATED",
        "LOCATION_CREATED",
        "ROOM_CREATED",
        "SPECIALTY_CREATED",
        "HEALTHCARE_SERVICE_CREATED",
        "HEALTHCARE_SERVICE_UPDATED",
        "PATIENT_CREATED",
        "PATIENT_UPDATED",
        "PATIENT_RECORD_READ",
        "STAFF_MEMBER_CREATED",
        "PRACTITIONER_CREATED",
        "PRACTITIONER_ROLE_CREATED",
        "PROFESSIONAL_CREDENTIAL_CREATED",
        "PRACTITIONER_SERVICE_CREATED",
        "CLINICAL_CODE_CREATED",
        "AVAILABILITY_TEMPLATE_CREATED",
        "AVAILABILITY_EXCEPTION_CREATED",
        "CLOSURE_DAY_CREATED",
        "SCHEDULE_BLOCK_CREATED",
        "SCHEDULE_BLOCK_CANCELLED",
        # C07 DEC-C07-05: availability-rule deactivation (metadata reason_code only: the DB allowlist
        # ck_audit_events_metadata_allowlist cannot gain a conflict_count key without a migration)
        "AVAILABILITY_TEMPLATE_DEACTIVATED",
        "AVAILABILITY_EXCEPTION_DEACTIVATED",
        "CLOSURE_DAY_REVOKED",
        "APPOINTMENT_CREATED",
        "APPOINTMENT_RESCHEDULED",
        "APPOINTMENT_CANCELLED",
        "PATIENT_CHECKED_IN",
        "NO_SHOW_MARKED",
        "APPOINTMENT_ADMINISTRATIVELY_CLOSED",
        "APPOINTMENT_CHECK_IN_RECTIFIED",
        "PATIENT_ACCOUNT_LINK_CREATED",
        "PATIENT_ACCOUNT_LINK_ACTIVATED",
        "PATIENT_ACCOUNT_LINK_REVOKED",
        "PATIENT_ACCOUNT_LINK_RELINK_ISSUED",  # C04.2 F34 / ADR-046: Reception asks to relink the previous account
        "PATIENT_ACCOUNT_LINK_RELINKED",  # C04.2 F34 / ADR-046: the patient redeemed the relink token
        "CARE_RELATIONSHIP_CREATED",
        "CARE_RELATIONSHIP_REVOKED",
        "DOSSIER_READ",
        "ENCOUNTER_CREATED",
        "ENCOUNTER_STARTED",
        "ENCOUNTER_COMPLETED",
        "ENCOUNTER_ENTERED_IN_ERROR",
        "ENCOUNTER_CANCELLED",
        "OBSERVATION_CREATED",
        "OBSERVATION_CORRECTED",
        "OBSERVATION_ENTERED_IN_ERROR",
        "CLINICAL_ASSERTION_CREATED",
        "ASSERTION_VERIFIED",
        "ASSERTION_REFUTED",
        "ASSERTION_CORRECTED",
        "ASSERTION_ENTERED_IN_ERROR",
        "ASSERTION_RESOLVED",
        "ENCOUNTER_PARTICIPANT_ASSIGNED",
        "ENCOUNTER_PARTICIPANT_ENDED",
        "REPORT_DRAFT_CREATED",
        "REPORT_DRAFT_UPDATED",
        "REPORT_FINALIZED",
        "REPORT_AMENDED",
        "REPORT_ENTERED_IN_ERROR",
        "REPORT_READ",
        "DOCUMENT_UPLOADED",
        "DOCUMENT_DOWNLOAD",
        "DOCUMENT_INTEGRITY_FAILED",
        "DOCUMENT_ARCHIVED",
        "DOCUMENT_RESTORED",
        "AUDIT_QUERY",
        "AUDIT_EXPORT_CREATED",
        "PRIVACY_NOTICE_CREATED",
        "PRIVACY_NOTICE_PUBLISHED",
        "CONSENT_RECORDED",
        "CONSENT_HISTORY_READ",
        "PRIVACY_ACCESS_LOG_READ",
        "RESOURCE_LIFECYCLE_CHANGED",
    }
)
AUDIT_OUTCOMES = frozenset({"SUCCESS", "FAILURE", "DENIED"})
ALLOWED_METADATA_KEYS = frozenset(
    {"reason_code", "role_code", "failure_category", "delivery_channel_kind", "session_count", "permission_code",
     # ADR-039 §2 throttle activation / aggregated summary (no identifier, no address)
     "blocking_layer", "bucket_ref", "blocked_count", "first_blocked_at", "last_blocked_at", "window_started_at",
     "window_end"}
)


class AuditPolicyError(ValueError):
    pass


class AuditWriter:
    def __init__(self, clock: Clock, *, audit_ip_hmac_key: bytes) -> None:
        self.clock = clock
        self.audit_ip_hmac_key = audit_ip_hmac_key

    def append(
        self,
        db: Session,
        *,
        event_code: str,
        outcome: str,
        actor_user_id: int | None = None,
        actor_session_id: int | None = None,
        active_role_code: str | None = None,
        target_type: str | None = None,
        target_public_id: UUID | None = None,
        request_id: str | None = None,
        source_ip: str | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> AuditEvent:
        if event_code not in IDENTITY_AUDIT_CODES:
            raise AuditPolicyError("Unknown audit event code")
        if outcome not in AUDIT_OUTCOMES:
            raise AuditPolicyError("Unknown audit outcome")
        safe_metadata = dict(metadata or {})
        forbidden = set(safe_metadata) - ALLOWED_METADATA_KEYS
        if forbidden:
            raise AuditPolicyError("Audit metadata contains non-allowlisted fields")
        instant = self.clock.now()
        event = AuditEvent(
            occurred_at=instant,
            event_code=event_code,
            outcome=outcome,
            actor_user_id=actor_user_id,
            actor_session_id=actor_session_id,
            active_role_code=active_role_code,
            target_type=target_type,
            target_public_id=target_public_id,
            request_id=request_id,
            source_ip_hash=hash_client_address(
                source_ip,
                instant.date().isoformat(),
                key=self.audit_ip_hmac_key,
            ),
            metadata_json=safe_metadata,
        )
        db.add(event)
        return event
