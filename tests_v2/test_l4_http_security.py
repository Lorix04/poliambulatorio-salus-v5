"""Lotto 4 B4 / L3-BL-23 — the client Host header is never reflected into URLs produced by the API.

Before: Starlette's redirect_slashes answered `POST /api/v2/auth/login/` with 307 and `Location: http://<client Host>/...`
(verified at runtime, Lotto 3 H08_), and pagination links were absolute URLs built from the request Host.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.v2.platform.config import Settings
from app.v2.shared.pagination import page_response
from tests_v2.test_identity_api import ORIGIN, identity_app

FORGED = "evil.example.invalid"


def test_trailing_slash_is_not_redirected_with_the_client_host(runtime_settings: Settings) -> None:
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post("/api/v2/auth/login/", headers={**ORIGIN, "Host": FORGED}, follow_redirects=False,
                               json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga",
                                     "account_context": "PATIENT"})
        session = client.get("/api/v2/auth/session/", headers={"Host": FORGED}, follow_redirects=False)
    for result in (response, session):
        assert result.status_code != 307
        assert FORGED not in result.headers.get("location", "")


def test_canonical_paths_keep_working(runtime_settings: Settings) -> None:
    with TestClient(identity_app(runtime_settings)) as client:
        assert client.get("/api/v2/auth/session").status_code == 401  # no slash: unchanged behaviour


def test_pagination_links_are_relative_and_never_carry_the_client_host() -> None:
    scope = {"type": "http", "method": "GET", "path": "/api/v2/encounters", "query_string": b"page=1&page_size=2",
             "headers": [(b"host", FORGED.encode())], "scheme": "http", "server": (FORGED, 80), "root_path": ""}
    body = page_response(Request(scope), [1, 2], page=1, page_size=2, total=5)
    assert body["links"]["next"] == "/api/v2/encounters?page=2&page_size=2"
    assert body["links"]["previous"] is None
    second = page_response(Request({**scope, "query_string": b"page=2&page_size=2"}), [3, 4], page=2, page_size=2, total=5)
    assert second["links"]["previous"] == "/api/v2/encounters?page=1&page_size=2"
    assert FORGED not in str(body) + str(second)
