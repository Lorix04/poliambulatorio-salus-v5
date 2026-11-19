"""Integrated regressions for the five independent mobile UX findings."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


@pytest.mark.parametrize("finding", ["account", "reception", "password", "auditor", "assignment"])
def test_phase3_ux(finding, runtime_settings, macro_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Isolated Playwright runtime unavailable")
    now, config = macro_dataset
    with local_application(runtime_settings, now) as origin:
        run = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase3_ux.py")), finding],
            input=json.dumps({**config, "origin": origin}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=240,
        )
    print(run.stdout, end="")
    assert run.returncode == 0, run.stderr
