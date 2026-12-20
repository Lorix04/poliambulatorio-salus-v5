"""C10.2 A: guarded browser lane for the server-decided Patient 24-hour window (D-C101-01 option B).

DOM, HTTP and PostgreSQL are asserted separately. The server clock is a settable test clock (tests_v2/mfa_support.StepClock)
moved through the harness-only /__qa/clock endpoint of local_application; the browser clock is shifted with Playwright clock
emulation. Requires SALUS_PLAYWRIGHT_PYTHON like the other browser lanes; the responsive case also requires SALUS_C102_AXE.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from tests_v2.mfa_support import StepClock
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset  # noqa: F401  (fixture)

SKEWS = ("-120", "0", "120")


def run(runtime_settings, dataset, mode):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = dataset
    clock = StepClock(now)
    out = os.environ.get("SALUS_C10_OUT")
    with local_application(runtime_settings, now, clock=clock) as origin, TemporaryDirectory(prefix="salus-c102-") as temporary:
        evidence = Path(out) / "c102" / mode if out else Path(temporary)
        evidence.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([python, str(Path(__file__).with_name("browser_c102_patient_window.py")), mode],
                                input=json.dumps({**config, "origin": origin, "now": now.isoformat()}), capture_output=True,
                                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "SALUS_C102_EVIDENCE": str(evidence)},
                                timeout=900)
    line = next((item for item in result.stdout.splitlines() if item.startswith("C102_RESULT ")), None)
    assert line is not None, result.stderr[-3000:]
    observed = json.loads(line[len("C102_RESULT "):])
    (evidence / f"{mode}-result.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"C102_{mode.upper()} " + json.dumps(observed, ensure_ascii=False))
    assert result.returncode == 0, result.stderr[-3000:]
    return observed


def state(factory, public_id):
    with factory() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(public_id)))
        events = db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == row.id)
                            .order_by(AppointmentHistory.sequence)).all()
        return {"status": row.status, "version": row.version, "starts_at": row.starts_at, "events": list(events)}


def test_patient_window_matrix(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    observed = run(runtime_settings, macro_dataset, "matrix")
    cases = observed["cases"]
    assert sorted((case["operation"], case["residual"]) for case in cases) == sorted(
        (operation, label) for operation in ("cancel", "reschedule") for label in ("24h-1s", "24h", "24h+1s"))
    for case in cases:
        name = f"{case['operation']} {case['residual']}"
        is_open = case["residual"] != "24h-1s"
        for skew in SKEWS:                                    # DOM, browser really skewed
            dom = case["dom"][skew]
            offered = (dom["reschedule"], dom["cancel"])
            assert offered == ((1, 1) if is_open else (0, 0)), (name, skew, dom)
            assert dom["note_closed"] == (0 if is_open else 1) and dom["note_unknown"] == 0, (name, skew, dom)
        assert case["read_window"]["open"] is is_open, name     # HTTP read model
        db = state(identity_database, case["public_id"])       # HTTP command and PostgreSQL
        if is_open:
            assert case["command"]["status"] == 200, (name, case["command"])
            if case["operation"] == "cancel":
                assert db["status"] == "CANCELLED" and db["events"][-1] == "CANCELLED" and db["version"] == 2, (name, db)
                assert (case["after_cancel"]["reschedule"], case["after_cancel"]["cancel"], case["after_cancel"]["note_closed"]) == (0, 0, 0), name
            else:
                assert db["status"] == "BOOKED" and db["events"][-1] == "RESCHEDULED" and db["version"] == 2, (name, db)
                assert db["starts_at"] == datetime.fromisoformat(case["target_starts_at"]), (name, db)
        else:
            assert (case["command"]["status"], case["command"]["code"]) == (409, "BOOKING_WINDOW_CLOSED"), (name, case["command"])
            assert db["status"] == "BOOKED" and db["version"] == 1 and db["events"] == ["BOOKED"], (name, db)
            assert db["starts_at"] == datetime.fromisoformat(case["starts_at"]), (name, db)


def test_patient_window_open_page_timer_tab_return_and_missing_data(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    observed = run(runtime_settings, macro_dataset, "dedicated")
    cases = {case["case"]: case for case in observed["cases"]}
    for operation in ("cancel", "reschedule"):
        case = cases[f"open-{operation}-409"]
        assert (case["before"]["reschedule"], case["before"]["cancel"]) == (1, 1), case
        assert (case["command"]["status"], case["command"]["code"]) == (409, "BOOKING_WINDOW_CLOSED"), case
        assert "24 ore" in case["alert"], case
        assert case["posts"] == 1, case                          # no second command, no automatic resend
        assert case["other_patient"] == 404, case
        # C10.2.1 Q-C102-02 A (DECISIONS_C10_2_1 §3): the 409 now re-reads the eligibility once, which withdraws the trigger
        # (cancel button) or disables it (slot); Escape brings the focus to the closed-window note, never to <body>.
        assert case["focus_on_trigger"] is False and "Mancano meno di 24 ore" in (case["focus_after_escape"] or ""), case
        db = state(identity_database, case["public_id"])
        assert db["status"] == "BOOKED" and db["version"] == 1 and db["events"] == ["BOOKED"], (operation, db)
    timer = cases["timer-closes"]
    assert (timer["before"]["reschedule"], timer["before"]["cancel"]) == (1, 1) and (timer["after"]["reschedule"], timer["after"]["cancel"]) == (0, 0), timer
    assert timer["gets_at_close"] == 2 and timer["gets_after_window"] == 2 and timer["posts"] == 0, timer
    bounded = cases["timer-bounded"]
    assert bounded["gets"] == 1 + 3 and bounded["posts"] == 0 and bounded["still_offered"] == 1, bounded
    tab = cases["tab-return"]
    assert (tab["before"]["reschedule"], tab["before"]["cancel"]) == (1, 1) and (tab["after"]["reschedule"], tab["after"]["cancel"]) == (0, 0), tab
    assert tab["typed_date"] == tab["expected_date"] and tab["panel_visible"] is True, tab
    assert tab["gets_after_return"] == 2 and tab["gets_after_second_return"] == 2 and tab["posts"] == 0, tab
    missing = cases["missing-data"]
    assert (missing["missing"]["reschedule"], missing["missing"]["cancel"], missing["missing"]["note_closed"]) == (0, 0, 0), missing
    assert missing["missing"]["note_unknown"] == 1 and missing["missing"]["refresh_button"] == 1, missing
    assert (missing["recovered"]["reschedule"], missing["recovered"]["cancel"], missing["recovered"]["note_unknown"]) == (1, 1, 0), missing
    kept, withdrawn = cases["focus-kept-on-reread"], cases["focus-after-withdrawn-trigger"]     # review F1 / F2 (keyboard)
    assert kept["rereads"] == 1 and kept["posts"] == 0, kept
    assert kept["focused"]["text"] == "Annulla appuntamento", kept                  # the re-read keeps the focused command
    assert withdrawn["focus_in_dialog_before_escape"] is True and withdrawn["posts"] == 0, withdrawn
    assert withdrawn["focused"]["role"] == "note" and "Mancano meno di 24 ore" in withdrawn["focused"]["text"], withdrawn   # never <body>
    for public_id in observed["rows"]:
        if public_id not in {cases["open-cancel-409"]["public_id"], cases["open-reschedule-409"]["public_id"]}:
            assert state(identity_database, public_id)["events"] == ["BOOKED"], public_id    # no command anywhere else


def test_patient_window_responsive_keyboard_axe(runtime_settings, macro_dataset):  # noqa: F811
    observed = run(runtime_settings, macro_dataset, "responsive")
    for case in observed["cases"]:
        name = case["case"]
        is_open = "-open-" in name
        assert (case["dom"]["reschedule"], case["dom"]["cancel"]) == ((1, 1) if is_open else (0, 0)), name
        assert case["geometry"]["width"] <= case["geometry"]["viewport"] + 1, (name, case["geometry"])
        assert case["axe"]["violations"] == [], (name, case["axe"])
        if case["keyboard"]:
            if is_open:
                assert case["keyboard"]["reached"] == "Annulla appuntamento" and case["keyboard"]["has_move"], (name, case["keyboard"])
                assert case["keyboard"]["dialog"] is True and case["keyboard"]["focus_back"] is True, (name, case["keyboard"])
            else:
                assert not case["keyboard"]["has_move"] and case["keyboard"]["reached"] != "Annulla appuntamento", (name, case["keyboard"])
