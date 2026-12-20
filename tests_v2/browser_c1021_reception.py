"""C10.2.1 EXT-C102-02 browser lane: what Reception sees after an answer that is not a plain refusal, on the real server.

Three harness mechanisms, always labelled in the result (never called fault injection):
- REAL WRITE, UNREADABLE BODY: the route forwards the browser's own request (route.fetch), the server commits it, and the route
  hands the browser the same status with a body that is not JSON (route.fulfill). Only the readability is altered.
- REAL WRITE, LOST ANSWER: the route forwards the request (route.fetch), the server commits it, and the route then drops the
  answer (route.abort): the browser sees a transport failure after the write.
- SIMULATED 503: the route answers 503 itself (route.fulfill) and the request never reaches the server.
Every observation is printed as one C1021_RESULT JSON line; the pytest wrapper asserts it and the PostgreSQL state.
Mode `responsive` (argument): the locked creation form and the visit page that asks for a verification, both after a SIMULATED 503
(nothing reaches the server), at 320/390/768/1440 px with the keyboard path and axe scoped to <main>.
"""

from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, fill
from browser_c1021_patient import at_widths

EVIDENCE = Path(os.environ.get("SALUS_C102_EVIDENCE", "."))
UNCONFIRMED = "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione."
BLIND = "Verifica la connessione e riprova"
OBSERVE_MS = 3000          # observation window after an answer: a second command would be sent here (none expected)
ROME = ZoneInfo("Europe/Rome")


class Lane(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.result = {"cases": [], "errors": [], "visits": {}}
        self.instant = datetime.fromisoformat(config["now"])
        self.config["server_now"] = config["now"]          # the first staff login enrols TOTP on the server instant

    def open(self, role, *args, fixed_time=None, **kwargs):
        return super().open(role, *args, fixed_time=fixed_time or self.instant, **kwargs)

    def server(self, instant):
        self.instant = instant
        request = Request(self.origin + "/__qa/clock", data=json.dumps({"instant": instant.isoformat()}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=5) as response:
            assert response.status == 200

    def shot(self, page, name):
        folder = EVIDENCE / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png", animations="disabled")

    def write(self, page, path, body, headers=None):
        csrf = self.get(page, "/auth/session").json()["data"]["csrf_token"]
        return page.request.post(self.origin + "/api/v2" + path, data=body,
                                 headers={"Origin": self.origin, "X-CSRF-Token": csrf, **(headers or {})})

    def posts(self, page, suffix):
        seen = {"post": 0}

        def watch(request):
            if request.method == "POST" and request.url.split("?")[0].endswith(suffix):
                seen["post"] += 1
        page.on("request", watch)
        return seen

    def arm(self, page, pattern, mechanism):
        """One armed POST on `pattern`; later POSTs pass through unchanged (a second one is a defect the counter shows)."""
        state = {"armed": True, "forwarded_status": None}

        def handler(route):
            if route.request.method != "POST" or not state["armed"]:
                route.continue_()
                return
            state["armed"] = False
            if mechanism == "SIMULATED 503":
                route.fulfill(status=503, content_type="application/json", body=json.dumps({"code": "SERVICE_UNAVAILABLE"}))
                return
            response = route.fetch()
            state["forwarded_status"] = response.status
            if mechanism == "REAL WRITE, LOST ANSWER":
                route.abort("failed")
            else:
                route.fulfill(status=response.status, content_type="application/json", body="{ not json")
        page.route(pattern, handler)
        return state


def registration(test, label, mechanism, last_name, fiscal_code):
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/patients/new")
    typed = {"#first-name": "Alba", "#last-name": last_name, "#dob": "1990-04-05", "#fiscal-code": fiscal_code}
    fill(page, typed)
    seen = test.posts(page, "/api/v2/patients")
    state = test.arm(page, "**/api/v2/patients", mechanism) if mechanism else None
    submit = button(page, "Crea paziente")
    submit.click()
    case = {"case": label, "mechanism": mechanism or "REAL (no route)", "last_name": last_name}
    if mechanism is None:
        page.wait_for_url("**/app/reception/patients/*-*")
        case["url_is_detail"] = "/app/reception/patients/" in page.url and not page.url.endswith("/new")
        case["posts"] = seen["post"]
        test.result["cases"].append(case)
        page.context.close()
        return
    box = page.locator(".reception-create-error")
    box.wait_for()
    case.update({"alert": box.inner_text(), "alert_focused": box.evaluate("n => n === document.activeElement"),
                 "submit_disabled": submit.is_disabled(), "forwarded_status": state["forwarded_status"]})
    test.shot(page, f"E02-{label}")
    page.locator("#last-name").press("Enter")                             # implicit submission
    page.evaluate("() => document.querySelector('form.reception-patient-form').requestSubmit()")
    submit.dblclick(force=True)                                           # the real (disabled) button, twice
    page.wait_for_timeout(OBSERVE_MS)
    case["posts_after_attempts"] = seen["post"]
    case["typed_kept"] = all(page.locator(key).input_value() == value for key, value in typed.items())
    with page.expect_response(lambda r: "/api/v2/patients?" in r.url and r.request.method == "GET") as lookup:
        button(page, "Verifica nell’elenco pazienti").click()
    case["lookup_status"] = lookup.value.status
    warning = page.locator(".reception-homonym-warning")
    clear = page.get_by_text("non risulta una scheda con questi dati")
    expect(warning.or_(clear)).to_be_visible()
    case["after_verify"] = "existing-card-offered" if warning.count() else "no-card-found"
    case["open_card_links"] = warning.get_by_role("link", name="Apri scheda").count() if warning.count() else 0
    case["submit_enabled_after_verify"] = submit.is_enabled()
    test.shot(page, f"E02-{label}-verified")
    if case["after_verify"] == "no-card-found":                          # the operator now decides to create, once
        submit.click()
        page.wait_for_url("**/app/reception/patients/*-*")
        case["created_after_verify"] = not page.url.endswith("/new")
    case["posts"] = seen["post"]
    test.result["cases"].append(case)
    page.context.close()


def book_visits(test):
    """Three BOOKED visits of the linked patient on the next available weekday (Reception API, own Idempotency-Keys)."""
    cfg = test.config
    page = test.open("RECEPTION", 1440)
    listed = test.get(page, "/availability", params={"service_public_id": cfg["service"], "location_public_id": cfg["site"],
                                                      "date_from": cfg["available"], "date_to": cfg["available"]})
    assert listed.status == 200, listed.status
    free, used = [], set()
    for slot in sorted(listed.json()["items"], key=lambda item: item["starts_at"]):
        if slot["starts_at"] not in used:
            used.add(slot["starts_at"]); free.append(slot)
    chosen = [free[0], free[len(free) // 2], free[-1]]
    for name, slot in zip(("cancel", "check-in", "no-show"), chosen):
        made = test.write(page, "/appointments", {"patient_public_id": cfg["linked_patient"], "service_public_id": cfg["service"],
                                                   "location_public_id": cfg["site"], "practitioner_public_id": slot["practitioner_public_id"],
                                                   "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]},
                          {"Idempotency-Key": f"c1021-{name}-{slot['starts_at']}"})
        assert made.status == 201, (made.status, made.text()[:300])
        test.result["visits"][name] = made.json()["data"]
    page.context.close()


def visit_command(test, label, mechanism, visit, opener, confirm_name, reason=None):
    row = test.result["visits"][visit]
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/appointments/" + row["public_id"])
    suffix = {"cancel": "/cancel", "check-in": "/check-in", "no-show": "/no-show"}[visit]
    seen = test.posts(page, suffix)
    state = test.arm(page, "**" + suffix, mechanism)
    button(page, opener).click()
    dialog = page.locator("dialog[open]")
    if reason:
        dialog.locator("#appointment-reason").fill(reason)
    else:
        dialog.locator("#state-confirm-acknowledge").check()
    button(dialog, confirm_name).click()
    alert = dialog.locator(".alert")
    alert.wait_for()
    case = {"case": label, "mechanism": mechanism, "public_id": row["public_id"], "alert": alert.inner_text(),
            "alert_class": alert.get_attribute("class"), "forwarded_status": state["forwarded_status"]}
    test.shot(page, f"E02-{label}")
    if reason:
        dialog.locator("#appointment-reason").press("Enter")              # implicit submission with Confirm removed
    page.wait_for_timeout(OBSERVE_MS)
    confirm = button(dialog, confirm_name)
    case.update({"posts": seen["post"], "confirm_left": confirm.count(),
                 "confirm_enabled": confirm.count() == 1 and confirm.is_enabled(),
                 "verify_box": page.locator(".reception-verify-required").count(),
                 "page_commands_enabled": page.evaluate("""() => [...document.querySelectorAll(
                     '.reception-appointment-actions button, .reception-primary-action button')].filter(b => !b.disabled).length""")})
    button(dialog, "Indietro").click()
    # the focus is measured once the dialog has closed (its close event runs after close()), on the next frame
    page.wait_for_function("() => !document.querySelector('#overlay-root dialog[open]')")
    case["focus_after_close"] = page.evaluate("() => new Promise((done) => requestAnimationFrame(() => done(document.activeElement && document.activeElement.textContent.trim())))")
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments/" + row["public_id"]) and r.request.method == "GET"):
        button(page, "Verifica lo stato aggiornato").click()
    page.locator(".reception-verify-required").wait_for(state="detached")     # the re-read detail has replaced the locked one
    page.locator(".reception-appointment-summary").wait_for()
    case["focus_after_verify"] = page.evaluate("() => document.activeElement === document.body ? 'BODY' : document.activeElement.tagName")
    case["status_after_verify"] = page.locator(".reception-header-status").inner_text()
    test.shot(page, f"E02-{label}-verified")
    test.result["cases"].append(case)
    page.context.close()


def steps(test):
    registration(test, "create-201-unreadable", "REAL WRITE, UNREADABLE BODY", "Leggibile", "QAC1021UNRD1")
    registration(test, "create-lost-answer", "REAL WRITE, LOST ANSWER", "Persa", "QAC1021LOST1")
    registration(test, "create-503", "SIMULATED 503", "Nonarrivata", "QAC1021S5031")
    registration(test, "create-control", None, "Controllo", "QAC1021CTRL1")
    book_visits(test)
    visit_command(test, "cancel-200-unreadable", "REAL WRITE, UNREADABLE BODY", "cancel", "Annulla appuntamento",
                  "Annulla appuntamento", reason="Richiesta sintetica C10.2.1")
    starts = datetime.fromisoformat(test.result["visits"]["check-in"]["starts_at"])
    test.server(starts - timedelta(minutes=30))                          # ADR-043 D1: the visit day, before the start
    visit_command(test, "check-in-lost-answer", "REAL WRITE, LOST ANSWER", "check-in", "Registra check-in", "Registra check-in")
    starts = datetime.fromisoformat(test.result["visits"]["no-show"]["starts_at"])
    test.server(starts + timedelta(minutes=16))                          # no-show: 15 minutes after the start
    visit_command(test, "no-show-503", "SIMULATED 503", "no-show", "Segna assente", "Segna assente", reason="Assenza sintetica C10.2.1")


def responsive(test):
    axe = os.environ.get("SALUS_C102_AXE")
    assert axe and Path(axe).is_file(), "axe-core is required for this lane (SALUS_C102_AXE)"
    test.result["axe_sha256"] = sha256(Path(axe).read_bytes()).hexdigest()
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/patients/new")
    fill(page, {"#first-name": "Alba", "#last-name": "Responsiva", "#dob": "1990-04-05", "#fiscal-code": "QAC1021RESP1"})
    test.arm(page, "**/api/v2/patients", "SIMULATED 503")
    button(page, "Crea paziente").click()
    page.locator(".reception-create-error").wait_for()
    at_widths(test, page, "create-locked", axe, "Verifica nell’elenco pazienti", [UNCONFIRMED])
    page.context.close()
    book_visits(test)
    row = test.result["visits"]["cancel"]
    page = test.open("RECEPTION", 1440)
    test.go(page, "/app/reception/appointments/" + row["public_id"])
    test.arm(page, "**/cancel", "SIMULATED 503")
    button(page, "Annulla appuntamento").click()
    dialog = page.locator("dialog[open]")
    dialog.locator("#appointment-reason").fill("Richiesta sintetica C10.2.1")
    button(dialog, "Annulla appuntamento").click()
    dialog.locator(".alert").wait_for()
    button(dialog, "Indietro").click()
    page.wait_for_function("() => !document.querySelector('#overlay-root dialog[open]')")
    at_widths(test, page, "visit-verify-required", axe, "Verifica lo stato aggiornato", ["Verifica lo stato aggiornato della visita prima di qualsiasi altra operazione"])
    page.context.close()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "outcomes"
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        lane = Lane(browser, json.load(sys.stdin))
        try:
            {"outcomes": steps, "responsive": responsive}[mode](lane)
        except Exception as error:  # noqa: BLE001 - recorded and turned into a non-zero exit below
            lane.result["errors"].append(str(error).splitlines()[0][:400])
        print("C1021_RESULT " + json.dumps(lane.result, ensure_ascii=False, default=str))
        sys.exit(1 if lane.result["errors"] else 0)
