"""C10.2.1 EXT-C102-01 / EXT-C102-03: guarded Patient browser lanes, DOM, HTTP and PostgreSQL asserted apart.

The session columns are read by the harness-only route /__qa/session-times of this loopback test server: a database read outside
the authenticated channel (no cookie), selecting only the session id, last_seen_at, idle_expires_at, absolute_expires_at and
revoked_at of the synthetic actor. The server clock is a settable StepClock (harness-only /__qa/clock).
"""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.identity.models import Session, User
from tests_v2.mfa_support import StepClock
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset  # noqa: F401  (fixture)

STALE = "L’appuntamento è stato aggiornato. Ricarica i dettagli prima di continuare."


def session_routes(factory, accounts):
    def register(spa):
        @spa.post("/__qa/session-times")
        def session_times(payload: dict):
            with factory() as db:
                user = db.scalar(select(User.id).where(User.email == accounts[payload["actor"]]))
                rows = db.execute(select(Session.id, Session.last_seen_at, Session.idle_expires_at, Session.absolute_expires_at,
                                         Session.revoked_at).where(Session.user_id == user).order_by(Session.id)).all()
            iso = lambda value: value.isoformat() if value else None  # noqa: E731
            return {"sessions": [{"id": str(row.id), "last_seen_at": iso(row.last_seen_at), "idle_expires_at": iso(row.idle_expires_at),
                                  "absolute_expires_at": iso(row.absolute_expires_at), "revoked_at": iso(row.revoked_at)} for row in rows]}
    return register


def run(runtime_settings, dataset, identity_database, mode):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = dataset
    clock = StepClock(now)
    out = os.environ.get("SALUS_C10_OUT")
    with local_application(runtime_settings, now, clock=clock, qa_routes=session_routes(identity_database, config["accounts"])) as origin, \
            TemporaryDirectory(prefix="salus-c1021p-") as temporary:
        evidence = Path(out) / "c1021" / mode if out else Path(temporary)
        evidence.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([python, str(Path(__file__).with_name("browser_c1021_patient.py")), mode],
                                input=json.dumps({**config, "origin": origin, "now": now.isoformat()}), capture_output=True,
                                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "SALUS_C102_EVIDENCE": str(evidence)},
                                timeout=1500)
    line = next((item for item in result.stdout.splitlines() if item.startswith("C1021_RESULT ")), None)
    assert line is not None, result.stderr[-3000:]
    observed = json.loads(line[len("C1021_RESULT "):])
    (evidence / f"{mode}-result.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"C1021_{mode.upper()} " + json.dumps(observed, ensure_ascii=False))
    assert observed["errors"] == [] and result.returncode == 0, (observed["errors"], result.stderr[-3000:])
    return observed


def state(factory, public_id):
    with factory() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(public_id)))
        events = db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == row.id)
                            .order_by(AppointmentHistory.sequence)).all()
        return {"status": row.status, "version": row.version, "starts_at": row.starts_at, "events": list(events)}


def test_automatic_rereads_do_not_extend_the_session_and_a_manual_read_does(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    case = run(runtime_settings, macro_dataset, identity_database, "session")["cases"][0]
    steps = {item["step"]: item for item in case["steps"]}
    t0 = datetime.fromisoformat(case["t0"])
    first = steps["after-first-load"]["times"]
    assert datetime.fromisoformat(first["last_seen_at"]) == t0 and first["revoked_at"] is None, first
    # the page's own requests: first load normal, timer and tab return marked, «Aggiorna» normal
    assert steps["after-timer"]["gets"] == [None, "1"], steps["after-timer"]
    assert steps["after-tab-return"]["gets"] == [None, "1", "1"], steps["after-tab-return"]
    assert steps["after-manual-refresh"]["gets"] == [None, "1", "1", None], steps["after-manual-refresh"]
    # PostgreSQL: the automatic reads leave the three instants exactly as the first load left them (server clock T0+10 min)
    assert steps["after-timer"]["times"] == first, (steps["after-timer"], first)
    assert steps["after-tab-return"]["times"] == first, (steps["after-tab-return"], first)
    # positive control: the user's own read (server clock T0+20 min) moves last_seen_at and the idle expiry, never the absolute one
    manual = steps["after-manual-refresh"]["times"]
    moved = t0 + timedelta(minutes=20)
    assert datetime.fromisoformat(manual["last_seen_at"]) == moved, manual
    assert datetime.fromisoformat(manual["idle_expires_at"]) == min(moved + timedelta(minutes=60), datetime.fromisoformat(first["absolute_expires_at"])), manual
    assert manual["absolute_expires_at"] == first["absolute_expires_at"], manual
    # an expired session stays expired: the automatic read is refused (401), the central handling signs out, nothing is extended
    expired = steps["after-expired-return"]
    assert expired["status"] == 401 and expired["url"].startswith("/patient/login"), expired
    assert expired["gets"][-1] == "1", expired
    for name in ("after-expired-return", "after-expired-manual"):
        now_times = steps[name]["times"]
        assert (now_times["last_seen_at"], now_times["idle_expires_at"], now_times["absolute_expires_at"]) == \
            (manual["last_seen_at"], manual["idle_expires_at"], manual["absolute_expires_at"]), (name, now_times)
    assert steps["after-expired-manual"]["status"] == 401
    assert all(item["post"] == 0 for item in case["steps"]), case["steps"]
    assert state(identity_database, case["public_id"])["events"] == ["BOOKED"]


def test_patient_window_eighteen_independent_cells(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    cases = run(runtime_settings, macro_dataset, identity_database, "matrix18")["cases"]
    assert sorted((c["operation"], c["residual"], c["skew"]) for c in cases) == sorted(
        (operation, label, skew) for operation in ("cancel", "reschedule") for label in ("24h-1s", "24h", "24h+1s") for skew in (-120, 0, 120))
    assert len({c["public_id"] for c in cases}) == 18                 # independent fixtures
    for case in cases:
        name = f"{case['operation']} {case['residual']} browser{case['skew']:+d}s"
        is_open = case["residual"] != "24h-1s"
        dom = case["dom"]                                               # DOM (browser clock really skewed)
        assert datetime.fromisoformat(case["browser_now"].replace("Z", "+00:00")) == datetime.fromisoformat(case["server_now"]) + timedelta(seconds=case["skew"]), name
        assert (dom["reschedule"], dom["cancel"]) == ((1, 1) if is_open else (0, 0)), (name, dom)
        assert dom["note_closed"] == (0 if is_open else 1) and dom["note_unknown"] == 0, (name, dom)
        db = state(identity_database, case["public_id"])               # command and PostgreSQL
        if is_open:
            assert case["mechanism"] == "UI" and case["ui_posts"] == 1, (name, case)
            assert case["command"]["status"] == 200, (name, case["command"])
            if case["operation"] == "cancel":
                assert db["status"] == "CANCELLED" and db["events"] == ["BOOKED", "CANCELLED"] and db["version"] == 2, (name, db)
            else:
                assert db["status"] == "BOOKED" and db["events"] == ["BOOKED", "RESCHEDULED"] and db["version"] == 2, (name, db)
                assert db["starts_at"] == datetime.fromisoformat(case["target_starts_at"]), (name, db)
        else:
            assert case["mechanism"].startswith("API") and case["ui_posts"] == 0, (name, case)
            assert (case["command"]["status"], case["command"]["code"]) == (409, "BOOKING_WINDOW_CLOSED"), (name, case["command"])
            assert db["status"] == "BOOKED" and db["version"] == 1 and db["events"] == ["BOOKED"], (name, db)


def test_staff_changes_while_the_patient_card_is_open(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    cases = {c["case"]: c for c in run(runtime_settings, macro_dataset, identity_database, "staff")["cases"]}
    for change in ("reschedule", "cancel"):
        case = cases[f"staff-{change}"]
        assert (case["before"]["reschedule"], case["before"]["cancel"]) == (1, 1), case
        assert case["staff_command"] == 200, case
        stale = case["stale"]
        assert stale["commands"] == 0 and stale["slot_disabled"] and stale["search_disabled"] and stale["date_kept"], (change, stale)
        assert STALE in stale["panel_notice"] and stale["dialog_after_slot_click"] == 0, (change, stale)
        assert case["old_etag_refusal"]["status"] in (409, 412), (change, case["old_etag_refusal"])   # the API refuses the old reading
        assert case["gets"][:2] == [None, "1"] and case["gets"][2] is None, (change, case["gets"])     # load, tab return, reload
        assert case["after_reload"]["stale_text"] == 0, case
        # review R1021-04: never <body>. C11: when the reloaded visit still offers «Sposta», the sheet reopens with the kept day
        # and holds the focus (the page behind it is inert); otherwise the focus goes to the details heading
        if change == "reschedule":
            assert case["after_reload"]["focus_in_sheet"] is True and case["after_reload"]["focus"] not in ("BODY", ""), case["after_reload"]
            assert case["after_reload"]["sheet_title"] == "Scegli l’orario", case["after_reload"]
        else:
            assert case["after_reload"]["focus"] == "Dettagli appuntamento" and case["after_reload"]["focus_in_sheet"] is False, case["after_reload"]
    moved, cancelled = cases["staff-reschedule"], cases["staff-cancel"]
    assert moved["after_reload"]["date_kept"] is True and moved["after_reload"]["cancel"] == 1, moved
    # review R1021-07: the real ETag is "appointment:<uuid>:<version>"; the cancel carries the one of the reload (version 2)
    assert moved["cancel_after_reload"]["status"] == 200 and moved["cancel_after_reload"]["if_match"] == moved["reload_etag"], moved
    assert moved["reload_etag"].endswith(':2"'), moved["reload_etag"]
    assert state(identity_database, moved["public_id"])["events"] == ["BOOKED", "RESCHEDULED", "CANCELLED"]
    assert (cancelled["after_reload"]["reschedule"], cancelled["after_reload"]["cancel"]) == (0, 0), cancelled
    db = state(identity_database, cancelled["public_id"])
    assert db["status"] == "CANCELLED" and db["events"] == ["BOOKED", "CANCELLED"] and db["version"] == 2, db


def test_patient_superseded_and_started_states_responsive_keyboard_axe(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    observed = run(runtime_settings, macro_dataset, identity_database, "responsive")
    cases = observed["cases"]
    assert sorted((c["state"], c["width"]) for c in cases) == sorted((s, w) for s in ("stale", "started") for w in (320, 390, 768, 1440))
    for case in cases:
        name = f"{case['state']} {case['width']}"
        assert case["geometry"]["width"] <= case["geometry"]["viewport"], (name, case["geometry"])      # no horizontal overflow
        assert case["axe"]["violations"] == [], (name, case["axe"])
        assert all(case["texts"].values()), (name, case["texts"])
        if case["state"] == "stale" and case["width"] in (390, 1440):
            assert case["keyboard"]["reached"] == "Ricarica i dettagli", (name, case["keyboard"])
    assert observed["staff_cancel"] == 200 and observed["started_commands"] == 0, observed
    stale_id, started_id = observed["rows"]
    assert state(identity_database, stale_id)["events"] == ["BOOKED", "CANCELLED"]
    assert state(identity_database, started_id)["status"] == "BOOKED" and state(identity_database, started_id)["events"] == ["BOOKED"]
