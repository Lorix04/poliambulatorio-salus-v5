"""Second factor for the Chromium lanes written before C02 (ADR-042): staff roles must complete a real MFA sign-in.

The lane enrols a TOTP factor through the public API on its first sign-in of an account and uses a one-time recovery code on
the next ones (the lanes run against a frozen server clock, so a second TOTP code would repeat the same time step). Nothing is
bypassed: no database write, no application switch. Seeds and codes stay in memory and are never printed."""

import base64
from datetime import datetime, timezone
import hashlib
import hmac

_CODES = {}


def _totp(secret, instant):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, (int(instant.timestamp()) // 30).to_bytes(8, "big"), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f"{(int.from_bytes(digest[start:start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def complete_mfa(page, origin, email, server_now=None):
    """Complete the pending session of `page`, if its role requires a second factor; True when one was completed."""
    session = page.request.get(origin + "/api/v2/auth/session").json()["data"]
    if session.get("mfa_state", "SATISFIED") in ("SATISFIED", "NOT_REQUIRED"):
        return False

    def post(path, body, status):
        response = page.request.post(origin + "/api/v2/auth/mfa" + path, data=body,
                                     headers={"Origin": origin, "X-CSRF-Token": session["csrf_token"]})
        assert response.status == status, f"MFA {path}: expected {status}, received {response.status}"
        return response.json()["data"]

    if session["mfa_state"] == "ENROLLMENT":
        factor = post("/totp/enroll", {}, 201)
        instant = datetime.fromisoformat(server_now) if server_now else datetime.now(timezone.utc)
        done = post("/totp/confirm", {"factor_public_id": factor["factor_public_id"], "code": _totp(factor["secret"], instant)}, 200)
        _CODES[(origin, email)] = list(done["recovery_codes"])
    else:
        post("/verify", {"method": "RECOVERY_CODE", "code": _CODES[(origin, email)].pop()}, 200)
    state = page.request.get(origin + "/api/v2/auth/session").json()["data"]["mfa_state"]
    assert state == "SATISFIED", state
    return True
