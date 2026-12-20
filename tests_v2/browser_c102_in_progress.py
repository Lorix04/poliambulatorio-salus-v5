"""C10.2 B browser lane (BL-C101-03): what the screens do with 409 IDEMPOTENCY_REQUEST_IN_PROGRESS.

REAL: Reception and Patient bookings. While the browser's own POST /appointments is held by the route, the harness takes
the PostgreSQL advisory lock of that request's Idempotency-Key (harness-only /__qa/hold-key on the test server, released
by /__qa/release-key); the application waits up to its bounded lock wait and answers the real 409. The route only reads
the header and lets the request through: it does not change it.
SIMULATED: the three isConflict callers (patient registration, check-in rectification, Doctor invalidation) and, after review
B4, the check-in and staff cancel dialogs call endpoints
without an Idempotency-Key, so the server never sends this answer there. The route fulfils their command with the exact
body of the real 409 recorded above. Labelled SIMULATED in the result: it proves the screen, not a server behaviour.
Every observation is printed as one C102_RESULT JSON line; the pytest wrapper asserts it and the PostgreSQL state.
"""

from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, acknowledge_identity, button, data, fill

EVIDENCE = Path(os.environ.get("SALUS_C102_EVIDENCE", "."))
IN_PROGRESS_TEXT = "ancora in elaborazione"
OBSERVE_MS = 4000          # observation window after an answer: a second command would be sent here (none expected)


class Lane(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.result = {"cases": [], "real_body": None}
        self.instant = datetime.fromisoformat(config["now"])

    def open(self, role, *args, fixed_time=None, **kwargs):
        # as the A lane: the browser Date is the synthetic server instant, so the session warning cannot fire by itself
        return super().open(role, *args, fixed_time=fixed_time or self.instant, **kwargs)

    def qa(self, path, payload):
        request = Request(self.origin + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
                          method="POST")
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def shot(self, page, name):
        folder = EVIDENCE / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png", animations="disabled")

    def commands(self, page, suffix):
        """Counts the POSTs to `suffix` (the browser never resends by itself; the user decides)."""
        seen = {"post": 0, "keys": []}

        def watch(request):
            if request.method == "POST" and request.url.split("?")[0].endswith(suffix):
                seen["post"] += 1
                seen["keys"].append(request.headers.get("idempotency-key"))
        page.on("request", watch)
        return seen

    def hold_next(self, page, actor):
        """REAL: hold the advisory lock of the next booking's own Idempotency-Key, then let the request reach the server."""
        state = {"armed": True, "key": None}

        def handler(route):
            if route.request.method == "POST" and state["armed"]:
                state["armed"] = False
                state["key"] = route.request.headers.get("idempotency-key")
                self.qa("/__qa/hold-key", {"actor": actor, "key": state["key"]})
            route.continue_()
        page.route("**/api/v2/appointments", handler)
        return state

    def simulate(self, page, pattern):
        """SIMULATED: fulfil the next command with the recorded body of the real 409 (never sent to the server)."""
        assert self.result["real_body"], "the real in-progress body is recorded first"
        state = {"armed": True}

        def handler(route):
            if route.request.method == "POST" and state["armed"]:
                state["armed"] = False
                route.fulfill(status=409, content_type="application/json", body=self.result["real_body"])
                return
            route.continue_()
        page.route(pattern, handler)
        return state


def focused_text(page):
    return page.evaluate("document.activeElement && (document.activeElement.innerText || document.activeElement.textContent || '').trim().slice(0, 160)")


def reception_booking(test):
    cfg = test.config
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/book")
    patient = data(test.get(page, "/patients/" + cfg["linked_patient"]))
    search = page.locator("#booking-patient")
    search.fill(patient["email"])
    search.press("Enter")
    page.get_by_role("list", name="1 paziente trovato").get_by_role("button").first.click()
    for prefix, value in (("service", cfg["service"]), ("location", cfg["site"]), ("practitioner", cfg["doctor"])):
        page.locator(f"#booking-{prefix}").select_option(value)
    later = (date.fromisoformat(cfg["available"]) + timedelta(days=14)).isoformat()
    page.locator("#booking-date").fill(later)
    button(page, "Cerca disponibilità").click()
    page.locator(".reception-slot-select").first.click()
    button(page, "Continua").click()
    seen = test.commands(page, "/api/v2/appointments")
    held = test.hold_next(page, "RECEPTION")
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments") and r.request.method == "POST", timeout=20000) as first:
        button(page, "Conferma prenotazione").click()
    case = {"case": "reception-booking", "mechanism": "REAL (advisory lock of the request's own key held by the harness)",
            "first": {"status": first.value.status, "code": first.value.json().get("code")}}
    test.result["real_body"] = first.value.text()
    alert = page.locator(".reception-booking-failure")
    alert.wait_for()
    case["alert"] = alert.inner_text()
    case["alert_focused"] = alert.evaluate("node => node === document.activeElement")
    test.shot(page, "B-reception-booking-in-progress")
    page.wait_for_timeout(OBSERVE_MS)
    case["posts_after_window"] = seen["post"]
    confirm = button(page, "Conferma prenotazione")
    case["confirm_offered"] = confirm.count() == 1 and confirm.is_enabled()
    case["summary_kept"] = page.locator(".reception-review-layout").inner_text().count(patient["last_name"]) > 0
    case["released"] = test.qa("/__qa/release-key", {"key": held["key"]})["released"]
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments") and r.request.method == "POST") as second:
        confirm.click()                                      # the user decides to send it again: same key
    case["second"] = {"status": second.value.status}
    case["public_id"] = second.value.json()["data"]["public_id"] if second.value.status == 201 else None
    case["keys"] = seen["keys"]
    case["posts"] = seen["post"]
    page.context.close()
    test.result["cases"].append(case)


def patient_booking(test):
    cfg = test.config
    page = test.open("PATIENT", 390)
    test.go(page, "/app/patient/book")
    page.locator(".patient-service-choice").first.click()
    expect(page.locator("#booking-location option")).not_to_have_count(0)
    page.locator("#booking-location").select_option(cfg["site"])
    later = (date.fromisoformat(cfg["available"]) + timedelta(days=21)).isoformat()
    page.locator("#booking-date").fill(later)
    button(page, "Mostra disponibilità").click()
    page.locator(".patient-slot-row").first.click()
    seen = test.commands(page, "/api/v2/appointments")
    held = test.hold_next(page, "PATIENT")
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments") and r.request.method == "POST", timeout=20000) as first:
        button(page, "Conferma prenotazione").click()
    case = {"case": "patient-booking", "mechanism": "REAL (advisory lock of the request's own key held by the harness)",
            "first": {"status": first.value.status, "code": first.value.json().get("code")}}
    shown = page.get_by_text(IN_PROGRESS_TEXT, exact=False).first
    shown.wait_for()
    case["alert"] = shown.inner_text()
    test.shot(page, "B-patient-booking-in-progress")
    page.wait_for_timeout(OBSERVE_MS)
    case["posts_after_window"] = seen["post"]
    confirm = button(page, "Conferma prenotazione")
    case["confirm_offered"] = confirm.count() == 1 and confirm.is_enabled()
    case["released"] = test.qa("/__qa/release-key", {"key": held["key"]})["released"]
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments") and r.request.method == "POST") as second:
        confirm.click()
    case["second"] = {"status": second.value.status}
    case["public_id"] = second.value.json()["data"]["public_id"] if second.value.status == 201 else None
    case["keys"] = seen["keys"]
    case["posts"] = seen["post"]
    page.context.close()
    test.result["cases"].append(case)


def patient_registration(test):
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/patients/new")
    typed = {"#first-name": "Demo", "#last-name": "Inelaborazione", "#dob": "1991-02-03", "#fiscal-code": "QAC102INPROG",
             "#email": "c102.inprogress@demo.example.com"}
    fill(page, typed)
    seen = test.commands(page, "/api/v2/patients")
    test.simulate(page, "**/api/v2/patients")
    button(page, "Crea paziente").click()
    failure = page.locator(".reception-create-error")
    failure.wait_for()
    case = {"case": "patient-registration", "mechanism": "SIMULATED (route fulfils the recorded real 409 body; endpoint has no key)",
            "alert": failure.inner_text(), "alert_focused": failure.evaluate("node => node === document.activeElement"),
            "fiscal_code_error": page.locator("#fiscal-code[aria-invalid=true]").count()}
    test.shot(page, "B-patient-registration-in-progress")
    page.wait_for_timeout(OBSERVE_MS)
    case["posts"] = seen["post"]
    case["typed_kept"] = all(page.locator(key).input_value() == value for key, value in typed.items())
    case["url"] = page.url.replace(test.origin, "")
    page.context.close()
    test.result["cases"].append(case)


def rectification_and_invalidation(test):
    cfg = test.config
    reception, doctor = test.open("RECEPTION", 1440), test.open("DOCTOR", 1440)
    test.go(reception, "/app/reception/appointments/" + cfg["booked"])
    # review B4: the check-in confirmation dialog (shared component) first gets the recorded in-progress body (SIMULATED)
    seen = test.commands(reception, "/check-in")
    test.simulate(reception, "**/check-in")
    button(reception, "Registra check-in").click()
    dialog = reception.locator("dialog[open]")
    acknowledge_identity(dialog).click()
    alert = dialog.locator(".alert")
    alert.wait_for()
    case = {"case": "check-in", "mechanism": "SIMULATED (route fulfils the recorded real 409 body; endpoint has no key)",
            "alert": alert.inner_text(), "focused": focused_text(reception)}
    test.shot(reception, "B-check-in-in-progress")
    reception.wait_for_timeout(OBSERVE_MS)
    case["posts"] = seen["post"]
    confirm = button(dialog, "Registra check-in")
    case["confirm_enabled"] = confirm.count() == 1 and confirm.is_enabled()
    test.result["cases"].append(case)
    test.go(reception, "/app/reception/appointments/" + cfg["booked"])     # the user reloads the detail, then checks in for real
    button(reception, "Registra check-in").click()
    dialog = reception.get_by_role("dialog")
    checked = test.action(reception, "/check-in", lambda: acknowledge_identity(dialog).click(), 200)
    eid = checked["encounter"]["public_id"]
    test.go(reception, "/app/reception/appointments/" + cfg["booked"])
    seen = test.commands(reception, "/check-in-rectification")
    test.simulate(reception, "**/check-in-rectification")
    button(reception, "Rettifica check-in").click()
    dialog = reception.locator("dialog[open]")
    dialog.locator("select#appointment-reason").select_option("WRONG_PATIENT_IDENTIFIED")
    button(dialog, "Rettifica check-in").click()
    alert = dialog.locator(".alert")
    alert.wait_for()
    case = {"case": "check-in-rectification", "mechanism": "SIMULATED (route fulfils the recorded real 409 body; endpoint has no key)",
            "alert": alert.inner_text(), "alert_class": alert.get_attribute("class"),
            "focused": focused_text(reception)}
    test.shot(reception, "B-rectification-in-progress")
    reception.wait_for_timeout(OBSERVE_MS)
    case["posts"] = seen["post"]
    case["confirm_left"] = button(dialog, "Rettifica check-in").count()
    case["reason_kept"] = dialog.locator("select#appointment-reason").input_value()
    test.result["cases"].append(case)
    reception.context.close()
    test.go(doctor, "/app/doctor/encounters/" + eid)
    test.action(doctor, "/start", lambda: button(doctor, "Avvia accesso").click(), 200)
    seen = test.commands(doctor, "/entered-in-error")
    test.simulate(doctor, "**/entered-in-error")
    button(doctor, "Invalida accesso").click()
    dialog = doctor.locator("dialog[open]")
    dialog.locator("select").select_option("WRONG_PATIENT")
    button(dialog, "Invalida accesso").click()
    alert = dialog.locator(".alert")
    alert.wait_for()
    case = {"case": "doctor-invalidation", "mechanism": "SIMULATED (route fulfils the recorded real 409 body; endpoint has no key)",
            "alert": alert.inner_text(), "alert_class": alert.get_attribute("class"), "focused": focused_text(doctor),
            "encounter": eid}
    test.shot(doctor, "B-doctor-invalidation-in-progress")
    doctor.wait_for_timeout(OBSERVE_MS)
    case["posts"] = seen["post"]
    case["confirm_left"] = button(dialog, "Invalida accesso").count()
    test.result["cases"].append(case)
    doctor.context.close()


def reception_cancel(test):
    """review B4: the reason dialog of the staff cancel gets the recorded in-progress body (SIMULATED)."""
    booked = next((c.get("public_id") for c in test.result["cases"] if c["case"] == "reception-booking"), None)
    assert booked, "the Reception booking of the first step is the visit to cancel"
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/appointments/" + booked)
    seen = test.commands(page, "/cancel")
    test.simulate(page, "**/cancel")
    button(page, "Annulla appuntamento").click()
    dialog = page.locator("dialog[open]")
    dialog.locator("#appointment-reason").fill("Richiesta sintetica C10.2")
    button(dialog, "Annulla appuntamento").click()
    alert = dialog.locator(".alert")
    alert.wait_for()
    case = {"case": "reception-cancel", "mechanism": "SIMULATED (route fulfils the recorded real 409 body; endpoint has no key)",
            "alert": alert.inner_text(), "alert_class": alert.get_attribute("class"), "focused": focused_text(page),
            "public_id": booked}
    test.shot(page, "B-reception-cancel-in-progress")
    page.wait_for_timeout(OBSERVE_MS)
    case["posts"] = seen["post"]
    case["confirm_left"] = button(dialog, "Annulla appuntamento").count()
    case["reason_kept"] = dialog.locator("#appointment-reason").input_value()
    test.result["cases"].append(case)
    page.context.close()


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        lane = Lane(browser, json.load(sys.stdin))
        lane.result["errors"] = []
        for step in (reception_booking, patient_booking, patient_registration, rectification_and_invalidation, reception_cancel):
            try:                       # every step is observed even when an earlier one is red; the errors are reported
                step(lane)
            except Exception as error:  # noqa: BLE001 - recorded and turned into a non-zero exit below
                lane.result["errors"].append({"step": step.__name__, "error": str(error).splitlines()[0][:300]})
        body = lane.result.pop("real_body", None)
        lane.result["real_body_code"] = json.loads(body).get("code") if body else None
        print("C102_RESULT " + json.dumps(lane.result, ensure_ascii=False))
        sys.exit(1 if lane.result["errors"] else 0)
