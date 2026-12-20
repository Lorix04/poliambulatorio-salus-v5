"""C10.1 C10-D1: Auditor export and System Administrator security register in real Chromium (Playwright lane only)."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset  # noqa: F401 (fixture)


def test_export_event_in_security_register(runtime_settings, macro_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = macro_dataset
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_c101_security_register.py"))],
            input=json.dumps({**config, "origin": origin, "server_now": now.isoformat()}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=150,
        )
    print("\n".join(line for line in result.stdout.splitlines() if line.startswith("C101_D1 ")))
    assert result.returncode == 0, result.stderr
    assert "C101_D1 DONE" in result.stdout
