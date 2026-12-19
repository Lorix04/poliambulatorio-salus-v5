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
from app.v2.identity.models import Invitation, PasswordResetToken, Role, Session, User, UserRole
from app.v2.identity.security import digest_secret, issue_secret, normalize_email, validate_password
from app.v2.identity.service import IdentityService
from app.v2.organization.models import Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.shared.clock import Clock
from app.v2.shared.http import require_if_match
from app.v2.shared.scope_denial import absent, audited_denials


PORTAL_PURPOSE = "PATIENT_PORTAL"
RELINK_PURPOSE = "PATIENT_PORTAL_RELINK"  # C04.2 F34 / ADR-046: relink of the patient's own previous account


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

    def active_link(self, db: DbSession, principal: Principal) -> PatientAccountLink:
        self._patient_role(principal)
        link = db.scalar(select(PatientAccountLink).where(
            PatientAccountLink.user_id == principal.user_id,
            PatientAccountLink.status == "ACTIVE",
        ))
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
        with self._refusals(db, principal, patient_public_id, request_id), db.begin():
            # C04.2 review L36 row 3: refuse before any lock when the access is ACTIVE or a relink is pending. The patient's
            # own transactions hold the ACTIVE link (transaction guard) and then lock the patient: patient -> link here would
            # deadlock with them. The locked check below stays authoritative.
            if self._live_link_blocks(db, patient_public_id, principal.organization_id, for_relink=False):
                raise InvalidStateError()
            patient = db.scalar(
                select(Patient).where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    Patient.status == "ACTIVE",
                ).with_for_update()
            )
            if patient is None:
                raise absent(db, Patient, patient_public_id, principal.organization_id)
            if not patient.email:
                raise InvalidStateError()
            # C04.2 review L36 row 1: the ISSUED invitations before the link, as the withdrawal and the activation do
            # (invitations -> link); link -> invitations here deadlocked with a withdrawal of the same invitation (L45).
            live = db.execute(select(PatientAccountLink.id, PatientAccountLink.status, PatientAccountLink.user_id).where(
                PatientAccountLink.patient_id == patient.id, PatientAccountLink.status.in_(("PENDING", "ACTIVE")))).first()
            live_link_id = live.id if live is not None else None
            if live is not None and (live.status == "ACTIVE" or live.user_id is not None):
                # C04.3 S4 sibling window: the pre-check above ran before the patient lock. Every move of a link to ACTIVE
                # (activation, relink redemption) and every relink issue takes this patient lock first, so under it this
                # read is stable: refuse now, before waiting for a link the patient's own transactions may hold.
                raise InvalidStateError()
            if live_link_id is not None:
                db.execute(
                    select(Invitation.id)
                    .where(Invitation.patient_account_link_id == live_link_id, Invitation.status == "ISSUED")
                    .order_by(Invitation.id)
                    .with_for_update()
                ).all()
            link = db.scalar(
                select(PatientAccountLink).where(
                    PatientAccountLink.patient_id == patient.id,
                    PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
                ).with_for_update()
            )
            if link is not None and (link.status == "ACTIVE" or link.user_id is not None):
                # ADR-046: a PENDING link naming an account is a relink in progress; a first-time invitation would issue
                # an unusable token for it. Reception reissues it with the relink action instead.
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

    def relink(
        self,
        db: DbSession,
        principal: Principal,
        *,
        patient_public_id: UUID,
        reason_code: str,
        request_id: str | None,
    ) -> PortalInvitationResult:
        """C04.2 F34 / ADR-046: Reception asks to give the patient back the portal account previously unlinked from THIS
        patient. The account is derived only from this patient's link history (never from an e-mail match); the token goes
        to the registered e-mail; redemption sets a new password and opens no session."""
        if principal.active_role_code != "RECEPTION" or principal.organization_id is None:
            raise ForbiddenError()
        pending = None
        with self._refusals(db, principal, patient_public_id, request_id), db.begin():
            in_scope = (
                Patient.public_id == patient_public_id,
                Patient.organization_id == principal.organization_id,
                Patient.status == "ACTIVE",
            )
            patient_id = db.scalar(select(Patient.id).where(*in_scope))
            if patient_id is None:
                raise absent(db, Patient, patient_public_id, principal.organization_id)
            account_id = self._previous_account_id(db, patient_id)
            if account_id is None:
                raise InvalidStateError()
            # ADR-046 D7: refuse before any lock (the locked recheck stays below) while
            # - a first-time invitation is pending (no account): nothing to relink (before C04.3 its activation also locked
            #   patient -> account, the opposite order; since C04.3 S4 the activation locks the account first too);
            # - the access is ACTIVE: the patient's own transactions hold the link, then lock the patient (L36 row 3).
            if self._live_link_blocks(db, patient_public_id, principal.organization_id, for_relink=True):
                raise InvalidStateError()
            # ADR-046 lock order users -> patient -> link -> invitations: the account first, as revoke and redemption do.
            db.execute(select(User.id).where(User.id == account_id).with_for_update())
            patient = db.scalar(select(Patient).where(*in_scope).with_for_update())
            if patient is None:
                raise ResourceNotFoundError()
            if self._previous_account_id(db, patient.id) != account_id:
                raise InvalidStateError()
            link = db.scalar(
                select(PatientAccountLink).where(
                    PatientAccountLink.patient_id == patient.id,
                    PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
                ).with_for_update()
            )
            if link is not None and (link.status != "PENDING" or link.user_id != account_id):
                raise InvalidStateError()  # an ACTIVE link, or a first-time invitation still pending
            now = self.clock.now()
            if not self._relinkable(db, patient, account_id, now):
                raise InvalidStateError()
            if link is None:
                link = PatientAccountLink(
                    patient_id=patient.id,
                    user_id=account_id,
                    status="PENDING",
                    created_at=now,
                    created_by=principal.user_id,
                )
                db.add(link)
                db.flush()
            self._audit(db, principal, "PATIENT_ACCOUNT_LINK_RELINK_ISSUED", link.public_id, request_id, reason_code)
            db.execute(
                update(Invitation)
                .where(Invitation.patient_account_link_id == link.id, Invitation.status == "ISSUED")
                .values(status="REVOKED", revoked_at=now)
            )
            raw_token, token_hash = issue_secret()
            invitation = Invitation(
                user_id=account_id,
                patient_account_link_id=link.id,
                issuer_user_id=principal.user_id,
                token_hash=token_hash,
                status="ISSUED",
                purpose=RELINK_PURPOSE,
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

    @staticmethod
    def _live_link_ids(db: DbSession, scoped) -> tuple[int | None, int | None]:
        """Unlocked read of the live link (id, account) of a revocation, before the account lock (C04.1 C041-S1)."""
        row = db.execute(scoped.with_only_columns(PatientAccountLink.id, PatientAccountLink.user_id)).first()
        return (row[0], row[1]) if row is not None else (None, None)

    @staticmethod
    def _live_link_blocks(db: DbSession, patient_public_id: UUID, organization_id: int, *, for_relink: bool) -> bool:
        """Unlocked pre-check of the live link of an in-scope patient (C04.2 lock-order review). ACTIVE always blocks; a
        PENDING link blocks a relink when it names no account (first-time invitation) and a first-time invitation when it
        names one (relink pending). Out-of-scope patients never block here: the locked lookup answers 404."""
        row = db.execute(
            select(PatientAccountLink.status, PatientAccountLink.user_id)
            .join(Patient, Patient.id == PatientAccountLink.patient_id)
            .where(
                Patient.public_id == patient_public_id,
                Patient.organization_id == organization_id,
                Patient.status == "ACTIVE",
                PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
            )
        ).first()
        if row is None:
            return False
        if row.status == "ACTIVE":
            return True
        return row.user_id is None if for_relink else row.user_id is not None

    @staticmethod
    def _previous_account_id(db: DbSession, patient_id: int) -> int | None:
        """The account named by this patient's most recent link that names one (REVOKED, or a relink still PENDING)."""
        return db.scalar(
            select(PatientAccountLink.user_id)
            .where(PatientAccountLink.patient_id == patient_id, PatientAccountLink.user_id.is_not(None))
            .order_by(PatientAccountLink.id.desc())
            .limit(1)
        )

    @staticmethod
    def _relinkable(db: DbSession, patient: Patient, account_id: int, now) -> bool:
        """ADR-046 conditions on the previous account: ACTIVE with a password; the same mailbox as the patient's registered
        e-mail (an extra condition, never the way the account is found); never linked to another patient; a current PATIENT
        assignment in the patient's organization."""
        user = db.get(User, account_id, populate_existing=True)
        if user is None or user.status != "ACTIVE" or user.password_hash is None or not patient.email:
            return False
        if normalize_email(patient.email).lookup_key != user.normalized_email:
            return False
        elsewhere = db.scalar(
            select(func.count()).select_from(PatientAccountLink).where(
                PatientAccountLink.user_id == account_id, PatientAccountLink.patient_id != patient.id
            )
        )
        if elsewhere:
            return False
        assignment = db.scalar(
            select(func.count())
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.user_id == account_id,
                UserRole.is_current.is_(True),
                UserRole.active.is_(True),
                Role.code == "PATIENT",
                Role.active.is_(True),
                UserRole.organization_id == patient.organization_id,
                UserRole.valid_from.is_(None) | (UserRole.valid_from <= now),
                UserRole.valid_until.is_(None) | (UserRole.valid_until > now),
            )
        )
        return bool(assignment)

    def _redeem_relink(self, db: DbSession, invitation_id: int, new_password: str, request_id: str | None) -> None:
        """ADR-046 redemption inside the caller's transaction. Lock order users -> patient -> invitation -> link (the account
        first, as revoke and the password reset do). Sets a new password under the reset policy, keeps the second factor and
        the recovery codes, opens no session: the patient signs in again."""
        ids = db.execute(
            select(Invitation.user_id, PatientAccountLink.patient_id)
            .join(PatientAccountLink, PatientAccountLink.id == Invitation.patient_account_link_id)
            .where(Invitation.id == invitation_id)
        ).first()
        if ids is None or ids.user_id is None:
            raise InvalidTokenError()
        user = db.get(User, ids.user_id, with_for_update=True, populate_existing=True)
        patient = db.get(Patient, ids.patient_id, with_for_update=True, populate_existing=True)
        invitation = db.get(Invitation, invitation_id, with_for_update=True, populate_existing=True)
        now = self.clock.now()
        if invitation is None or invitation.status != "ISSUED" or invitation.expires_at <= now:
            raise InvalidTokenError()
        if user is None or user.status != "ACTIVE" or user.password_hash is None:
            raise InvalidTokenError()  # the account left ACTIVE after the token was issued (as ADR-042 D7)
        link = db.get(PatientAccountLink, invitation.patient_account_link_id, with_for_update=True, populate_existing=True)
        if link is None or link.status != "PENDING" or link.user_id != user.id:
            raise InvalidStateError()
        if patient is None or patient.status != "ACTIVE" or not self._relinkable(db, patient, user.id, now):
            raise InvalidStateError()
        if self.identity.passwords.verify(new_password, user.password_hash):
            raise InvalidStateError()  # reset policy: a new password, never the previous one
        user.password_hash = self.identity.passwords.hash(new_password)
        user.credential_version += 1
        user.version += 1
        user.updated_at = now
        link.status = "ACTIVE"
        link.activated_at = now
        invitation.status = "USED"
        invitation.used_at = now
        db.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.user_id == user.id, PasswordResetToken.status == "ISSUED")
            .values(status="REVOKED", revoked_at=now)
        )
        revoked = db.execute(
            update(Session).where(Session.user_id == user.id, Session.revoked_at.is_(None)).values(revoked_at=now)
        ).rowcount
        self._identity_audit(db, "INVITATION_USED", user, request_id)
        self._identity_audit(db, "PASSWORD_RESET_COMPLETED", user, request_id)
        if revoked:
            self.audit.append(
                db, event_code="SESSION_REVOKED", outcome="SUCCESS", actor_user_id=user.id, target_type="User",
                target_public_id=user.public_id, request_id=request_id,
                metadata={"reason_code": "PATIENT_RELINKED", "session_count": revoked},
            )
        self.audit.append(
            db,
            event_code="PATIENT_ACCOUNT_LINK_RELINKED",
            outcome="SUCCESS",
            actor_user_id=user.id,
            target_type="PatientAccountLink",
            target_public_id=link.public_id,
            request_id=request_id,
        )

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
            found = db.execute(
                select(Invitation.id, Invitation.purpose).where(
                    Invitation.token_hash == digest_secret(raw_token),
                    Invitation.purpose.in_((PORTAL_PURPOSE, RELINK_PURPOSE)),
                )
            ).first()
            if found is None:
                return False
            if found.purpose == RELINK_PURPOSE:
                self._redeem_relink(db, found.id, new_password, request_id)
                return True
            # Lock order (ADR-046 D7, revised in C04.3 S4): e-mail advisory -> users -> patient -> invitation -> link.
            # - C04.2 review L36 row 1: the patient before the invitation and the link, as the Reception invitation;
            # - C04.3 S4: the account row before the patient, as the relink issue, the redemption, the revocation and the
            #   patient's own transactions (users -> link -> patient). The account is the one owning the patient's e-mail, so
            #   the e-mail is read first without locks and rechecked under the patient lock below.
            # The link of an invitation never moves to another patient, so the unlocked reads are stable.
            target = db.execute(
                select(PatientAccountLink.patient_id, Patient.email)
                .join(Invitation, Invitation.patient_account_link_id == PatientAccountLink.id)
                .join(Patient, Patient.id == PatientAccountLink.patient_id)
                .where(Invitation.id == found.id)
            ).first()
            expected_key = normalize_email(target.email).lookup_key if target is not None and target.email else None
            existing = None
            if expected_key is not None:
                self.identity.lock_email(db, expected_key)
                existing = db.scalar(select(User).where(User.normalized_email == expected_key).with_for_update())
            if target is not None:
                db.get(Patient, target.patient_id, with_for_update=True)
            invitation = db.get(Invitation, found.id, with_for_update=True, populate_existing=True)
            if invitation is None:
                raise InvalidTokenError()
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
            if normalized.lookup_key != expected_key:
                # C04.3 S4: the e-mail changed after the unlocked read; nothing has changed yet. A change by Reception also
                # withdraws this invitation (SEC-C043-01, organization update_patient), so a retry is then refused; this
                # recheck guards the lock target against any other change.
                raise InvalidStateError()
            if existing is not None:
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
        with self._refusals(db, principal, patient_public_id, request_id), db.begin():
            scoped = (
                select(PatientAccountLink)
                .join(Patient, Patient.id == PatientAccountLink.patient_id)
                .where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    PatientAccountLink.status.in_(("PENDING", "ACTIVE")),
                )
            )
            link_id, account_id = self._live_link_ids(db, scoped)
            if link_id is None:
                raise absent(db, Patient, patient_public_id, principal.organization_id)
            if account_id is not None:
                # C04.1 review C041-S1: the account row first (users -> invitations -> link -> sessions), the order of the
                # own-account operations (users -> sessions) and of the transaction guard (users -> link), so a
                # revocation racing a password change or a session revocation waits instead of deadlocking.
                db.execute(select(User.id).where(User.id == account_id).with_for_update())
            # C04.3 DB review F1: then the patient, explicitly, before the invitations and the link: the global order
            # users -> patient -> invitations -> link of the invitation, the first-time activation, the relink and its
            # redemption. Before C04.3 the patient was locked last, through the join below (FOR UPDATE on both tables),
            # so a withdrawal of a first-time invitation could deadlock with a re-invitation or an activation.
            db.execute(select(Patient.id).where(
                Patient.public_id == patient_public_id, Patient.organization_id == principal.organization_id,
            ).with_for_update())
            # C04.2 review L36 row 4: an activation committed after the unlocked read, so the link now names an account this
            # transaction did not lock first (a login could add a session after the sweep below). Nothing has changed yet:
            # Reception retries and the retry locks the account. C08.1 (C08-Q12): decided here, before the link is asked,
            # because that patient may be saving the profile (link FOR SHARE, patient wanted) and the two would deadlock.
            # Under the patient row the answer is final: every move to ACTIVE takes that row first.
            current_link, current_account = self._live_link_ids(db, scoped)
            if current_link == link_id and current_account != account_id:
                raise InvalidStateError()
            # C03 review R10: invitation -> link, as activate_portal_invitation.
            db.execute(
                select(Invitation.id)
                .where(Invitation.patient_account_link_id == link_id, Invitation.status == "ISSUED")
                .order_by(Invitation.id)
                .with_for_update()
            ).all()
            link = db.scalar(scoped.where(PatientAccountLink.id == link_id).with_for_update(of=PatientAccountLink))
            if link is None:
                raise ResourceNotFoundError()
            now = self.clock.now()
            pending = link.status == "PENDING"
            if link.user_id is not None:
                # C04.2 F34 (D-08): a password-reset token issued before the revocation must not outlive it.
                db.execute(
                    update(PasswordResetToken)
                    .where(PasswordResetToken.user_id == link.user_id, PasswordResetToken.status == "ISSUED")
                    .values(status="REVOKED", revoked_at=now)
                )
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
            sessions = list(db.scalars(select(Session).where(Session.user_id == link.user_id, Session.revoked_at.is_(None)).order_by(Session.id).with_for_update()))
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
            return {"status": "ACTIVE", "invitation_expires_at": None, "relink_available": False, "relink_pending": False}
        # C04.3 R1: a PENDING link that already carries the previous account is a relink in progress, whether or not that
        # account is still relinkable; a first-time invitation is refused while it is pending (409), so the card must not
        # offer one. Only the kind of invitation is disclosed, never the account or why it stopped being relinkable.
        relink_pending = current is not None and current.user_id is not None
        # C04.2 F34 / ADR-046: whether the relink action applies now (a revoked previous account that is still relinkable,
        # or a relink already pending that Reception may reissue). The relink endpoint re-checks everything under locks.
        previous = next((link.user_id for link in links if link.user_id is not None), None)
        relink = previous is not None and (current is None or current.user_id == previous)
        if relink:
            patient = db.get(Patient, patient_id)
            relink = patient is not None and self._relinkable(db, patient, previous, self.clock.now())
        if current is not None:
            expires_at = db.scalar(select(func.max(Invitation.expires_at)).where(
                Invitation.patient_account_link_id == current.id, Invitation.status == "ISSUED"))
            state = "INVITED" if expires_at is not None and expires_at > self.clock.now() else "INVITATION_EXPIRED"
            return {"status": state, "invitation_expires_at": expires_at.isoformat() if expires_at is not None else None,
                    "relink_available": relink, "relink_pending": relink_pending}
        return {"status": "REVOKED" if links else "NONE", "invitation_expires_at": None, "relink_available": relink,
                "relink_pending": False}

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
            # C08.1 (C08-Q12): the transaction guard (identity/service.py) already holds the account and this link FOR SHARE, so
            # a revocation waits for this save. Asking the link FOR UPDATE too deadlocked two simultaneous saves, each
            # holding the other's share. The patient row orders the writers: the second one reads the new version (412).
            link = self.active_link(db, principal)
            patient = db.get(Patient, link.patient_id, with_for_update=True)
            if patient is None or patient.status != "ACTIVE":
                raise ResourceNotFoundError()
            expected_version = require_if_match(if_match, "patient", patient.public_id)
            if patient.version != expected_version:
                raise PreconditionFailedError()
            # C04 D8 (C04-F36): the form sends every field; only a real change bumps the version and is audited.
            changed = {field: changes[field] for field in ("email", "phone", "address")
                       if field in changes and changes[field] != getattr(patient, field)}
            if not changed:
                # security review F1 (C04): nothing to update, but the full record is returned: audit it as a read
                self._audit(db, principal, "PATIENT_RECORD_READ", patient.public_id, request_id)
                return patient
            for field, value in changed.items():
                setattr(patient, field, value)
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
            # C09: the identifier of INVITATION_CREATED is the one of the link; earlier events say "Patient" and stay as written.
            target_type="PatientAccountLink" if "ACCOUNT_LINK" in event_code or event_code == "INVITATION_CREATED" else "Patient",
            target_public_id=target_public_id,
            request_id=request_id,
            metadata={"reason_code": reason_code} if reason_code else {},
        )

    def _refusals(self, db, principal, patient_public_id, request_id):
        return audited_denials(self.audit, db, principal, permission_code="patient.portal.invite", target_type="Patient",
                               target_public_id=patient_public_id, request_id=request_id)

    def _identity_audit(self, db, event_code, user, request_id):
        self.audit.append(db, event_code=event_code, outcome="SUCCESS", actor_user_id=user.id, target_type="User", target_public_id=user.public_id, request_id=request_id)
