"""Verified alternative login path (C02, ADR-040, ADR-042 D6; Lotto 3 backlog L3-BL-LOCK).

While the (identifier, client) password bucket of ADR-039 blocks an account - for instance because a third party behind
the same NAT keeps failing - the correct password alone still never opens a session (SEC-03). This path opens one only
when a strong second factor is verified in the same request, and it never touches the blocked password bucket.

- Passkey variant: the discoverable assertion is verified first (server challenge, signature, counter, user handle);
  only then is the password checked, against an `alt-passkey` budget keyed on the VERIFIED credential owner, so only
  the holder of that authenticator can spend it (an e-mail naming another account counts against the owner).
  A third party without the authenticator cannot block it -> robust.
- Code variant (TOTP or recovery code): the code is checked first, then the password, against an `alt-code` budget per
  account. A third party who knows the e-mail can exhaust that budget with wrong codes -> documented PARTIAL.
  C02.1 (C02-EXT-03): a recovery code is spent only when the whole sign-in succeeds (password, e-mail, single active
  role, account context), so a mistyped password no longer burns a one-time code; every attempt that reaches the
  account checks costs one password verification (a dummy hash when the code or the account is unknown), so the
  response time does not reveal whether a code is valid. A matching TOTP step is still recorded at once (anti-replay of
  an observed code; the next step is accepted 30 seconds later).
Every failure answers the same generic 401 (no oracle distinguishing a wrong code from a wrong password).
"""

from __future__ import annotations

import json
import secrets
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session as DbSession
from webauthn import generate_authentication_options, options_to_json
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.structs import UserVerificationRequirement

from app.v2.identity.errors import (
    InvalidTokenError, PortalAccessUnavailableError, RateLimitedError, UnauthenticatedError,
)
from app.v2.identity.mfa import WEBAUTHN_CHALLENGE_TTL, MfaService
from app.v2.identity.mfa_crypto import hash_recovery_code
from app.v2.identity.models import AuthThrottle, MfaChallenge, MfaFactor, MfaRecoveryCode, Session, User
from app.v2.identity.security import EmailPolicyError, hash_auth_throttle, issue_secret, normalize_email
from app.v2.identity.service import (
    PATIENT_LINK_NOT_ACTIVE, IdentityService, LoginResult, _storable_identifier, account_context,
    patient_portal_link_active, session_lifetimes,
)

ALTERNATIVE_FAILURE_BUDGET = 5
ALTERNATIVE_WINDOW = timedelta(minutes=15)


def _lookup(email: str) -> str:
    try:
        return normalize_email(email).lookup_key
    except EmailPolicyError:
        return email.strip().casefold()


class AlternativeLoginService:
    def __init__(self, *, identity: IdentityService, mfa: MfaService) -> None:
        self.identity = identity
        self.mfa = mfa
        self.clock = identity.clock
        self.audit = identity.audit
        self._throttle_key = identity.auth_throttle_hmac_key

    # ----- budget -----------------------------------------------------------------------------------------------------
    def _gate(self, db: DbSession, scope: str, lookup: str) -> tuple[bytes, AuthThrottle | None, bool]:
        bucket = hash_auth_throttle(f"{scope}:{lookup}", None, key=self._throttle_key)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(bucket[:8], "big", signed=True)})
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.bucket_hash == bucket).with_for_update())
        blocked = row is not None and row.window_end > self.clock.now() and row.attempt_count >= ALTERNATIVE_FAILURE_BUDGET
        return bucket, row, blocked

    def _fail(self, db: DbSession, *, bucket: bytes, row: AuthThrottle | None, user: User | None, scope: str,
              client_host: str | None, request_id: str | None, reason_code: str | None = None) -> Exception:
        """`reason_code` overrides the internal audit reason only (never the response, never the bucket)."""
        now = self.clock.now()
        if row is None:
            row = AuthThrottle(bucket_hash=bucket, attempt_count=1, window_started_at=now, window_end=now + ALTERNATIVE_WINDOW)
            db.add(row)
        elif row.window_end <= now:
            row.attempt_count, row.window_started_at, row.window_end = 1, now, now + ALTERNATIVE_WINDOW
            row.blocked_count, row.first_blocked_at, row.last_blocked_at = 0, None, None
        else:
            row.attempt_count += 1
        self.audit.append(
            db, event_code="LOGIN_FAILED", outcome="FAILURE", actor_user_id=user.id if user else None,
            target_type="User" if user else None, target_public_id=user.public_id if user else None,
            request_id=request_id, source_ip=client_host,
            metadata={"failure_category": "INVALID_CREDENTIALS",
                      "reason_code": reason_code or scope.upper().replace("-", "_")},
        )
        if row.attempt_count == ALTERNATIVE_FAILURE_BUDGET:
            self.audit.append(
                db, event_code="AUTH_THROTTLE_ACTIVATED", outcome="DENIED", actor_user_id=user.id if user else None,
                target_type="User" if user else None, target_public_id=user.public_id if user else None,
                request_id=request_id, source_ip=client_host,
                metadata={"failure_category": "RATE_LIMITED", "blocking_layer": "ALTERNATIVE",
                          "reason_code": scope.upper().replace("-", "_")},
            )
        db.flush()
        return RateLimitedError() if row.attempt_count >= ALTERNATIVE_FAILURE_BUDGET else UnauthenticatedError()

    # ----- password check and session, once the strong factor is verified --------------------------------------------
    def _finish(self, db: DbSession, *, scope: str, budget_key: str, lookup: str, user: User, password: str,
                requested_context: str, method: str, client_host: str | None, request_id: str | None,
                recovery: MfaRecoveryCode | None = None,
                failure_reason: str | None = None) -> tuple[Exception | None, LoginResult | None]:
        bucket, row, blocked = self._gate(db, scope, budget_key)
        if blocked:
            return RateLimitedError(), None
        verified, replacement = (False, None)
        if user.password_hash:
            verified, replacement = self.identity.passwords.verify_and_update(password, user.password_hash)
        else:
            self.identity.passwords.dummy_verify(password)
        now = self.clock.now()
        rows = self.identity._roles(db, user.id, now) if verified and user.status == "ACTIVE" else []
        if (user.normalized_email != lookup or len(rows) != 1
                or account_context(rows[0][1].code) != requested_context):
            return self._fail(db, bucket=bucket, row=row, user=user, scope=scope, client_host=client_host,
                              request_id=request_id, reason_code=failure_reason), None
        link, role = rows[0]
        if not patient_portal_link_active(db, user.id, role.code):
            # C04.1 F34: both factors verified, no ACTIVE portal link. No session; the throttle bucket is untouched.
            self.audit.append(
                db, event_code="LOGIN_FAILED", outcome="DENIED", actor_user_id=user.id, active_role_code=role.code,
                target_type="User", target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                metadata={"reason_code": PATIENT_LINK_NOT_ACTIVE},
            )
            return PortalAccessUnavailableError(), None
        if recovery is not None:  # C02.1: spent only now, with every other check passed
            self._spend_recovery_code(db, user=user, recovery=recovery, client_host=client_host, request_id=request_id)
        if replacement is not None:
            user.password_hash, user.version, user.updated_at = replacement, user.version + 1, now
        idle, absolute = session_lifetimes(role.code)
        raw_token, token_hash = issue_secret()
        csrf_token, _ = issue_secret()
        session = Session(user_id=user.id, active_user_role_id=link.id, token_hash=token_hash, csrf_token=csrf_token,
                          created_at=now, last_seen_at=now, idle_expires_at=now + idle, absolute_expires_at=now + absolute,
                          mfa_state="SATISFIED", mfa_verified_at=now)
        db.add(session)
        db.flush()
        db.execute(delete(AuthThrottle).where(AuthThrottle.bucket_hash == bucket))
        for code in ("LOGIN_VERIFIED_ALTERNATIVE", "LOGIN_SUCCESS"):
            self.audit.append(
                db, event_code=code, outcome="SUCCESS", actor_user_id=user.id, actor_session_id=session.id,
                active_role_code=role.code, target_type="User", target_public_id=user.public_id,
                request_id=request_id, source_ip=client_host, metadata={"reason_code": method},
            )
        context = self.identity._session_context(session, user, link, role, rows)
        return None, LoginResult(context=context, raw_session_token=raw_token, mfa_state="SATISFIED")

    # ----- passkey variant ------------------------------------------------------------------------------------------
    def passkey_options(self, db: DbSession) -> dict[str, Any]:
        """Challenge for a discoverable assertion (no account named, so no enumeration); single use, 5 minutes."""
        party = self.mfa._relying_party()
        now = self.clock.now()
        challenge = secrets.token_bytes(32)
        with db.begin():
            row = MfaChallenge(purpose="WEBAUTHN_ALTERNATIVE", challenge=challenge, created_at=now,
                               expires_at=now + WEBAUTHN_CHALLENGE_TTL)
            db.add(row)
            db.flush()
            public_id = row.public_id
        options = generate_authentication_options(
            rp_id=party.rp_id, challenge=challenge, timeout=int(WEBAUTHN_CHALLENGE_TTL.total_seconds() * 1000),
            allow_credentials=[], user_verification=UserVerificationRequirement.PREFERRED,
        )
        public_key = json.loads(options_to_json(options))
        public_key.setdefault("allowCredentials", [])
        return {"challenge_id": str(public_id), "public_key": public_key}

    def login_with_passkey(self, db: DbSession, *, email: str, password: str, requested_context: str,
                           challenge_id: UUID, credential: dict[str, Any],
                           client_host: str | None, request_id: str | None) -> LoginResult:
        self.mfa._relying_party()
        lookup = _lookup(email)
        failure: Exception | None = None
        result: LoginResult | None = None
        with db.begin():
            now = self.clock.now()
            challenge = db.scalar(select(MfaChallenge).where(
                MfaChallenge.public_id == challenge_id, MfaChallenge.purpose == "WEBAUTHN_ALTERNATIVE",
                MfaChallenge.consumed_at.is_(None),
            ).with_for_update())
            if challenge is not None:
                challenge.consumed_at = now  # single use, whatever the outcome
            if challenge is None or challenge.expires_at <= now:
                failure = InvalidTokenError()
            else:
                factor = self._credential_factor(db, credential)
                user = db.get(User, factor.user_id, with_for_update=True) if factor is not None else None
                if user is None or not self._handle_matches(credential, user) or not self.mfa._accept_assertion(
                        factor, credential, challenge.challenge):
                    failure = UnauthenticatedError()
                else:
                    # budget of the VERIFIED credential owner: another account holder sending her own valid assertion
                    # with the victim's e-mail only spends her own budget (the e-mail mismatch fails in _finish)
                    failure, result = self._finish(db, scope="alt-passkey", budget_key=str(user.public_id), lookup=lookup,
                                                   user=user, password=password, requested_context=requested_context,
                                                   method="WEBAUTHN", client_host=client_host, request_id=request_id)
        if failure is not None:
            raise failure
        assert result is not None
        return result

    @staticmethod
    def _handle_matches(credential: dict[str, Any], user: User) -> bool:
        """A discoverable assertion must carry the user handle given at registration (the account public id)."""
        response = credential.get("response") if isinstance(credential, dict) else None
        handle = response.get("userHandle") if isinstance(response, dict) else None
        return isinstance(handle, str) and secrets.compare_digest(handle, bytes_to_base64url(user.public_id.bytes))

    @staticmethod
    def _credential_factor(db: DbSession, credential: dict[str, Any]) -> MfaFactor | None:
        from webauthn import base64url_to_bytes

        raw_id = credential.get("rawId") if isinstance(credential, dict) else None
        if not isinstance(raw_id, str):
            return None
        try:
            credential_id = base64url_to_bytes(raw_id)
        except ValueError:
            return None
        return db.scalar(select(MfaFactor).where(
            MfaFactor.credential_id == credential_id, MfaFactor.kind == "WEBAUTHN", MfaFactor.status == "ACTIVE",
        ).with_for_update())

    # ----- code variant (TOTP or recovery code) -----------------------------------------------------------------------
    def login_with_code(self, db: DbSession, *, email: str, password: str, requested_context: str, method: str,
                        code: str, client_host: str | None, request_id: str | None) -> LoginResult:
        lookup = _lookup(email)
        failure: Exception | None = None
        result: LoginResult | None = None
        with db.begin():
            bucket, row, blocked = self._gate(db, "alt-code", lookup)
            if blocked:
                failure = RateLimitedError()
            else:
                # S-05: an identifier that cannot be stored (e.g. NUL) is an ordinary failure, as in the password login
                user = (db.scalar(select(User).where(User.normalized_email == lookup).with_for_update())
                        if _storable_identifier(lookup) else None)
                # S-02: while the account's MFA budget is exhausted, the code variant is closed too (read-only check:
                # failures here are not charged to that budget, so a third party cannot lock the normal challenge)
                mfa_blocked = user is not None and self.mfa._gate(db, user)[2]
                if mfa_blocked:
                    failure = RateLimitedError()
                else:
                    accepted, recovery = (self._match_code(db, user=user, method=method, code=code)
                                          if user is not None else (False, None))
                    if not accepted:
                        # C02.1: same password cost as a checked attempt, so the timing does not reveal the code's validity
                        self.identity.passwords.dummy_verify(password)
                        failure = self._fail(db, bucket=bucket, row=row, user=user, scope="alt-code",
                                             client_host=client_host, request_id=request_id)
                    else:
                        failure, result = self._finish(db, scope="alt-code", budget_key=lookup, lookup=lookup,
                                                       user=user, password=password,
                                                       requested_context=requested_context, method=method,
                                                       client_host=client_host, request_id=request_id,
                                                       recovery=recovery,
                                                       # C02.1 (security review C021-SR-07): the code was valid, the
                                                       # rest was not - a compromise signal, in the audit trail only
                                                       failure_reason="ALT_CODE_FACTOR_ACCEPTED")
        if failure is not None:
            raise failure
        assert result is not None
        return result

    def _match_code(self, db: DbSession, *, user: User, method: str,
                    code: str) -> tuple[bool, MfaRecoveryCode | None]:
        """Checks the code without spending a recovery code (C02.1): the matching row is locked and returned, and
        `_finish` spends it only on success. A matching TOTP step is recorded at once (anti-replay)."""
        if method == "TOTP":
            factors = db.scalars(select(MfaFactor).where(
                MfaFactor.user_id == user.id, MfaFactor.kind == "TOTP", MfaFactor.status == "ACTIVE"
            ).order_by(MfaFactor.id).with_for_update()).all()
            return any(self.mfa._accept_totp(factor, code) for factor in factors), None
        recovery = db.scalar(select(MfaRecoveryCode).where(
            MfaRecoveryCode.user_id == user.id,
            MfaRecoveryCode.code_hash == hash_recovery_code(self.mfa.keys.recovery_key, code),
            MfaRecoveryCode.used_at.is_(None),
        ).with_for_update())
        return recovery is not None, recovery

    def _spend_recovery_code(self, db: DbSession, *, user: User, recovery: MfaRecoveryCode,
                             client_host: str | None, request_id: str | None) -> None:
        recovery.used_at = self.clock.now()
        self.audit.append(
            db, event_code="MFA_RECOVERY_CODE_USED", outcome="SUCCESS", actor_user_id=user.id, target_type="User",
            target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
        )
