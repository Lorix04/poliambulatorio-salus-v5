"""Playwright gates for the four Salus premium frontend increments."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess

import pytest

from tests_v2 import test_macro_sprint_journeys as journeys
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today


@pytest.mark.parametrize("area", ["fonts", "shell", "patient", "reception"])
def test_premium_ux(area, runtime_settings, macro_dataset, identity_database):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the Playwright QA runtime")
    now, fixture = macro_dataset
    if area == "reception":  # C10.1 B: the scenario checks the visit in (ADR-043 D1, C03: local visit day only)
        move_booked_visit_to_today(identity_database, fixture, now)
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase5_ux.py")), area],
            input=json.dumps({**fixture, "origin": origin}),
            capture_output=True, encoding="utf-8", timeout=90,
        )
    print(result.stdout)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def home_dataset(monkeypatch, request):
    # Keep browser, API and the screenshot fixture at the same synthetic instant.
    reference = datetime(2026, 11, 20, 10, 30, tzinfo=UTC)

    class ReferenceDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return reference.astimezone(tz) if tz else reference.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(journeys, "datetime", ReferenceDatetime)
    return request.getfixturevalue("macro_dataset")


def test_refined_patient_home(runtime_settings, home_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the Playwright QA runtime")
    now, fixture = home_dataset
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_patient_home_refinement.py"))],
            input=json.dumps({**fixture, "origin": origin, "home_reference": now.isoformat()}),
            capture_output=True, encoding="utf-8", timeout=150,
        )
    print(result.stdout)
    assert result.returncode == 0, result.stderr
