"""C10.2 C: guarded browser lane for BL-C101-01 (NURSE /app/staff → /app/nurse/today with replace) and BL-C101-02 (focus of
the Nurse review dialog, explicit trigger). Requires SALUS_PLAYWRIGHT_PYTHON like the other browser lanes."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import pytest

from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today  # noqa: F401


def test_staff_redirect_and_review_dialog_focus(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = macro_dataset
    move_booked_visit_to_today(identity_database, config, now)        # ADR-043 D1: check-in only on the day of the visit
    out = os.environ.get("SALUS_C10_OUT")
    with local_application(runtime_settings, now) as origin, TemporaryDirectory(prefix="salus-c102c-") as temporary:
        evidence = Path(out) / "c102" / "block-c" if out else Path(temporary)
        evidence.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([python, str(Path(__file__).with_name("browser_c102_block_c.py"))],
                                input=json.dumps({**config, "origin": origin, "now": now.isoformat()}), capture_output=True,
                                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "SALUS_C102_EVIDENCE": str(evidence)},
                                timeout=600)
    line = next((item for item in result.stdout.splitlines() if item.startswith("C102_RESULT ")), None)
    assert line is not None, result.stderr[-3000:]
    observed = json.loads(line[len("C102_RESULT "):])
    (evidence / "block-c-result.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
    print("C102_BLOCK_C " + json.dumps(observed, ensure_ascii=False))
    assert observed["errors"] == [] and result.returncode == 0, (observed["errors"], result.stderr[-2000:])
    cases = {case["case"]: case for case in observed["cases"]}

    redirect = cases["staff-redirect"]
    assert redirect["history_after"] == redirect["history_before"] + 1, redirect     # the /app/staff entry was replaced
    assert redirect["url_after_back"] == "/app/nurse/today", redirect                # back never lands on /app/staff

    review = cases["review-focus"]
    for way in ("button", "escape"):
        assert review[f"{way}_initial"]["text"] == "Torna ai campi", review           # the safe default action
        assert review[f"{way}_on_trigger"] is True, review                           # back to «Salva rilevazioni»
        assert review[f"{way}_after"]["text"] == "Salva rilevazioni", review
    # F7 path, characterized (C10.2 R237): submitted with Enter from the value field, the review opens on «Torna ai campi» and,
    # once closed, the focus is back on that field (where the Nurse was typing), not on the explicit trigger.
    assert review["enter_opens_review"] is True and review["enter_initial"]["text"] == "Torna ai campi", review
    assert review["enter_on_field"] is True and review["enter_on_trigger"] is False, review
    assert review["values_kept"] == ["121"] and review["posts"] == 0, review    # nothing sent, nothing lost
