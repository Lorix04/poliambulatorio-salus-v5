"""C10.2.1 Patient browser lane on the real server (settable server clock, Playwright browser clock), three modes:

session  (EXT-C102-01) the automatic re-reads of the detail (timer, tab return) leave last_seen_at / idle_expires_at /
         absolute_expires_at of the page's own session unchanged; «Aggiorna» (a normal read) moves them; an expired session
         stays expired and nothing is sent. The three columns are read by the harness route /__qa/session-times of the test
         server (a database read outside the authenticated channel: no cookie, only id and the three instants).
matrix18 (EXT-C102-03) 3 residuals (24h-1s, 24h, 24h+1s) x 3 browser clocks (-120 s, 0, +120 s) x 2 operations, each cell on its
         own visit: DOM observation, then the command the page offers is sent from the page; when the page offers nothing the
         API refusal is proven separately (labelled API).
staff    (EXT-C102-03) Reception reschedules / cancels while the Patient card is open with the panel filled: the card says it is
         superseded and suspends its commands; «Ricarica i dettagli» makes it coherent; the old ETag is refused by the API.
responsive the superseded card (notice, «Ricarica i dettagli», suspended panel with its values) and a BOOKED visit whose start the
         server instant has reached, at 320/390/768/1440 px: no horizontal overflow, keyboard path, axe scoped to <main>.
Every observation is printed as one C1021_RESULT JSON line; the pytest wrapper asserts it and PostgreSQL.
"""

from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

from playwright.sync_api import expect, sync_playwright

from browser_c102_patient_window import DAY, FOCUS_NAME, NOTE_CLOSED, RESIDUALS, SKEWS, Lane as WindowLane, choose_day, day_label, first_time, offered, sheet
from browser_macro_sprint import button

STALE = "L’appuntamento è stato aggiornato. Ricarica i dettagli prima di continuare."
STARTED = "L’orario previsto per la visita è stato raggiunto. Contatta la segreteria del centro."
VISIBLE = """() => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
                     document.dispatchEvent(new Event('visibilitychange')); }"""


class Lane(WindowLane):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.config["server_now"] = config["now"]

    def qa(self, path, payload):
        request = Request(self.origin + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
                          method="POST")
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def sessions(self, actor="PATIENT"):
        return self.qa("/__qa/session-times", {"actor": actor})["sessions"]

    def book_many(self, page, count, per_day=3):
        """`count` independent BOOKED visits of the linked Patient, `per_day` distinct times per available weekday."""
        rows, day = [], date.fromisoformat(self.config["available"])
        while len(rows) < count:
            free = sorted({slot["starts_at"]: slot for slot in self.slots(page, day.isoformat())}.values(), key=lambda s: s["starts_at"])
            picks = [free[index] for index in sorted({0, len(free) // 2, len(free) - 1})][:per_day] if free else []
            for slot in picks:
                if len(rows) == count:
                    break
                made = self.write(page, "/appointments", {
                    "service_public_id": self.config["service"], "location_public_id": self.config["site"],
                    "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"]},
                    {"Idempotency-Key": f"c1021-{slot['starts_at']}"})
                assert made.status == 201, (made.status, made.text()[:300])
                rows.append(made.json()["data"])
            day += timedelta(days=7)
        return rows, day

    @staticmethod
    def detail_now(page):
        # C11: counted by class in the action area (a reopened sheet makes the page behind it inert)
        return {**offered(page), "card": page.locator(".patient-appointment-detail").inner_text()}

    def reads(self, page, public_id):
        """Every GET of the visit with its X-Salus-Background header, and the POST count, as the browser sent them."""
        seen = {"gets": [], "post": 0}

        def on_request(request):
            if request.url.split("?")[0].endswith("/api/v2/appointments/" + public_id) and request.method == "GET":
                seen["gets"].append(request.headers.get("x-salus-background"))
            if f"/api/v2/appointments/{public_id}/" in request.url and request.method == "POST":
                seen["post"] += 1
        page.on("request", on_request)
        return seen


def times(test, session_id):
    row = next(item for item in test.sessions() if item["id"] == session_id)
    return {key: row[key] for key in ("last_seen_at", "idle_expires_at", "absolute_expires_at", "revoked_at")}


def session(test):
    booker = test.open("PATIENT")
    rows, _ = test.book_many(booker, 1)
    booker.context.close()
    row = rows[0]
    starts = datetime.fromisoformat(row["starts_at"])
    t0 = starts - DAY - timedelta(seconds=4)        # the window closes 4 s after T0: one timer re-read ~5 s after the load
    test.server(t0)
    known = {item["id"] for item in test.sessions()}
    page = test.open("PATIENT", 390)
    mine = [item["id"] for item in test.sessions() if item["id"] not in known]
    assert len(mine) == 1, mine
    sid = mine[0]
    seen = test.reads(page, row["public_id"])
    test.go(page, "/app/patient/appointments/" + row["public_id"])
    page.locator(".patient-appointment-detail").wait_for()
    case = {"case": "session", "public_id": row["public_id"], "t0": t0.isoformat(), "steps": []}
    def step(name, **extra):
        case["steps"].append({"step": name, "times": times(test, sid), "gets": list(seen["gets"]), "post": seen["post"], **extra})
    step("after-first-load")
    test.server(t0 + timedelta(minutes=10))         # from here a touching read would move last_seen_at to T0+10 min
    page.get_by_role("note").filter(has_text=NOTE_CLOSED).wait_for(timeout=12000)      # the timer re-read happened
    step("after-timer")
    # tab return: the real GET is forwarded (route.fetch); the harness removes patient_change_window from that one answer so the
    # page shows «Aggiorna» (only the body is altered, after the server has answered)
    state = {"armed": True}
    def drop_window(route):
        if route.request.method != "GET" or not state["armed"]:
            route.continue_(); return
        state["armed"] = False
        response = route.fetch(); body = response.json(); body["data"]["patient_change_window"] = None
        route.fulfill(response=response, body=json.dumps(body))
    page.route("**/api/v2/appointments/" + row["public_id"], drop_window)
    page.evaluate(VISIBLE)
    button(page, "Aggiorna").wait_for(timeout=8000)
    step("after-tab-return", mechanism="real GET forwarded; patient_change_window removed from that answer by the harness")
    test.server(t0 + timedelta(minutes=20))
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments/" + row["public_id"]) and r.request.method == "GET"):
        button(page, "Aggiorna").click()
    step("after-manual-refresh", server_now=(t0 + timedelta(minutes=20)).isoformat())
    test.server(t0 + timedelta(minutes=20 + 61))     # the Patient idle limit (60 min) has passed: the session is expired
    page.wait_for_timeout(15500)                     # tab-return throttle (15 s) since the previous return
    with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments/" + row["public_id"]) and r.request.method == "GET") as answer:
        page.evaluate(VISIBLE)
    page.wait_for_timeout(1500)
    step("after-expired-return", status=answer.value.status, url=page.url.replace(test.origin, ""))
    manual = page.request.get(test.origin + "/api/v2/appointments/" + row["public_id"])     # a normal read after the expiry
    step("after-expired-manual", status=manual.status)
    test.shot(page, "E01-session-expired")
    test.result["cases"].append(case)
    page.context.close()


def matrix18(test):
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    booker = test.open("PATIENT")
    rows, far = test.book_many(booker, 18)
    booker.context.close()
    cells = [(operation, label, skew) for operation in ("cancel", "reschedule") for label in RESIDUALS for skew in SKEWS]
    plan = sorted(zip(rows, cells), key=lambda item: item[0]["starts_at"])
    for row, (operation, label, skew) in plan:
        starts = datetime.fromisoformat(row["starts_at"])
        server_now = starts - RESIDUALS[label]
        test.server(server_now)
        page = test.open("PATIENT", 390, fixed_time=server_now + timedelta(seconds=skew))
        seen = test.reads(page, row["public_id"])
        dom = test.detail(page, row["public_id"])
        case = {"operation": operation, "residual": label, "skew": skew, "public_id": row["public_id"], "starts_at": row["starts_at"],
                "server_now": server_now.isoformat(), "browser_now": page.evaluate("new Date().toISOString()"), "dom": dom}
        test.shot(page, f"m18-{operation}-{label}-browser{skew:+d}s")
        if dom["cancel"] and dom["reschedule"]:
            case["mechanism"] = "UI"                        # the page offers the command: the user sends it from the page
            if operation == "cancel":
                button(page, "Annulla appuntamento").click()
                dialog = sheet(page)
                with page.expect_response(lambda r: r.url.endswith("/cancel") and r.request.method == "POST") as answer:
                    button(dialog, "Sì, annulla la visita").click()
            else:
                button(page, "Sposta appuntamento").click()          # C11: the sheet - day, time, confirmation
                choose_day(page, far.isoformat())
                first_time(page)
                case["target_label"] = sheet(page).locator(".change-sheet__compare").inner_text()
                dialog = sheet(page)
                with page.expect_response(lambda r: r.url.endswith("/reschedule") and r.request.method == "POST") as answer:
                    button(dialog, "Conferma spostamento").click()
                case["target_starts_at"] = answer.value.json()["data"]["starts_at"] if answer.value.ok else None
            case["command"] = {"status": answer.value.status, "code": None if answer.value.ok else answer.value.json().get("code")}
            page.wait_for_timeout(800)
        else:
            case["mechanism"] = "API (the page offered no command)"
            current = test.get(page, "/appointments/" + row["public_id"])
            headers = {"If-Match": current.headers.get("etag")}
            if operation == "cancel":
                sent = test.write(page, f"/appointments/{row['public_id']}/cancel", {"reason_code": "PATIENT_REQUEST"}, headers)
            else:
                target = test.slots(page, far.isoformat())[0]
                sent = test.write(page, f"/appointments/{row['public_id']}/reschedule", {
                    "starts_at": target["starts_at"], "practitioner_public_id": target["practitioner_public_id"],
                    "reason_code": "PATIENT_REQUEST"}, headers)
            case["command"] = {"status": sent.status, "code": None if sent.ok else sent.json().get("code")}
        case["ui_posts"] = seen["post"]
        page.context.close()
        test.result["cases"].append(case)


def staff(test):
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    reception = test.open("RECEPTION")               # the first staff login enrols TOTP on the unmoved server instant
    reception.context.close()
    booker = test.open("PATIENT")
    rows, far = test.book_many(booker, 2)
    booker.context.close()
    for row, change in zip(rows, ("reschedule", "cancel")):
        starts = datetime.fromisoformat(row["starts_at"])
        test.server(starts - DAY - timedelta(hours=2))         # the window is open: the Patient is offered both commands
        page = test.open("PATIENT", 390)
        seen = test.reads(page, row["public_id"])
        before = test.detail(page, row["public_id"])
        old_etag = test.get(page, "/appointments/" + row["public_id"]).headers.get("etag")
        button(page, "Sposta appuntamento").click()
        choose_day(page, far.isoformat())                          # C11: the sheet is on step 2 with the times of that day
        expect(sheet(page).locator(".slot-picker__row").first).to_be_visible()
        staff_page = test.open("RECEPTION")
        current = test.get(staff_page, "/appointments/" + row["public_id"])
        headers = {"If-Match": current.headers.get("etag")}
        if change == "reschedule":
            target = test.slots(staff_page, (far + timedelta(days=7)).isoformat())[0]
            sent = test.write(staff_page, f"/appointments/{row['public_id']}/reschedule", {
                "starts_at": target["starts_at"], "practitioner_public_id": target["practitioner_public_id"],
                "reason_code": "ORGANIZZAZIONE_C1021"}, headers)
        else:
            sent = test.write(staff_page, f"/appointments/{row['public_id']}/cancel", {"reason_code": "ORGANIZZAZIONE_C1021"}, headers)
        case = {"case": f"staff-{change}", "public_id": row["public_id"], "before": before, "staff_command": sent.status,
                "new_starts_at": sent.json()["data"]["starts_at"] if sent.ok else None}
        staff_page.context.close()                         # after reading the answer (a closed context disposes it)
        page.evaluate(VISIBLE)                             # the Patient comes back to the tab: an automatic (background) read
        page.get_by_text(STALE).first.wait_for(timeout=8000)
        # C11 mapping: the times list is the listbox (aria-disabled), the step's command is «Continua», the kept value is the
        # sheet's day; a scripted click on a time and on «Continua» must not reach the confirmation (step 3)
        commands = offered(page)
        case["stale"] = {"commands": commands["reschedule"] + commands["cancel"],
                         "slot_disabled": sheet(page).locator(".slot-picker__scroll").get_attribute("aria-disabled") == "true",
                         "search_disabled": sheet(page).locator(".change-sheet__primary").is_disabled(),
                         "date_kept": sheet(page).locator(".change-sheet__subtitle").inner_text().startswith(day_label(page, far.isoformat())),
                         "panel_notice": sheet(page).locator(".patient-reschedule-suspended").inner_text()}
        page.evaluate("""() => { document.querySelector('dialog[open] .slot-picker__row')?.click();
                                 document.querySelector('dialog[open] .change-sheet__primary')?.click(); }""")
        case["stale"]["dialog_after_slot_click"] = sheet(page).locator(".change-sheet__compare").count()
        test.shot(page, f"E03-staff-{change}-stale")
        # the API refuses the superseded reading separately (old If-Match from the page's first reading)
        refused = test.write(page, f"/appointments/{row['public_id']}/cancel", {"reason_code": "PATIENT_REQUEST"}, {"If-Match": old_etag})
        case["old_etag_refusal"] = {"status": refused.status, "code": refused.json().get("code")}
        with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments/" + row["public_id"]) and r.request.method == "GET") as reload:
            button(sheet(page), "Ricarica i dettagli").click()      # C11: the sheet's own action (the page behind has one too)
        case["reload_etag"] = reload.value.headers.get("etag")
        page.locator(".patient-appointment-detail").wait_for()
        page.wait_for_timeout(500)
        case["after_reload"] = {**test.detail_now(page), "stale_text": page.get_by_text(STALE).count(),
                                "focus": page.evaluate("() => document.activeElement === document.body ? 'BODY' : (" + FOCUS_NAME[6:] + ").slice(0, 60)"),
                                "focus_in_sheet": page.evaluate("() => Boolean(document.querySelector('dialog.bottom-sheet[open]')?.contains(document.activeElement))"),
                                "sheet_title": sheet(page).locator(".bottom-sheet__title").inner_text() if sheet(page).count() else None,
                                "date_kept": sheet(page).count() == 1 and sheet(page).locator(".change-sheet__subtitle").inner_text().startswith(day_label(page, far.isoformat()))}
        test.shot(page, f"E03-staff-{change}-reloaded")
        if change == "reschedule" and case["after_reload"]["cancel"]:
            page.keyboard.press("Escape")                      # C11: the reopened «Sposta» sheet is closed, then «Annulla»
            page.wait_for_function("() => !document.querySelector('dialog.bottom-sheet[open]')")
            button(page, "Annulla appuntamento").click()
            dialog = sheet(page)
            with page.expect_response(lambda r: r.url.endswith("/cancel") and r.request.method == "POST") as answer:
                button(dialog, "Sì, annulla la visita").click()
            case["cancel_after_reload"] = {"status": answer.value.status, "if_match": answer.value.request.headers.get("if-match")}
        case["gets"] = seen["gets"]; case["ui_posts"] = seen["post"]
        test.result["cases"].append(case)
        page.context.close()


# --- responsive / keyboard / axe of the states this lot adds (shared by the Patient and Reception lanes) ----------------------
AXE_RUN = """async () => { const r = await axe.run({include: [['main'], ...(document.querySelector('dialog.bottom-sheet[open]') ? [['dialog.bottom-sheet[open]']] : [])]}, {resultTypes: ['violations', 'incomplete']});
  return {violations: r.violations.map(v => [v.id, v.impact, v.nodes.length]), incomplete: r.incomplete.map(v => [v.id, v.nodes.length])}; }"""
MEASURE = "() => ({viewport: document.documentElement.clientWidth, width: document.documentElement.scrollWidth})"
WIDTHS = (320, 390, 768, 1440)


def tab_to(page, target, limit=45):
    """Tab from the page's main landmark until `target` (button text) has the focus; the order is recorded."""
    page.locator("#main-content").focus()
    order = []
    for _ in range(limit):
        page.keyboard.press("Tab")
        order.append((page.evaluate(FOCUS_NAME) or "")[:40])
        if order[-1] == target:
            break
    return {"target": target, "reached": order[-1] if order else None, "steps": len(order)}


def at_widths(test, page, state, axe, target, texts):
    """The same live state (no navigation) at 320/390/768/1440 px: geometry, screenshot, scoped axe, keyboard at 390/1440."""
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 844 if width < 500 else 900})
        page.evaluate("document.fonts.ready")
        page.wait_for_function("() => document.documentElement.clientWidth === %d || document.documentElement.clientWidth < %d" % (width, width))
        geometry = page.evaluate(MEASURE)
        test.shot(page, f"responsive-{state}-{width}")
        if not page.evaluate("typeof axe !== 'undefined'"):
            page.add_script_tag(path=axe)
        audit = page.evaluate(AXE_RUN)
        keyboard = tab_to(page, target) if target and width in (390, 1440) else None
        seen = {text: page.get_by_text(text).first.is_visible() if page.get_by_text(text).count() else False for text in texts}
        test.result["cases"].append({"case": f"responsive-{state}-{width}", "state": state, "width": width, "geometry": geometry,
                                     "axe": audit, "keyboard": keyboard, "texts": seen})


def responsive(test):
    axe = os.environ.get("SALUS_C102_AXE")
    assert axe and Path(axe).is_file(), "axe-core is required for this lane (SALUS_C102_AXE)"
    test.result["axe_sha256"] = sha256(Path(axe).read_bytes()).hexdigest()
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    reception = test.open("RECEPTION")               # the first staff login enrols TOTP on the unmoved server instant
    reception.context.close()
    booker = test.open("PATIENT")
    rows, far = test.book_many(booker, 2)
    booker.context.close()
    stale_row, started_row = rows
    test.result["rows"] = [stale_row["public_id"], started_row["public_id"]]
    # superseded card: the panel is filled, Reception cancels the visit, the Patient comes back to the tab
    starts = datetime.fromisoformat(stale_row["starts_at"])
    test.server(starts - DAY - timedelta(hours=2))
    page = test.open("PATIENT", 1440)
    test.detail(page, stale_row["public_id"])
    button(page, "Sposta appuntamento").click()
    choose_day(page, far.isoformat())
    expect(sheet(page).locator(".slot-picker__row").first).to_be_visible()
    staff_page = test.open("RECEPTION")
    current = test.get(staff_page, "/appointments/" + stale_row["public_id"])
    sent = test.write(staff_page, f"/appointments/{stale_row['public_id']}/cancel", {"reason_code": "ORGANIZZAZIONE_C1021"},
                      {"If-Match": current.headers.get("etag")})
    test.result["staff_cancel"] = sent.status
    staff_page.context.close()
    page.evaluate(VISIBLE)
    page.get_by_text(STALE).first.wait_for(timeout=8000)
    at_widths(test, page, "stale", axe, "Ricarica i dettagli", [STALE])
    page.context.close()
    # the server instant has reached the start of a BOOKED visit (one minute after it)
    test.server(datetime.fromisoformat(started_row["starts_at"]) + timedelta(minutes=1))
    page = test.open("PATIENT", 1440)
    test.detail(page, started_row["public_id"])
    page.get_by_role("note").filter(has_text=STARTED).wait_for(timeout=8000)    # the card note (the hidden panel repeats it)
    at_widths(test, page, "started", axe, None, [STARTED])
    test.result["started_commands"] = button(page, "Annulla appuntamento").count() + button(page, "Sposta appuntamento").count()
    page.context.close()


if __name__ == "__main__":
    mode = sys.argv[1]
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        lane = Lane(browser, json.load(sys.stdin))
        lane.result["errors"] = []
        try:
            {"session": session, "matrix18": matrix18, "staff": staff, "responsive": responsive}[mode](lane)
        except Exception as error:  # noqa: BLE001 - recorded and turned into a non-zero exit below
            lane.result["errors"].append(str(error).splitlines()[0][:400])
        print("C1021_RESULT " + json.dumps(lane.result, ensure_ascii=False, default=str))
        sys.exit(1 if lane.result["errors"] else 0)
