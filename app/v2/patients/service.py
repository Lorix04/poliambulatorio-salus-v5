"""Transactional Phase 8 portal linking and own-patient policies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    InvalidTokenError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from app.v2.identity.models import Invitation, Role, Session, User, UserRole
from app.v2.identity.security import digest_secret, issue_secret, normalize_email, validate_password
from app.v2.identity.service import IdentityService
from app.v2.organization.models import Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.shared.clock import Clock
from app.v2.shared.http import require_if_match


@dataclass(frozen=True, slots=True)
class PortalInvitationResult:
    link: PatientAccountLink
    delivery_succeeded: bool


class PatientService:
    def __init__(self, clock: Clock, identity: IdentityService) -> None:
        self.clock = clock
        self.identity = identity
        self.audit = identity.audit

    @staticmethod
    def _patient_role(principal: Principal) -> None:
        if principal.active_role_code != "PATIENT":
            raise ForbiddenError()

    def active_link(self, db: DbSession, principal: Principal, *, lock: bool = False) -> PatientAccountLink:
        self._patient_role(principal)
        statement = select(PatientAccountLink).where(
            PatientAccountLink.user_id == principal.user_id,
            PatientAccountLink.status == "ACTIVE",
        )
        if lock:
            statement = statement.with_for_update()
        link = db.scalar(statement)
        if link is None:
            raise ForbiddenError()
        return link

    def invite(
        self,
        db: DbSession,
        principal: Principal,
        *,
        patient_public_id: UUID,
        reason_code: str,
        request_id: str | None,
    ) -> PortalInvitationResult:
        if principal.active_role_code != "RECEPTION" or principal.organization_id is None:
            raise ForbiddenError()
        pending = None
        with db.begin():
            patient = db.scalar(
                select(Patient).where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    Patient.status == "ACTIVE",
                ).with_for_update()
            )
            if patient is None:
                raise ResourceNotFoundError()
            if not patient.email:
                raise InvalidStateError()
            link = db.scalar(
                select(PatientAccountLink).where(
                    PatientAccountLink.patient_id == patient.id,
                    PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
                ).with_for_update()
            )
            if link is not None and link.status == "ACTIVE":
                raise InvalidStateError()
            now = self.clock.now()
            if link is None:
                link = PatientAccountLink(
                    patient_id=patient.id,
                    user_id=None,
                    status="PENDING",
                    created_at=now,
                    created_by=principal.user_id,
                )
                db.add(link)
                db.flush()
                self._audit(db, principal, "PATIENT_ACCOUNT_LINK_CREATED", link.public_id, request_id, reason_code)
            db.execute(
                update(Invitation)
                .where(
                    Invitation.patient_account_link_id == link.id,
                    Invitation.status == "ISSUED",
                )
                .values(status="REVOKED", revoked_at=now)
            )
            raw_token, token_hash = issue_secret()
            invitation = Invitation(
                user_id=None,
                patient_account_link_id=link.id,
                issuer_user_id=principal.user_id,
                token_hash=token_hash,
                status="ISSUED",
                purpose="PATIENT_PORTAL",
                source="ADMIN_API",
                reason=reason_code,
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            db.add(invitation)
            self._audit(db, principal, "INVITATION_CREATED", link.public_id, request_id, reason_code)
            pending = (patient.email, raw_token, invitation.expires_at)
        delivered = False
        try:
            self.identity.delivery.deliver(
                kind="patient-invitation",
                recipient=pending[0],
                token=pending[1],
                expires_at=pending[2],
            )
            delivered = True
        except Exception:
            delivered = False
        return PortalInvitationResult(link, delivered)

    def activate_portal_invitation(
        self,
        db: DbSession,
        *,
        raw_token: str,
        new_password: str,
        request_id: str | None,
    ) -> bool:
        validate_password(new_password)
        with db.begin():
            invitation = db.scalar(
                select(Invitation).where(
                    Invitation.token_hash == digest_secret(raw_token),
                    Invitation.purpose == "PATIENT_PORTAL",
                ).with_for_update()
            )
            if invitation is None:
                return False
            now = self.clock.now()
            if invitation.status != "ISSUED" or invitation.expires_at <= now or invitation.patient_account_link_id is None:
                raise InvalidTokenError()
            link = db.get(PatientAccountLink, invitation.patient_account_link_id, with_for_update=True)
            if link is None or link.status != "PENDING" or link.user_id is not None:
                raise InvalidStateError()
            patient = db.get(Patient, link.patient_id, with_for_update=True)
            if patient is None or patient.status != "ACTIVE" or not patient.email:
                raise InvalidStateError()
            normalized = normalize_email(patient.email)
            self.identity.lock_email(db, normalized.lookup_key)
            user = db.scalar(select(User).where(User.normalized_email == normalized.lookup_key).with_for_update())
            if user is not None:
                raise InvalidTokenError()
            user = User(
                email=normalized.email, normalized_email=normalized.lookup_key,
                password_hash=self.identity.passwords.hash(new_password), status="ACTIVE",
                created_at=now, updated_at=now,
            )
            db.add(user)
            db.flush()
            role = db.scalar(select(Role).where(Role.code == "PATIENT", Role.active.is_(True)))
            if role is None:
                raise InvalidStateError()
            db.add(UserRole(user_id=user.id, role_id=role.id, active=True,
                            organization_id=patient.organization_id, valid_from=now))
            link.user_id = user.id
            link.status = "ACTIVE"
            link.activated_at = now
            invitation.user_id = user.id
            invitation.status = "USED"
            invitation.used_at = now
            self._identity_audit(db, "USER_CREATED", user, request_id)
            self._identity_audit(db, "USER_ACTIVATED", user, request_id)
            self._identity_audit(db, "INVITATION_USED", user, request_id)
            self.audit.append(
                db,
                event_code="PATIENT_ACCOUNT_LINK_ACTIVATED",
                outcome="SUCCESS",
                actor_user_id=user.id,
                target_type="PatientAccountLink",
                target_public_id=link.public_id,
                request_id=request_id,
            )
        return True

    def revoke(self, db: DbSession, principal: Principal, *, patient_public_id: UUID, reason_code: str, request_id: str | None) -> PatientAccountLink:
        if principal.active_role_code != "RECEPTION" or principal.organization_id is None:
            raise ForbiddenError()
        with db.begin():
            scoped = (
                select(PatientAccountLink)
                .join(Patient, Patient.id == PatientAccountLink.patient_id)
                .where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
                )
            )
            link_id = db.scalar(scoped.with_only_columns(PatientAccountLink.id))
            if link_id is None:
                raise ResourceNotFoundError()
            # C03 review R10: same lock order as activate_portal_invitation (invitation -> link -> patient), so a
            # withdrawal racing an activation of the same invitation waits instead of deadlocking.
            db.execute(
                select(Invitation.id)
                .where(Invitation.patient_account_link_id == link_id, Invitation.status == "ISSUED")
                .order_by(Invitation.id)
                .with_for_update()
            ).all()
            link = db.scalar(scoped.where(PatientAccountLink.id == link_id).with_for_update())
            if link is None:
                raise ResourceNotFoundError()
            now = self.clock.now()
            pending = link.status == "PENDING"
            link.status = "REVOKED"
            link.revoked_at = now
            link.revoked_by = principal.user_id
            if pending:
                # C03-F23: withdrawing an invitation that was never redeemed. No account and no session exist yet;
                # every still-usable token of the link is revoked so it can no longer activate a portal account.
                db.execute(
                    update(Invitation)
                    .where(Invitation.patient_account_link_id == link.id, Invitation.status == "ISSUED")
                    .values(status="REVOKED", revoked_at=now)
                )
                self._audit(db, principal, "PATIENT_ACCOUNT_LINK_REVOKED", link.public_id, request_id, reason_code)
                return link
            sessions = list(db.scalars(select(Session).where(Session.user_id == link.user_id, Session.revoked_at.is_(None)).with_for_update()))
            for identity_session in sessions:
                identity_session.revoked_at = now
                self.audit.append(
                    db,
                    event_code="SESSION_REVOKED",
                    outcome="SUCCESS",
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session_id,
                    active_role_code=principal.active_role_code,
                    target_type="Session",
                    target_public_id=identity_session.public_id,
                    request_id=request_id,
                    metadata={"reason_code": "PATIENT_LINK_REVOKED"},
                )
            self._audit(db, principal, "PATIENT_ACCOUNT_LINK_REVOKED", link.public_id, request_id, reason_code)
        return link

    def portal_access(self, db: DbSession, patient_id: int) -> dict[str, object]:
        """C03-F22: administrative state of the patient's portal access for Reception (no token, no account data)."""
        links = list(db.scalars(select(PatientAccountLink).where(PatientAccountLink.patient_id == patient_id)
                                .order_by(PatientAccountLink.id.desc())))
        current = next((link for link in links if link.status in ("PENDING", "ACTIVE")), None)
        if current is not None and current.status == "ACTIVE":
            return {"status": "ACTIVE", "invitation_expires_at": None}
        if current is not None:
            expires_at = db.scalar(select(func.max(Invitation.expires_at)).where(
                Invitation.patient_account_link_id == current.id, Invitation.status == "ISSUED"))
            state = "INVITED" if expires_at is not None and expires_at > self.clock.now() else "INVITATION_EXPIRED"
            return {"status": state, "invitation_expires_at": expires_at.isoformat() if expires_at is not None else None}
        return {"status": "REVOKED" if links else "NONE", "invitation_expires_at": None}

    def read_own(self, db: DbSession, principal: Principal, *, request_id: str | None) -> Patient:
        with db.begin():
            link = self.active_link(db, principal)
            patient = db.get(Patient, link.patient_id)
            if patient is None or patient.status != "ACTIVE":
                raise ResourceNotFoundError()
            self._audit(db, principal, "PATIENT_RECORD_READ", patient.public_id, request_id)
        return patient

    def update_own(self, db: DbSession, principal: Principal, *, changes: dict[str, str | None], if_match: str | None, request_id: str | None) -> Patient:
        with db.begin():
            link = self.active_link(db, principal, lock=True)
            patient = db.get(Patient, link.patient_id, with_for_update=True)
            if patient is None or patient.status != "ACTIVE":
                raise ResourceNotFoundError()
            expected_version = require_if_match(if_match, "patient", patient.public_id)
            if patient.version != expected_version:
                raise PreconditionFailedError()
            for field in ("email", "phone", "address"):
                if field in changes:
                    setattr(patient, field, changes[field])
            patient.version += 1
            patient.updated_at = self.clock.now()
            self._audit(db, principal, "PATIENT_UPDATED", patient.public_id, request_id)
        return patient

    def _audit(self, db, principal, event_code, target_public_id, request_id, reason_code=None):
        self.audit.append(
            db,
            event_code=event_code,
            outcome="SUCCESS",
            actor_user_id=principal.user_id,
            actor_session_id=principal.session_id,
            active_role_code=principal.active_role_code,
            target_type="PatientAccountLink" if "ACCOUNT_LINK" in event_code else "Patient",
            target_public_id=target_public_id,
            request_id=request_id,
            metadata={"reason_code": reason_code} if reason_code else {},
        )

    def _identity_audit(self, db, event_code, user, request_id):
        self.audit.append(db, event_code=event_code, outcome="SUCCESS", actor_user_id=user.id, target_type="User", target_public_id=user.public_id, request_id=request_id)
