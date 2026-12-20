"""C10.2 B (BL-C101-03): guarded browser lane for 409 IDEMPOTENCY_REQUEST_IN_PROGRESS, DOM and PostgreSQL asserted apart.

The REAL cases hold, from a second PostgreSQL connection, the advisory lock that the application takes for the booking's own
Idempotency-Key (app/v2/scheduling/locks.py _lock_id, as tests_v2/test_c08_lock_wait_policy.py); the harness-only routes
/__qa/hold-key and /__qa/release-key exist on this loopback test server only. The SIMULATED cases are labelled by the lane.
"""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from uuid import UUID

import pytest
from sqlalchemy import func, select, text

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.clinical.models import Encounter
from app.v2.identity.models import User
from app.v2.scheduling.locks import _lock_id
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today  # noqa: F401

IN_PROGRESS = "ancora in elaborazione"


def holder_routes(factory, accounts):
    holds = {}

    def register(spa):
        @spa.post("/__qa/hold-key")
        def hold(payload: dict):
            with factory() as db:
                user = db.scalar(select(User.id).where(User.email == accounts[payload["actor"]]))
            key = _lock_id(("idempotency", user, "/api/v2/appointments", payload["key"]))
            acquired, release = Event(), Event()

            def run():
                with factory() as db, db.begin():
                    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
                    acquired.set()
                    release.wait(30)
            thread = Thread(target=run, daemon=True)
            thread.start()
            assert acquired.wait(5), "the harness could not take the lock"
            holds[payload["key"]] = (release, thread)
            return {"held": True}

        @spa.post("/__qa/release-key")
        def release(payload: dict):
            event, thread = holds.pop(payload["key"])
            event.set()
            thread.join(5)
            return {"released": not thread.is_alive()}
    return register


def test_in_progress_is_shown_as_unknown_outcome_and_never_resent(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = macro_dataset
    move_booked_visit_to_today(identity_database, config, now)        # ADR-043 D1: check-in only on the day of the visit
    out = os.environ.get("SALUS_C10_OUT")
    with local_application(runtime_settings, now, qa_routes=holder_routes(identity_database, config["accounts"])) as origin, \
            TemporaryDirectory(prefix="salus-c102b-") as temporary:
        evidence = Path(out) / "c102" / "in-progress" if out else Path(temporary)
        evidence.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([python, str(Path(__file__).with_name("browser_c102_in_progress.py"))],
                                input=json.dumps({**config, "origin": origin, "now": now.isoformat()}), capture_output=True,
                                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "SALUS_C102_EVIDENCE": str(evidence)},
                                timeout=900)
    line = next((item for item in result.stdout.splitlines() if item.startswith("C102_RESULT ")), None)
    assert line is not None, result.stderr[-3000:]
    observed = json.loads(line[len("C102_RESULT "):])
    (evidence / "in-progress-result.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
    print("C102_IN_PROGRESS " + json.dumps(observed, ensure_ascii=False))
    assert observed["errors"] == [] and result.returncode == 0, (observed["errors"], result.stderr[-2000:])
    cases = {case["case"]: case for case in observed["cases"]}
    assert observed["real_body_code"] == "IDEMPOTENCY_REQUEST_IN_PROGRESS"

    for name in ("reception-booking", "patient-booking"):               # REAL
        case = cases[name]
        assert case["first"] == {"status": 409, "code": "IDEMPOTENCY_REQUEST_IN_PROGRESS"}, case
        assert IN_PROGRESS in case["alert"] and "non verrà" in case["alert"], case       # «… non verrà duplicata/creato un duplicato»
        assert case["posts_after_window"] == 1, case                    # no automatic resend
        assert case["confirm_offered"] is True and case["released"] is True, case
        assert case["second"] == {"status": 201}, case                  # the user's own new attempt, after the release
        assert len(case["keys"]) == 2 and case["keys"][0] == case["keys"][1], case       # same key: a replay, never a second booking
        with identity_database() as db:
            row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(case["public_id"])))
            assert row.status == "BOOKED"
            same = db.scalar(select(func.count()).select_from(Appointment).where(
                Appointment.patient_id == row.patient_id, Appointment.starts_at == row.starts_at))
            assert same == 1, (name, same)                              # exactly one booking in PostgreSQL
    assert cases["reception-booking"]["alert_focused"] is True and cases["reception-booking"]["summary_kept"] is True

    registration = cases["patient-registration"]                         # SIMULATED
    assert registration["mechanism"].startswith("SIMULATED")
    assert IN_PROGRESS in registration["alert"] and "elenco dei pazienti" in registration["alert"], registration
    assert "Non inviarla di nuovo" in registration["alert"], registration
    assert registration["fiscal_code_error"] == 0 and registration["alert_focused"] is True, registration
    assert registration["typed_kept"] is True and registration["posts"] == 1, registration
    assert registration["url"] == "/app/reception/patients/new", registration

    for name, confirm in (("check-in-rectification", "Rettifica check-in"), ("doctor-invalidation", "Invalida accesso")):  # SIMULATED
        case = cases[name]
        assert case["mechanism"].startswith("SIMULATED")
        assert "alert--warning" in case["alert_class"], case            # outcome unknown: a warning, not an error
        assert case["confirm_left"] == 0, (name, confirm, case)         # no Confirm left to send the same command again
        assert case["posts"] == 1, case
        assert "non può essere invalidato" not in case["alert"] and "non è più possibile" not in case["alert"], case
    assert IN_PROGRESS in cases["check-in-rectification"]["alert"] and "ricarica il dettaglio" in cases["check-in-rectification"]["alert"]
    assert cases["check-in-rectification"]["reason_kept"] == "WRONG_PATIENT_IDENTIFIED"
    assert "Ricarica la pagina e verifica lo stato" in cases["doctor-invalidation"]["alert"]
    assert "non verrà registrato due volte" not in cases["doctor-invalidation"]["alert"]
    # review B4: the check-in confirmation dialog and the staff cancel reason dialog (SIMULATED) block a second submission
    check_in, cancel = cases["check-in"], cases["reception-cancel"]
    for case in (check_in, cancel):
        assert case["mechanism"].startswith("SIMULATED") and IN_PROGRESS in case["alert"], case
        assert "Non inviarla di nuovo" in case["alert"] and "ricarica il dettaglio" in case["alert"], case
        assert case["posts"] == 1, case                                 # no automatic resend
    assert check_in["confirm_enabled"] is False, check_in               # shared dialog: Confirm disabled, retry forbidden
    assert "alert--warning" in cancel["alert_class"] and cancel["confirm_left"] == 0, cancel
    assert cancel["reason_kept"] == "Richiesta sintetica C10.2", cancel
    with identity_database() as db:                                      # nothing reached the server for the simulated ones
        booked = db.scalar(select(Appointment).where(Appointment.public_id == UUID(config["booked"])))
        assert booked.status == "CHECKED_IN"
        events = db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == booked.id)).all()
        assert "CHECK_IN_RECTIFIED" not in events
        cancelled = db.scalar(select(Appointment).where(Appointment.public_id == UUID(cancel["public_id"])))
        assert cancelled.status == "BOOKED", cancelled.status            # the simulated answer changed nothing in PostgreSQL
        encounter = db.scalar(select(Encounter).where(Encounter.public_id == UUID(cases["doctor-invalidation"]["encounter"])))
        assert encounter.status == "IN_PROGRESS"
