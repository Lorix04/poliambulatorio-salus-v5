"""Second-factor service (C02, ADR-040, ADR-042): TOTP enrolment and verification, recovery codes, MFA throttle and the
transition of a pending session into an application session.

Invariants:
- a session becomes SATISFIED only here, after a verified factor (or after the first enrolment for ENROLLMENT sessions);
  in that same transaction its token and CSRF token are regenerated (C02.1, C02-EXT-02): the pending ones never become
  usable as an application session, and a request still holding them is refused once it takes the session lock;
- LOGIN_SUCCESS is written only when authentication is complete; the password throttle bucket is reset only then;
- the MFA budget is per user (5 failures / 15 minutes); exhausting it revokes the pending session;
- TOTP codes are single use (a step at or before the last accepted one is rejected); recovery codes are single use;
- a WebAuthn challenge is server-side, bound to the session, short-lived and consumed by the first verification attempt,
  whatever its outcome; the authenticator signature counter must increase (py_webauthn check).
"""

from __future__ import annotations

import hmac
import json
import secrets
from datetime import timedelta
from typing import Any, NamedTuple
from uuid import UUID

import pyotp
import segno
from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    InvalidStateError,
    InvalidTokenError,
    MfaCodeInvalidError,
    MfaLastFactorError,
    PortalAccessUnavailableError,
    RateLimitedError,
    ReauthenticationRequiredError,
    ResourceNotFoundError,
    UnauthenticatedError,
)
from app.v2.identity.mfa_crypto import (
    MfaKeys,
    decrypt_seed,
    encrypt_seed,
    generate_recovery_codes,
    hash_recovery_code,
)
from app.v2.identity.models import AuthThrottle, MfaChallenge, MfaFactor, MfaRecoveryCode, Role, Session, User
from app.v2.identity.security import hash_auth_throttle, issue_secret
from app.v2.platform.config import WebAuthnRelyingParty
from app.v2.platform.database import new_public_id
from app.v2.shared.clock import Clock

MFA_FAILURE_BUDGET = 5
MFA_WINDOW = timedelta(minutes=15)
TOTP_INTERVAL = 30
TOTP_ISSUER = "Salus"
WEBAUTHN_RP_NAME = "Salus"
WEBAUTHN_CHALLENGE_TTL = timedelta(minutes=5)
WEBAUTHN_TRANSPORTS = frozenset({"ble", "hybrid", "internal", "nfc", "smart-card", "usb"})
RECENT_AUTHENTICATION = timedelta(minutes=10)


class Enrolment(NamedTuple):
    """Outcome of a confirmed enrolment: the first recovery codes (shown once) and, when the enrolment completed an
    ENROLLMENT session, the regenerated session token the API must set as the new cookie (C02.1)."""

    recovery_codes: list[str]
    session_token: str | None


class MfaService:
    def __init__(self, *, clock: Clock, audit: AuditWriter, keys: MfaKeys, auth_throttle_hmac_key: bytes,
                 webauthn: WebAuthnRelyingParty | None = None) -> None:
        self.clock = clock
        self.audit = audit
        self.keys = keys
        self._throttle_key = auth_throttle_hmac_key
        self.webauthn = webauthn  # None: no trusted origin can host a credential, WebAuthn is not offered

    # ----- helpers ---------------------------------------------------------------------------------------------------
    def _locked_session(self, db: DbSession, authenticated) -> Session:
        """Lock order (security review S-04): the account row first, then the session - the same order as login, the
        administrative status change and the MFA reset - so concurrent operations on one account never deadlock."""
        db.get(User, authenticated.user.id, with_for_update=True, populate_existing=True)
        session = db.get(Session, authenticated.session.id, with_for_update=True, populate_existing=True)
        # C02.1 (C02-EXT-02): a request that authenticated with a token the session no longer has (rotated by a completion
        # committed meanwhile) must not act on the now complete session.
        if session is None or not hmac.compare_digest(session.token_hash, authenticated.presented_token_digest):
            raise UnauthenticatedError()
        return session

    def _bucket_hash(self, user: User) -> bytes:
        return hash_auth_throttle(f"mfa:{user.public_id}", None, key=self._throttle_key)

    def _gate(self, db: DbSession, user: User):
        """Lock the per-user MFA bucket; returns (hash, row, blocked)."""
        bucket = self._bucket_hash(user)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(bucket[:8], "big", signed=True)})
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.bucket_hash == bucket).with_for_update())
        now = self.clock.now()
        blocked = row is not None and row.window_end > now and row.attempt_count >= MFA_FAILURE_BUDGET
        return bucket, row, blocked

    def _refuse_blocked(self, db: DbSession, session: Session, row: AuthThrottle) -> None:
        """A request refused by an already exhausted budget: the pending session ends and the refusal is aggregated in
        the bucket (count, first/last) instead of one audit row per request (ADR-039 §2)."""
        now = self.clock.now()
        if session.mfa_state != "SATISFIED":
            session.revoked_at = now
        row.blocked_count = min((row.blocked_count or 0) + 1, 32767)
        row.first_blocked_at = row.first_blocked_at or now
        row.last_blocked_at = now

    def _lock_out(self, db: DbSession, session: Session, user: User, request_id: str | None, client_host: str | None):
        session.revoked_at = self.clock.now()
        self.audit.append(
            db, event_code="AUTH_THROTTLE_ACTIVATED", outcome="DENIED", actor_user_id=user.id,
            actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
            request_id=request_id, source_ip=client_host, metadata={"blocking_layer": "MFA", "reason_code": "MFA_BUDGET"},
        )

    def _record_failure(self, db, *, bucket, row, session, user, method, request_id, client_host) -> bool:
        """Count one failed second factor; returns True when the budget is now exhausted (session revoked)."""
        now = self.clock.now()
        if row is None:
            row = AuthThrottle(bucket_hash=bucket, attempt_count=1, window_started_at=now, window_end=now + MFA_WINDOW)
            db.add(row)
        elif row.window_end <= now:
            row.attempt_count, row.window_started_at, row.window_end = 1, now, now + MFA_WINDOW
            row.blocked_count, row.first_blocked_at, row.last_blocked_at = 0, None, None
        else:
            row.attempt_count += 1
        self.audit.append(
            db, event_code="MFA_CHALLENGE_FAILED", outcome="FAILURE", actor_user_id=user.id, actor_session_id=session.id,
            target_type="User", target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
            metadata={"reason_code": method},
        )
        db.flush()
        if row.attempt_count >= MFA_FAILURE_BUDGET:
            self._lock_out(db, session, user, request_id, client_host)
            return True
        return False

    def _accept_totp(self, factor: MfaFactor, code: str) -> bool:
        """RFC 6238 check over the previous, current and next step; a step <= the last accepted one is a replay."""
        digits = "".join(ch for ch in code if ch in "0123456789")
        if len(digits) != 6:
            return False
        secret = decrypt_seed(self.keys.seed_key, factor.totp_seed_ciphertext, owner=str(factor.public_id).encode())
        totp = pyotp.TOTP(secret, interval=TOTP_INTERVAL)
        current = int(self.clock.now().timestamp()) // TOTP_INTERVAL
        for step in (current - 1, current, current + 1):
            if factor.totp_last_step is not None and step <= factor.totp_last_step:
                continue
            if hmac.compare_digest(totp.at(step * TOTP_INTERVAL), digits):
                factor.totp_last_step = step
                factor.last_used_at = self.clock.now()
                return True
        return False

    def _complete(self, db, *, session: Session, user: User, client_host, request_id) -> str | None:
        """Pending -> SATISFIED: normal lifetimes, LOGIN_SUCCESS, password and MFA buckets reset (ADR-042 D4/D5), and a
        new session token and CSRF token (C02.1, C02-EXT-02). Returns the new raw token for the response cookie.

        C04.1 F34: a PATIENT without an ACTIVE portal link gets no application session. The pending session is revoked,
        the denial is audited and None is returned; the caller raises PORTAL_ACCESS_UNAVAILABLE after the commit, so the
        consumed second factor (TOTP step, recovery code) stays consumed."""
        now = self.clock.now()
        from app.v2.identity.service import PATIENT_LINK_NOT_ACTIVE, patient_portal_link_active, session_lifetimes

        role = db.get(Role, select_role_id(db, session))
        if not patient_portal_link_active(db, user.id, role.code):
            session.revoked_at = now
            self.audit.append(
                db, event_code="LOGIN_FAILED", outcome="DENIED", actor_user_id=user.id, actor_session_id=session.id,
                active_role_code=role.code, target_type="User", target_public_id=user.public_id,
                request_id=request_id, source_ip=client_host, metadata={"reason_code": PATIENT_LINK_NOT_ACTIVE},
            )
            return None
        idle, absolute = session_lifetimes(role.code)
        raw_token, session.token_hash = issue_secret()
        session.csrf_token, _ = issue_secret()
        session.mfa_state = "SATISFIED"
        session.mfa_verified_at = now
        session.last_seen_at = now
        session.absolute_expires_at = now + absolute
        session.idle_expires_at = now + idle
        db.execute(delete(AuthThrottle).where(AuthThrottle.bucket_hash.in_([
            hash_auth_throttle(user.normalized_email, client_host, key=self._throttle_key),
            self._bucket_hash(user),
        ])))
        self.audit.append(
            db, event_code="LOGIN_SUCCESS", outcome="SUCCESS", actor_user_id=user.id, actor_session_id=session.id,
            active_role_code=role.code, target_type="User", target_public_id=user.public_id,
            request_id=request_id, source_ip=client_host,
        )
        return raw_token

    def _new_recovery_codes(self, db, user: User) -> list[str]:
        now = self.clock.now()
        db.execute(update(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None))
                   .values(used_at=now))
        codes = generate_recovery_codes()
        for code in codes:
            db.add(MfaRecoveryCode(user_id=user.id, code_hash=hash_recovery_code(self.keys.recovery_key, code), created_at=now))
        return codes

    def require_recent_authentication(self, session: Session) -> None:
        """Step-up for factor changes in an application session (ADR-042 D8): the last strong authentication of the
        session (second factor, or the password for an account without factors) must be at most 10 minutes old.
        Also required of an administrator before the assisted reset of another account (C02.1, C02-EXT-01).
        ENROLLMENT sessions are short-lived by construction and are not concerned."""
        if session.mfa_state != "SATISFIED":
            return
        authenticated_at = session.mfa_verified_at or session.created_at
        if self.clock.now() - authenticated_at > RECENT_AUTHENTICATION:
            raise ReauthenticationRequiredError()

    def _end_other_sessions(self, db, *, user: User, keep: Session) -> int:
        """A factor change ends every other live session of the account (ADR-042 D8)."""
        sessions = db.scalars(select(Session).where(
            Session.user_id == user.id, Session.id != keep.id, Session.revoked_at.is_(None)
        ).order_by(Session.id).with_for_update()).all()  # C04.1 review C041-S1: one row order for every locker
        now = self.clock.now()
        for other in sessions:
            other.revoked_at = now
        return len(sessions)

    def _enrolled(self, db, *, session: Session, user: User, bucket: bytes, kind: str,
                  client_host, request_id) -> Enrolment:
        """Common tail of a successful enrolment: audit, first recovery codes, completion of an ENROLLMENT session."""
        ended = self._end_other_sessions(db, user=user, keep=session)
        self.audit.append(
            db, event_code="MFA_FACTOR_ENROLLED", outcome="SUCCESS", actor_user_id=user.id,
            actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
            request_id=request_id, source_ip=client_host, metadata={"reason_code": kind, "session_count": ended},
        )
        unused = db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(
            MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None)))
        codes = [] if unused else self._new_recovery_codes(db, user)
        if session.mfa_state == "ENROLLMENT":
            token = self._complete(db, session=session, user=user, client_host=client_host, request_id=request_id)
            return Enrolment(codes, token)
        db.execute(delete(AuthThrottle).where(AuthThrottle.bucket_hash == bucket))
        return Enrolment(codes, None)  # a factor added in an application session is no authentication-level change

    def _relying_party(self) -> WebAuthnRelyingParty:
        if self.webauthn is None:
            raise InvalidStateError()
        return self.webauthn

    def _issue_challenge(self, db, *, session: Session, user: User, purpose: str) -> bytes:
        """A new challenge supersedes the session's live ones for the same ceremony (only the latest is valid)."""
        now = self.clock.now()
        db.execute(update(MfaChallenge).where(
            MfaChallenge.session_id == session.id, MfaChallenge.purpose == purpose, MfaChallenge.consumed_at.is_(None)
        ).values(consumed_at=now))
        challenge = secrets.token_bytes(32)
        db.add(MfaChallenge(session_id=session.id, user_id=user.id, purpose=purpose, challenge=challenge,
                            created_at=now, expires_at=now + WEBAUTHN_CHALLENGE_TTL))
        return challenge

    def _take_challenge(self, db, *, session: Session, purpose: str) -> bytes | None:
        """Consume the session's live challenge (single use whatever the outcome); None when missing or expired."""
        now = self.clock.now()
        row = db.scalar(select(MfaChallenge).where(
            MfaChallenge.session_id == session.id, MfaChallenge.purpose == purpose, MfaChallenge.consumed_at.is_(None)
        ).order_by(MfaChallenge.id.desc()).limit(1).with_for_update())
        if row is None:
            return None
        row.consumed_at = now
        return row.challenge if row.expires_at > now else None

    # ----- TOTP enrolment --------------------------------------------------------------------------------------------
    def enroll_totp(self, db: DbSession, *, authenticated, label: str | None) -> dict[str, object]:
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state not in ("ENROLLMENT", "SATISFIED"):
                raise InvalidStateError()  # an existing factor must be verified first
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id)
            now = self.clock.now()
            db.execute(update(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.kind == "TOTP",
                                               MfaFactor.status == "PENDING").values(status="REVOKED", revoked_at=now))
            secret = pyotp.random_base32()
            factor = MfaFactor(public_id=new_public_id(), user_id=user.id, kind="TOTP", status="PENDING",
                               label=(label or "App di autenticazione")[:80], created_at=now)
            factor.totp_seed_ciphertext = encrypt_seed(self.keys.seed_key, secret, owner=str(factor.public_id).encode())
            db.add(factor)
            uri = pyotp.TOTP(secret, interval=TOTP_INTERVAL).provisioning_uri(name=user.email, issuer_name=TOTP_ISSUER)
            qr = segno.make(uri, error="m").svg_data_uri(scale=5, border=2)
            return {"factor_public_id": str(factor.public_id), "secret": secret, "otpauth_uri": uri, "qr_svg_data_uri": qr}

    def confirm_totp(self, db: DbSession, *, authenticated, factor_public_id: UUID, code: str,
                     client_host: str | None, request_id: str | None) -> Enrolment:
        failure: Exception | None = None
        result = Enrolment([], None)
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state not in ("ENROLLMENT", "SATISFIED"):
                raise InvalidStateError()
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id, with_for_update=True)
            bucket, row, blocked = self._gate(db, user)
            factor = db.scalar(select(MfaFactor).where(MfaFactor.public_id == factor_public_id,
                                                       MfaFactor.user_id == user.id).with_for_update())
            if factor is None or factor.kind != "TOTP" or factor.status != "PENDING":
                raise ResourceNotFoundError()
            if blocked:
                self._refuse_blocked(db, session, row)
                failure = RateLimitedError()
            elif not self._accept_totp(factor, code):
                exhausted = self._record_failure(db, bucket=bucket, row=row, session=session, user=user, method="TOTP",
                                                 request_id=request_id, client_host=client_host)
                failure = RateLimitedError() if exhausted else MfaCodeInvalidError()
            else:
                now = self.clock.now()
                factor.status, factor.activated_at, factor.version = "ACTIVE", now, factor.version + 1
                result = self._enrolled(db, session=session, user=user, bucket=bucket, kind="TOTP",
                                        client_host=client_host, request_id=request_id)
        if failure is not None:
            raise failure
        return result

    # ----- WebAuthn registration ---------------------------------------------------------------------------------------
    def webauthn_registration_options(self, db: DbSession, *, authenticated) -> dict[str, Any]:
        party = self._relying_party()
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state not in ("ENROLLMENT", "SATISFIED"):
                raise InvalidStateError()
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id)
            registered = db.scalars(select(MfaFactor.credential_id).where(
                MfaFactor.user_id == user.id, MfaFactor.kind == "WEBAUTHN", MfaFactor.status == "ACTIVE"))
            options = generate_registration_options(
                rp_id=party.rp_id, rp_name=WEBAUTHN_RP_NAME,
                user_id=user.public_id.bytes, user_name=user.email, user_display_name=user.email,
                challenge=self._issue_challenge(db, session=session, user=user, purpose="WEBAUTHN_REGISTRATION"),
                timeout=int(WEBAUTHN_CHALLENGE_TTL.total_seconds() * 1000),
                attestation=AttestationConveyancePreference.NONE,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.REQUIRED,
                    user_verification=UserVerificationRequirement.PREFERRED,
                ),
                exclude_credentials=[PublicKeyCredentialDescriptor(id=credential) for credential in registered],
            )
        return json.loads(options_to_json(options))

    def webauthn_register(self, db: DbSession, *, authenticated, credential: dict[str, Any], label: str | None,
                          client_host: str | None, request_id: str | None) -> Enrolment:
        party = self._relying_party()
        failure: Exception | None = None
        result = Enrolment([], None)
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state not in ("ENROLLMENT", "SATISFIED"):
                raise InvalidStateError()
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id, with_for_update=True)
            bucket, row, blocked = self._gate(db, user)
            challenge = self._take_challenge(db, session=session, purpose="WEBAUTHN_REGISTRATION")
            if blocked:
                self._refuse_blocked(db, session, row)
                failure = RateLimitedError()
            elif challenge is None:
                failure = InvalidTokenError()
            else:
                try:
                    verified = verify_registration_response(
                        credential=credential, expected_challenge=challenge, expected_rp_id=party.rp_id,
                        expected_origin=sorted(party.origins), require_user_verification=False,
                    )
                except WebAuthnException:
                    verified = None
                if verified is not None and db.scalar(select(MfaFactor.id).where(
                        MfaFactor.credential_id == verified.credential_id)) is not None:
                    failure = InvalidStateError()  # credential already registered (to this or another account)
                elif verified is None:
                    exhausted = self._record_failure(db, bucket=bucket, row=row, session=session, user=user,
                                                     method="WEBAUTHN", request_id=request_id, client_host=client_host)
                    failure = RateLimitedError() if exhausted else MfaCodeInvalidError()
                else:
                    now = self.clock.now()
                    transports = credential.get("response", {}).get("transports") or []
                    known = sorted({t for t in transports if isinstance(t, str) and t in WEBAUTHN_TRANSPORTS})
                    db.add(MfaFactor(
                        user_id=user.id, kind="WEBAUTHN", status="ACTIVE", label=(label or "Passkey")[:80],
                        credential_id=verified.credential_id, credential_public_key=verified.credential_public_key,
                        sign_count=verified.sign_count, transports=",".join(known) or None,
                        created_at=now, activated_at=now,
                    ))
                    db.flush()
                    result = self._enrolled(db, session=session, user=user, bucket=bucket, kind="WEBAUTHN",
                                            client_host=client_host, request_id=request_id)
        if failure is not None:
            raise failure
        return result

    # ----- WebAuthn authentication (second factor of a CHALLENGE session) -----------------------------------------
    def webauthn_authentication_options(self, db: DbSession, *, authenticated) -> dict[str, Any]:
        party = self._relying_party()
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state != "CHALLENGE":
                raise InvalidStateError()
            user = db.get(User, authenticated.user.id)
            credentials = list(db.scalars(select(MfaFactor.credential_id).where(
                MfaFactor.user_id == user.id, MfaFactor.kind == "WEBAUTHN", MfaFactor.status == "ACTIVE"
            ).order_by(MfaFactor.id)))
            if not credentials:
                raise InvalidStateError()
            options = generate_authentication_options(
                rp_id=party.rp_id,
                challenge=self._issue_challenge(db, session=session, user=user, purpose="WEBAUTHN_AUTHENTICATION"),
                timeout=int(WEBAUTHN_CHALLENGE_TTL.total_seconds() * 1000),
                allow_credentials=[PublicKeyCredentialDescriptor(id=credential) for credential in credentials],
                user_verification=UserVerificationRequirement.PREFERRED,
            )
        return json.loads(options_to_json(options))

    def _find_credential(self, db, *, user: User, credential: dict[str, Any]) -> MfaFactor | None:
        raw_id = credential.get("rawId") if isinstance(credential, dict) else None
        if not isinstance(raw_id, str):
            return None
        try:
            credential_id = base64url_to_bytes(raw_id)
        except ValueError:
            return None
        return db.scalar(select(MfaFactor).where(
            MfaFactor.user_id == user.id, MfaFactor.kind == "WEBAUTHN", MfaFactor.status == "ACTIVE",
            MfaFactor.credential_id == credential_id,
        ).with_for_update())

    def _accept_assertion(self, factor: MfaFactor | None, credential: dict[str, Any], challenge: bytes) -> bool:
        if factor is None:
            return False
        party = self._relying_party()
        try:
            verified = verify_authentication_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=party.rp_id,
                expected_origin=sorted(party.origins), credential_public_key=factor.credential_public_key,
                credential_current_sign_count=factor.sign_count, require_user_verification=False,
            )
        except WebAuthnException:
            return False
        factor.sign_count = verified.new_sign_count
        factor.last_used_at = self.clock.now()
        return True

    def webauthn_verify(self, db: DbSession, *, authenticated, credential: dict[str, Any],
                        client_host: str | None, request_id: str | None) -> str:
        """Completes a CHALLENGE session with a passkey; returns the regenerated session token."""
        self._relying_party()
        failure: Exception | None = None
        token: str | None = None
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state != "CHALLENGE":
                raise InvalidStateError()
            user = db.get(User, authenticated.user.id, with_for_update=True)
            bucket, row, blocked = self._gate(db, user)
            challenge = self._take_challenge(db, session=session, purpose="WEBAUTHN_AUTHENTICATION")
            if blocked:
                self._refuse_blocked(db, session, row)
                failure = RateLimitedError()
            elif challenge is None:
                failure = InvalidTokenError()
            elif not self._accept_assertion(self._find_credential(db, user=user, credential=credential),
                                            credential, challenge):
                exhausted = self._record_failure(db, bucket=bucket, row=row, session=session, user=user,
                                                 method="WEBAUTHN", request_id=request_id, client_host=client_host)
                failure = RateLimitedError() if exhausted else MfaCodeInvalidError()
            else:
                self.audit.append(
                    db, event_code="MFA_CHALLENGE_SUCCEEDED", outcome="SUCCESS", actor_user_id=user.id,
                    actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
                    request_id=request_id, source_ip=client_host, metadata={"reason_code": "WEBAUTHN"},
                )
                token = self._complete(db, session=session, user=user, client_host=client_host, request_id=request_id)
                if token is None:
                    failure = PortalAccessUnavailableError()
        if failure is not None:
            raise failure
        assert token is not None
        return token

    # ----- factor management (application sessions only) -------------------------------------------------------------
    def factors(self, db: DbSession, *, authenticated) -> dict[str, Any]:
        """The account's active factors (no secret, key or credential material) and the recovery-code balance."""
        from app.v2.identity.service import MFA_REQUIRED_ROLE_CODES

        def stamp(value):
            return None if value is None else value.isoformat()

        with db.begin():
            rows = db.scalars(select(MfaFactor).where(
                MfaFactor.user_id == authenticated.user.id, MfaFactor.status == "ACTIVE"
            ).order_by(MfaFactor.id)).all()
            remaining = db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(
                MfaRecoveryCode.user_id == authenticated.user.id, MfaRecoveryCode.used_at.is_(None)))
        return {
            "factors": [{
                "public_id": str(row.public_id), "kind": row.kind, "label": row.label, "status": row.status,
                "created_at": stamp(row.created_at), "activated_at": stamp(row.activated_at),
                "last_used_at": stamp(row.last_used_at),
            } for row in rows],
            "recovery_codes_remaining": remaining,
            "required": authenticated.role.code in MFA_REQUIRED_ROLE_CODES,
            "webauthn_available": self.webauthn is not None,
        }

    def revoke_factor(self, db: DbSession, *, authenticated, factor_public_id: UUID,
                      client_host: str | None, request_id: str | None) -> None:
        from app.v2.identity.service import MFA_REQUIRED_ROLE_CODES

        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None:
                raise InvalidStateError()  # revoked concurrently after authentication (review S-06)
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id, with_for_update=True)
            active = db.scalars(select(MfaFactor).where(
                MfaFactor.user_id == user.id, MfaFactor.status == "ACTIVE"
            ).order_by(MfaFactor.id).with_for_update()).all()
            factor = next((row for row in active if row.public_id == factor_public_id), None)
            if factor is None:
                raise ResourceNotFoundError()
            if len(active) == 1 and authenticated.role.code in MFA_REQUIRED_ROLE_CODES:
                raise MfaLastFactorError()
            now = self.clock.now()
            factor.status, factor.revoked_at, factor.version = "REVOKED", now, factor.version + 1
            if len(active) == 1:  # no factor left (PATIENT): its recovery codes would be meaningless
                db.execute(update(MfaRecoveryCode).where(
                    MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None)).values(used_at=now))
            ended = self._end_other_sessions(db, user=user, keep=session)
            self.audit.append(
                db, event_code="MFA_FACTOR_REVOKED", outcome="SUCCESS", actor_user_id=user.id,
                actor_session_id=session.id, active_role_code=authenticated.role.code, target_type="User",
                target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                metadata={"reason_code": factor.kind, "session_count": ended},
            )

    def regenerate_recovery_codes(self, db: DbSession, *, authenticated,
                                  client_host: str | None, request_id: str | None) -> list[str]:
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None:
                raise InvalidStateError()  # revoked concurrently after authentication (review S-06)
            self.require_recent_authentication(session)
            user = db.get(User, authenticated.user.id, with_for_update=True)
            if db.scalar(select(MfaFactor.id).where(MfaFactor.user_id == user.id, MfaFactor.status == "ACTIVE")
                         .limit(1)) is None:
                raise InvalidStateError()  # recovery codes back up a factor; there is none
            codes = self._new_recovery_codes(db, user)
            self.audit.append(
                db, event_code="MFA_RECOVERY_CODES_REGENERATED", outcome="SUCCESS", actor_user_id=user.id,
                actor_session_id=session.id, active_role_code=authenticated.role.code, target_type="User",
                target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
            )
        return codes

    def reset_user_factors(self, db: DbSession, *, user: User) -> int:
        """Assisted recovery (ADR-040): revoke every factor and recovery code and every session of the account, in the
        caller's transaction. The next login of a staff account is an ENROLLMENT session. Returns the session count."""
        now = self.clock.now()
        db.execute(update(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status != "REVOKED")
                   .values(status="REVOKED", revoked_at=now, version=MfaFactor.version + 1))
        db.execute(update(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None))
                   .values(used_at=now))
        db.execute(update(MfaChallenge).where(MfaChallenge.user_id == user.id, MfaChallenge.consumed_at.is_(None))
                   .values(consumed_at=now))
        sessions = db.scalars(select(Session).where(Session.user_id == user.id, Session.revoked_at.is_(None))
                              .with_for_update()).all()
        for session in sessions:
            session.revoked_at = now
        return len(sessions)

    # ----- challenge ------------------------------------------------------------------------------------------------
    def verify(self, db: DbSession, *, authenticated, method: str, code: str,
               client_host: str | None, request_id: str | None) -> str:
        """Completes a CHALLENGE session with a TOTP or recovery code; returns the regenerated session token."""
        failure: Exception | None = None
        token: str | None = None
        with db.begin():
            session = self._locked_session(db, authenticated)
            if session.revoked_at is not None or session.mfa_state != "CHALLENGE":
                raise InvalidStateError()
            user = db.get(User, authenticated.user.id, with_for_update=True)
            bucket, row, blocked = self._gate(db, user)
            ok = False
            if blocked:
                self._refuse_blocked(db, session, row)
                failure = RateLimitedError()
            elif method == "TOTP":
                factors = list(db.scalars(select(MfaFactor).where(
                    MfaFactor.user_id == user.id, MfaFactor.kind == "TOTP", MfaFactor.status == "ACTIVE"
                ).order_by(MfaFactor.id).with_for_update()))
                ok = any(self._accept_totp(factor, code) for factor in factors)
            elif method == "RECOVERY_CODE":
                recovery = db.scalar(select(MfaRecoveryCode).where(
                    MfaRecoveryCode.user_id == user.id,
                    MfaRecoveryCode.code_hash == hash_recovery_code(self.keys.recovery_key, code),
                    MfaRecoveryCode.used_at.is_(None),
                ).with_for_update())
                if recovery is not None:
                    recovery.used_at = self.clock.now()
                    ok = True
                    self.audit.append(
                        db, event_code="MFA_RECOVERY_CODE_USED", outcome="SUCCESS", actor_user_id=user.id,
                        actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
                        request_id=request_id, source_ip=client_host,
                    )
            if failure is None and not ok:
                exhausted = self._record_failure(db, bucket=bucket, row=row, session=session, user=user, method=method,
                                                 request_id=request_id, client_host=client_host)
                failure = RateLimitedError() if exhausted else MfaCodeInvalidError()
            elif failure is None:
                self.audit.append(
                    db, event_code="MFA_CHALLENGE_SUCCEEDED", outcome="SUCCESS", actor_user_id=user.id,
                    actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
                    request_id=request_id, source_ip=client_host, metadata={"reason_code": method},
                )
                token = self._complete(db, session=session, user=user, client_host=client_host, request_id=request_id)
                if token is None:
                    failure = PortalAccessUnavailableError()
        if failure is not None:
            raise failure
        assert token is not None
        return token


def select_role_id(db: DbSession, session: Session) -> int:
    from app.v2.identity.models import UserRole

    return db.scalar(select(UserRole.role_id).where(UserRole.id == session.active_user_role_id))
