"""Playwright gates for the four Salus premium frontend increments."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


@pytest.mark.parametrize("area", ["fonts", "shell", "patient", "reception"])
def test_premium_ux(area, runtime_settings, macro_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the Playwright QA runtime")
    now, fixture = macro_dataset
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase5_ux.py")), area],
            input=json.dumps({**fixture, "origin": origin}),
            capture_output=True, encoding="utf-8", timeout=90,
        )
    print(result.stdout)
    assert result.returncode == 0, result.stderr
