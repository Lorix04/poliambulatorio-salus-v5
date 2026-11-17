"""Operator-only Identity commands. Raw secrets are printed, never logged."""

from __future__ import annotations

import argparse
import sys

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import IdentityError
from app.v2.identity.service import IdentityService
from app.v2.organization import models as _organization_models  # noqa: F401
from app.v2.patients import models as _patient_models  # noqa: F401
from app.v2.platform.config import load_settings
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.shared.clock import SystemClock


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.v2.identity.cli")
    subcommands = parser.add_subparsers(dest="command", required=True)
    bootstrap = subcommands.add_parser("bootstrap-sysadmin")
    bootstrap.add_argument("--email", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    engine = create_v2_engine(settings)
    try:
        factory = create_session_factory(engine)
        delivery = InMemoryIdentityDelivery()
        service = IdentityService(
            clock=SystemClock(),
            delivery=delivery,
            audit_ip_hmac_key=settings.audit_ip_hmac_key_bytes(),
            auth_throttle_hmac_key=settings.auth_throttle_hmac_key_bytes(),
        )
        with factory() as db:
            result = service.bootstrap_sysadmin(db, email=args.email)
        if not result.delivered or result.raw_token is None:
            print(
                "Bootstrap invitation persisted but delivery failed; rerun the "
                "same command to reissue it.",
                file=sys.stderr,
            )
            return 3
        # Operator-only one-time disclosure. Deliberately not emitted through logging.
        print("SYSADMIN invitation token (shown once):")
        print(result.raw_token)
        return 0
    except IdentityError as exc:
        print(f"Bootstrap refused: {exc.code}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
