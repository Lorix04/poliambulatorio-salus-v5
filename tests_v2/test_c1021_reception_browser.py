"""C10.2.1 EXT-C102-02 (Q-C102-04): guarded browser lane for Reception outcomes, DOM and PostgreSQL asserted apart.

The lane (tests_v2/browser_c1021_reception.py) labels each mechanism: a real write whose body the route makes unreadable, a real
write whose answer the route drops, a 503 the route answers itself (never reaching the server). The server clock is a settable
test clock (StepClock, harness-only /__qa/clock) so that check-in (visit day) and no-show (15 minutes after the start) are real.
"""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.organization.models import Patient
from tests_v2.mfa_support import StepClock
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset  # noqa: F401  (fixture)

UNCONFIRMED = "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione."
BLIND = "Verifica la connessione e riprova"


def patients(factory, last_name):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(Patient).where(Patient.last_name == last_name))


def visit(factory, public_id):
    with factory() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(public_id)))
        events = db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == row.id)
                            .order_by(AppointmentHistory.sequence)).all()
        return {"status": row.status, "version": row.version, "events": list(events)}


def run(runtime_settings, dataset, mode="outcomes"):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = dataset
    clock = StepClock(now)
    out = os.environ.get("SALUS_C10_OUT")
    folder = "reception" if mode == "outcomes" else f"reception-{mode}"
    with local_application(runtime_settings, now, clock=clock) as origin, TemporaryDirectory(prefix="salus-c1021r-") as temporary:
        evidence = Path(out) / "c1021" / folder if out else Path(temporary)
        evidence.mkdir(parents=True, exist_ok=True)
        result = subprocess.run([python, str(Path(__file__).with_name("browser_c1021_reception.py")), mode],
                                input=json.dumps({**config, "origin": origin, "now": now.isoformat()}), capture_output=True,
                                encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", "SALUS_C102_EVIDENCE": str(evidence)},
                                timeout=900)
    line = next((item for item in result.stdout.splitlines() if item.startswith("C1021_RESULT ")), None)
    assert line is not None, result.stderr[-3000:]
    observed = json.loads(line[len("C1021_RESULT "):])
    (evidence / f"{folder}-result.json").write_text(json.dumps(observed, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"C1021_{folder.upper()} " + json.dumps(observed, ensure_ascii=False))
    assert observed["errors"] == [] and result.returncode == 0, (observed["errors"], result.stderr[-2000:])
    return observed


def test_reception_outcomes_after_unreadable_lost_and_unanswered_commands(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    observed = run(runtime_settings, macro_dataset)
    cases = {case["case"]: case for case in observed["cases"]}

    # --- patient registration (no Idempotency-Key) ---
    unreadable, lost, unanswered, control = (cases[name] for name in ("create-201-unreadable", "create-lost-answer", "create-503", "create-control"))
    assert unreadable["forwarded_status"] == 201 and lost["forwarded_status"] == 201 and unanswered["forwarded_status"] is None
    assert "accettata" in unreadable["alert"] and "elenco dei pazienti" in unreadable["alert"], unreadable
    for case in (lost, unanswered):
        assert UNCONFIRMED in case["alert"], case
    for case in (unreadable, lost, unanswered):
        assert BLIND not in case["alert"] and "Non è stato possibile creare" not in case["alert"], case
        assert case["alert_focused"] is True and case["submit_disabled"] is True and case["typed_kept"] is True, case
        assert case["posts_after_attempts"] == 1, case                   # Enter, requestSubmit and a double click sent nothing
        assert case["lookup_status"] == 200 and case["submit_enabled_after_verify"] is True, case
    # the list check finds the committed card (offered with «Apri scheda»); nothing was written by the simulated 503
    assert unreadable["after_verify"] == "existing-card-offered" and unreadable["open_card_links"] == 1, unreadable
    assert lost["after_verify"] == "existing-card-offered" and lost["open_card_links"] == 1, lost
    assert unreadable["posts"] == 1 and lost["posts"] == 1
    assert unanswered["after_verify"] == "no-card-found" and unanswered["created_after_verify"] is True, unanswered
    assert unanswered["posts"] == 2, unanswered                          # the simulated one, then the operator's own create
    assert control["url_is_detail"] is True and control["posts"] == 1, control
    assert patients(identity_database, "Leggibile") == 1             # exactly one card: no duplicate after the unreadable 201
    assert patients(identity_database, "Persa") == 1                 # exactly one card: no duplicate after the lost answer
    assert patients(identity_database, "Nonarrivata") == 1           # 0 from the simulated 503, 1 from the verified create
    assert patients(identity_database, "Controllo") == 1

    # --- visit commands (If-Match, no key) ---
    cancel, check_in, no_show = cases["cancel-200-unreadable"], cases["check-in-lost-answer"], cases["no-show-503"]
    assert cancel["forwarded_status"] == 200 and check_in["forwarded_status"] == 200 and no_show["forwarded_status"] is None
    assert "accettata" in cancel["alert"] and "dettaglio" in cancel["alert"], cancel
    assert UNCONFIRMED in check_in["alert"] and UNCONFIRMED in no_show["alert"], (check_in, no_show)
    for case in (cancel, check_in, no_show):
        assert BLIND not in case["alert"] and "alert--warning" in case["alert_class"], case
        assert case["posts"] == 1, case                                  # no second command (Enter included for the reason dialogs)
        assert case["verify_box"] == 1 and case["page_commands_enabled"] == 0, case
        assert case["focus_after_close"] == "Verifica lo stato aggiornato", case
        assert case["focus_after_verify"] == "H1", case                   # final review R1021F-02: never <body> after the re-read
    assert cancel["confirm_left"] == 0 and no_show["confirm_left"] == 0      # reason dialogs: Confirm removed
    assert check_in["confirm_left"] == 1 and check_in["confirm_enabled"] is False   # shared dialog: Confirm disabled
    assert visit(identity_database, cancel["public_id"]) == {"status": "CANCELLED", "version": 2, "events": ["BOOKED", "CANCELLED"]}
    assert visit(identity_database, check_in["public_id"]) == {"status": "CHECKED_IN", "version": 2, "events": ["BOOKED", "CHECKED_IN"]}
    assert visit(identity_database, no_show["public_id"]) == {"status": "BOOKED", "version": 1, "events": ["BOOKED"]}
    assert "Annull" in cancel["status_after_verify"] and "Prenot" in no_show["status_after_verify"], (cancel, no_show)


def test_reception_locked_states_responsive_keyboard_axe(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    observed = run(runtime_settings, macro_dataset, "responsive")
    cases = observed["cases"]
    assert sorted((c["state"], c["width"]) for c in cases) == sorted((s, w) for s in ("create-locked", "visit-verify-required")
                                                                         for w in (320, 390, 768, 1440))
    for case in cases:
        name = f"{case['state']} {case['width']}"
        assert case["geometry"]["width"] <= case["geometry"]["viewport"], (name, case["geometry"])      # no horizontal overflow
        assert case["axe"]["violations"] == [], (name, case["axe"])
        assert all(case["texts"].values()), (name, case["texts"])
        if case["width"] in (390, 1440):
            assert case["keyboard"]["reached"] == case["keyboard"]["target"], (name, case["keyboard"])
    assert patients(identity_database, "Responsiva") == 0             # the simulated 503 never reached the server
    assert visit(identity_database, observed["visits"]["cancel"]["public_id"]) == {"status": "BOOKED", "version": 1, "events": ["BOOKED"]}
