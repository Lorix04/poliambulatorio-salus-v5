"""Lotto 4 B3 / L3-BL-17 — no sensitive values in SQL errors, logs or responses.

Before: the engine logged bound parameters inside DBAPIError text (`[parameters: ...]`), and unhandled exceptions were
re-raised to the ASGI server, which printed the full traceback (SQL, parameters and PostgreSQL message) to the log.
Synthetic decoy values only.
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DataError, DBAPIError

from app.v2.platform.config import Settings
from app.v2.platform.database import create_v2_engine
from tests_v2.test_identity_api import ORIGIN, identity_app

DECOY = "DECOY-SALUS-7f3a-mario.rossi.sintetico@example.invalid"


def test_engines_never_render_bound_parameters(runtime_settings: Settings) -> None:
    engine = create_v2_engine(runtime_settings)
    try:
        assert engine.hide_parameters is True
    finally:
        engine.dispose()


def test_database_error_text_does_not_contain_the_bound_value(identity_database) -> None:
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        db.execute(text("CREATE TEMP TABLE l4_decoy (value varchar(8))"))
        db.execute(text("INSERT INTO l4_decoy (value) VALUES (:value)"), {"value": DECOY})
    assert DECOY not in str(caught.value)
    assert "parameters hidden" in str(caught.value).lower()


def test_unhandled_database_error_becomes_a_safe_500_without_traceback_or_values(runtime_settings, caplog) -> None:
    application = identity_app(runtime_settings)

    def failing_login(*_args, **_kwargs):
        # PostgreSQL itself may embed the offending value in its message: it must never be logged or returned.
        raise DataError("SELECT users.id FROM users WHERE email = %(email)s", {"email": DECOY},
                        Exception(f'invalid input syntax for type uuid: "{DECOY}"'))

    application.state.identity_service.login = failing_login
    api_logger = logging.getLogger("salus.v2.api")
    api_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG), TestClient(application) as client:  # raise_server_exceptions=True
            response = client.post("/api/v2/auth/login", headers={**ORIGIN, "X-Request-ID": "l4-decoy-500"},
                                   json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga",
                                         "account_context": "PATIENT"})
    finally:
        api_logger.removeHandler(caplog.handler)
    assert response.status_code == 500
    assert response.json() == {"code": "INTERNAL_ERROR", "message": "The request could not be completed", "details": {}}
    assert response.headers["X-Request-ID"] == "l4-decoy-500"
    assert "content-security-policy" in response.headers and response.headers["cache-control"] == "no-store"
    assert DECOY not in response.text and DECOY not in caplog.text
    assert '"error_category":"DataError"' in caplog.text
