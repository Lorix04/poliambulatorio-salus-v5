"""C10.2 A browser lane: the server clock decides the Patient 24-hour window (D-C101-01 option B).

The server runs on a settable test clock moved through the harness endpoint /__qa/clock (test server only). The browser
clock is shifted with Playwright clock emulation (page.clock.set_fixed_time: Date is fixed, timers keep running). Every
observation is recorded and printed as one C102_RESULT JSON line; the pytest wrapper asserts the matrix and the PostgreSQL
state, so a red run still reports every cell.
"""

from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

from browser_macro_sprint import Rehearsal, button

DAY = timedelta(hours=24)
RESIDUALS = {"24h-1s": DAY - timedelta(seconds=1), "24h": DAY, "24h+1s": DAY + timedelta(seconds=1)}
SKEWS = (-120, 0, 120)
EVIDENCE = Path(os.environ.get("SALUS_C102_EVIDENCE", "."))
NOTE_CLOSED = "Mancano meno di 24 ore"
NOTE_UNKNOWN = "Non è stato possibile verificare"
MEASURE = """() => ({viewport: document.documentElement.clientWidth, width: document.documentElement.scrollWidth})"""
# C11 P1/P2/P3: «Sposta» and «Annulla» open the change sheet (patient-change-sheet.mjs), a modal dialog in #overlay-root. While it
# is open the page behind it is inert (no accessible roles), so the offered commands are counted in the action area by class;
# the visible labels are «Sposta»/«Annulla» and the accessible names stay «Sposta appuntamento»/«Annulla appuntamento».
ACCESSIBLE_NAME = "(node) => node ? (node.getAttribute('aria-label') || node.innerText || node.textContent || '').trim() : null"
FOCUS_NAME = "() => (" + ACCESSIBLE_NAME + ")(document.activeElement)"


def sheet(page):
    return page.locator("dialog.bottom-sheet[open]")


def offered(page):
    """the commands the action area offers (by class: valid also behind the open sheet)."""
    return {"reschedule": page.locator(".patient-appointment-detail__actions .visit-detail__move").count(),
            "cancel": page.locator(".patient-appointment-detail__actions .visit-detail__cancel").count()}


def day_label(page, iso):
    return page.evaluate("(d) => import('/js/patient-change-sheet.mjs').then((m) => m.sheetDayLabel(d))", iso)


def choose_day(page, iso):
    """«Sposta» is open on step 1: the day `iso` in the calendar (moving forward month by month), then its free times."""
    day = sheet(page).locator(f'.inline-calendar__day[data-date="{iso}"]')
    for _ in range(4):
        if day.count():
            break
        sheet(page).get_by_role("button", name="Mese successivo").click()
    day.click()
    sheet(page).locator(".change-sheet__subtitle").filter(has_text=day_label(page, iso)).wait_for()


def first_time(page):
    """step 2: the first free time, then «Continua» (step 3, the confirmation)."""
    sheet(page).locator(".slot-picker__row").first.click()
    sheet(page).get_by_role("button", name="Continua", exact=False).click()
    sheet(page).get_by_role("button", name="Conferma spostamento").wait_for()


class Lane(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.result = {"cases": [], "notes": []}
        self.instant = datetime.fromisoformat(config["now"])

    def open(self, role, *args, fixed_time=None, **kwargs):
        # The session-expiry warning (app.mjs) is scheduled from the browser clock; unless a case skews the browser on purpose,
        # its Date is fixed to the synthetic server instant so that warning cannot fire because of the harness itself.
        return super().open(role, *args, fixed_time=fixed_time or self.instant, **kwargs)

    def server(self, instant):
        self.instant = instant
        request = Request(self.origin + "/__qa/clock", data=json.dumps({"instant": instant.isoformat()}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=5) as response:
            assert response.status == 200

    def write(self, page, path, body, headers):
        csrf = self.get(page, "/auth/session").json()["data"]["csrf_token"]
        return page.request.post(self.origin + "/api/v2" + path, data=body,
                                 headers={"Origin": self.origin, "X-CSRF-Token": csrf, **headers})

    def slots(self, page, day):
        cfg = self.config
        listed = self.get(page, "/availability", params={"service_public_id": cfg["service"], "location_public_id": cfg["site"],
                                                          "date_from": day, "date_to": day})
        assert listed.status == 200, listed.status
        return listed.json()["items"]

    def book(self, page, count):
        """count independent BOOKED visits of the linked Patient, one per available weekday (no overlap)."""
        rows, day = [], date.fromisoformat(self.config["available"])
        while len(rows) < count:
            free = self.slots(page, day.isoformat())
            if free:
                slot = free[len(free) // 2]
                made = self.write(page, "/appointments", {
                    "service_public_id": self.config["service"], "location_public_id": self.config["site"],
                    "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"]},
                    {"Idempotency-Key": f"c102-{day.isoformat()}-{len(rows)}"})
                assert made.status == 201, made.status
                rows.append(made.json()["data"])
            day += timedelta(days=7)
        return rows, day

    def detail(self, page, public_id):
        self.go(page, "/app/patient/appointments/" + public_id)
        page.locator(".patient-appointment-detail").wait_for()
        return {"reschedule": button(page, "Sposta appuntamento").count(), "cancel": button(page, "Annulla appuntamento").count(),
                "note_closed": page.get_by_role("note").filter(has_text=NOTE_CLOSED).count(),
                "note_unknown": page.get_by_role("note").filter(has_text=NOTE_UNKNOWN).count(),
                "refresh_button": button(page, "Aggiorna").count()}

    def shot(self, page, name):
        folder = EVIDENCE / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        # the evidence is the action area (note, «Aggiorna» or the two commands): bring it into the viewport first
        target = page.locator("[role=note], .visit-detail__cancel, [role=dialog][open], dialog[open]").last
        if target.count():
            target.scroll_into_view_if_needed()
        page.screenshot(path=folder / f"{name}.png", animations="disabled")

    def counter(self, page, public_id):
        seen = {"get": 0, "post": 0}
        def on_request(request):
            if request.url.endswith("/api/v2/appointments/" + public_id) and request.method == "GET":
                seen["get"] += 1
            if f"/api/v2/appointments/{public_id}/" in request.url and request.method == "POST":
                seen["post"] += 1
        page.on("request", on_request)
        return seen


def matrix(test):
    """Residual 24 h -1 s / 24 h / 24 h +1 s x browser -120 s / 0 / +120 s, for both commands, on independent visits."""
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    booker = test.open("PATIENT")
    rows, far = test.book(booker, 6)
    booker.context.close()
    cases = [(operation, label) for operation in ("cancel", "reschedule") for label in RESIDUALS]
    plan = sorted(zip(rows, cases), key=lambda item: item[0]["starts_at"])
    for row, (operation, label) in plan:
        starts = datetime.fromisoformat(row["starts_at"])
        server_now = starts - RESIDUALS[label]
        test.server(server_now)
        case = {"operation": operation, "residual": label, "public_id": row["public_id"], "starts_at": row["starts_at"],
                "server_now": server_now.isoformat(), "dom": {}}
        for skew in SKEWS:
            page = test.open("PATIENT", 390, fixed_time=server_now + timedelta(seconds=skew))
            case["dom"][str(skew)] = {**test.detail(page, row["public_id"]),
                                      "browser_now": page.evaluate("new Date().toISOString()")}
            if skew != 0:
                test.shot(page, f"matrix-{operation}-{label}-browser{skew:+d}s")
            page.context.close()
        page = test.open("PATIENT", fixed_time=server_now)
        current = test.get(page, "/appointments/" + row["public_id"])
        case["read_window"] = current.json()["data"].get("patient_change_window")
        headers = {"If-Match": current.headers.get("etag")}
        if operation == "cancel":
            sent = test.write(page, f"/appointments/{row['public_id']}/cancel", {"reason_code": "PATIENT_REQUEST"}, headers)
        else:
            target = test.slots(page, far.isoformat())[0]
            case["target_starts_at"] = target["starts_at"]
            sent = test.write(page, f"/appointments/{row['public_id']}/reschedule", {
                "starts_at": target["starts_at"], "practitioner_public_id": target["practitioner_public_id"],
                "reason_code": "PATIENT_REQUEST"}, headers)
        case["command"] = {"status": sent.status, "code": None if sent.ok else sent.json().get("code")}
        if operation == "cancel" and sent.ok:
            case["after_cancel"] = test.detail(page, row["public_id"])     # already cancelled: nothing offered, no reason
            test.shot(page, f"matrix-cancelled-{label}")
        page.context.close()
        test.result["cases"].append(case)


def open_page_409(test, rows):
    """The page (cancel) or the dialog (reschedule) is already open; the server time passes the threshold before the write."""
    for row, operation in zip(rows, ("cancel", "reschedule")):
        starts = datetime.fromisoformat(row["starts_at"])
        test.server(starts - DAY - timedelta(seconds=30))
        page = test.open("PATIENT", 390)
        seen = test.counter(page, row["public_id"])
        case = {"case": f"open-{operation}-409", "public_id": row["public_id"], "before": test.detail(page, row["public_id"])}
        if operation == "cancel":
            trigger = button(page, "Annulla appuntamento")
            trigger.click()
            dialog = sheet(page)
            confirm = button(dialog, "Sì, annulla la visita")
        else:
            trigger = button(page, "Sposta appuntamento")      # C11: the sheet opens from «Sposta»; day, time, then the confirmation
            trigger.click()
            dialog = sheet(page)
            choose_day(page, test.config["far"])
            first_time(page)
            confirm = button(dialog, "Conferma spostamento")
        test.server(starts - DAY + timedelta(seconds=1))
        with page.expect_response(lambda r: r.url.endswith("/" + operation) and r.request.method == "POST") as answer:
            confirm.click()
        case["command"] = {"status": answer.value.status, "code": answer.value.json().get("code")}
        alert = dialog.get_by_role("alert")
        alert.wait_for()
        case["alert"] = alert.inner_text()
        test.shot(page, f"open-{operation}-409")
        page.wait_for_timeout(1500)        # observation window: a second command would be sent here (none expected)
        case["posts"] = seen["post"]
        dialog.press("Escape")
        # C10.2.1 (DECISIONS_C10_2_1 §3): after the 409 the trigger is withdrawn (cancel) or disabled (slot); the focus is read
        # once the dialog has closed, on the next frame, and the trigger is inspected only if it still exists
        page.wait_for_function("() => !document.querySelector('#overlay-root dialog[open]')")
        case["focus_after_escape"] = page.evaluate("() => new Promise((done) => requestAnimationFrame(() => done(document.activeElement && document.activeElement.textContent.trim())))")
        case["focus_on_trigger"] = trigger.count() == 1 and trigger.first.evaluate("node => node === document.activeElement")
        case["other_patient"] = test.get(test.open("OTHER_PATIENT"), "/appointments/" + row["public_id"]).status
        page.context.close()
        test.result["cases"].append(case)


def threshold_timer(test, rows):
    """One re-read just after the server threshold; with the server still open it stops after the bounded number of reads."""
    advancing, frozen = rows
    starts = datetime.fromisoformat(advancing["starts_at"])
    test.server(starts - DAY - timedelta(seconds=3))
    page = test.open("PATIENT", 390)
    seen = test.counter(page, advancing["public_id"])
    before = test.detail(page, advancing["public_id"])
    test.server(starts - DAY + timedelta(seconds=2))               # server time passes the threshold while the page is open
    note = page.get_by_role("note").filter(has_text=NOTE_CLOSED)
    note.wait_for(timeout=12000)
    after = {"reschedule": button(page, "Sposta appuntamento").count(), "cancel": button(page, "Annulla appuntamento").count()}
    reads_when_closed = seen["get"]
    page.wait_for_timeout(6000)        # observation window: no further automatic read once closed
    test.shot(page, "timer-closed")
    test.result["cases"].append({"case": "timer-closes", "before": before, "after": after, "gets_at_close": reads_when_closed,
                                 "gets_after_window": seen["get"], "posts": seen["post"]})
    page.context.close()
    starts = datetime.fromisoformat(frozen["starts_at"])
    test.server(starts - DAY - timedelta(seconds=1))               # the server clock does not move: open on every re-read
    page = test.open("PATIENT", 390)
    seen = test.counter(page, frozen["public_id"])
    test.detail(page, frozen["public_id"])
    page.wait_for_timeout(9000)        # observation window: 3 bounded re-reads at ~2 s, then none
    test.result["cases"].append({"case": "timer-bounded", "gets": seen["get"], "posts": seen["post"],
                                 "still_offered": button(page, "Annulla appuntamento").count()})
    page.context.close()


def tab_return(test, row):
    """Return to the tab after the threshold: the action area follows the server, the typed reschedule date stays."""
    starts = datetime.fromisoformat(row["starts_at"])
    test.server(starts - DAY - timedelta(seconds=600))
    page = test.open("PATIENT", 390)
    seen = test.counter(page, row["public_id"])
    before = test.detail(page, row["public_id"])
    button(page, "Sposta appuntamento").click()
    choose_day(page, test.config["far"])          # C11: the chosen day of the sheet is the value that must survive the re-read
    test.server(starts - DAY + timedelta(seconds=1))
    other = page.context.new_page()
    other.bring_to_front()
    hidden = page.evaluate("document.visibilityState")
    mechanism = "real tab switch (bring_to_front)"
    if hidden != "hidden":
        mechanism = "SIMULATED visibilitychange (document.visibilityState overridden in the page)"
        page.evaluate("""() => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
                                 document.dispatchEvent(new Event('visibilitychange')); }""")
    page.bring_to_front()
    if mechanism.startswith("SIMULATED"):
        page.evaluate("""() => { Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
                                 document.dispatchEvent(new Event('visibilitychange')); }""")
    page.locator("[role=note]").filter(has_text=NOTE_CLOSED).wait_for(timeout=5000)     # behind the sheet: located by role attribute
    gets_after_return = seen["get"]
    if mechanism.startswith("SIMULATED"):     # an immediate second return is throttled
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    else:
        other.bring_to_front(); page.bring_to_front()
    page.wait_for_timeout(1500)        # observation window for the throttled second return
    test.shot(page, "tab-return-closed")
    test.result["cases"].append({"case": "tab-return", "mechanism": mechanism, "before": before,
                                 "after": offered(page),
                                 "typed_date": sheet(page).locator(".change-sheet__subtitle").inner_text().split(" · ")[0],
                                 "expected_date": day_label(page, test.config["far"]),
                                 "panel_visible": sheet(page).is_visible(),
                                 "gets_after_return": gets_after_return, "gets_after_second_return": seen["get"], "posts": seen["post"]})
    page.context.close()


def missing_data(test, row):
    """SIMULATED: the detail response is altered in the browser (route) to drop patient_change_window."""
    starts = datetime.fromisoformat(row["starts_at"])
    test.server(starts - DAY - timedelta(hours=2))
    page = test.open("PATIENT", 390)
    def strip(route):
        response = route.fetch()
        body = response.json()
        body["data"].pop("patient_change_window", None)
        route.fulfill(response=response, json=body)
    page.route("**/api/v2/appointments/" + row["public_id"], strip)
    missing = test.detail(page, row["public_id"])
    test.shot(page, "missing-data")
    page.unroute("**/api/v2/appointments/" + row["public_id"])
    button(page, "Aggiorna").click()
    button(page, "Annulla appuntamento").wait_for(timeout=5000)
    recovered = {"reschedule": button(page, "Sposta appuntamento").count(), "cancel": button(page, "Annulla appuntamento").count(),
                 "note_unknown": page.get_by_role("note").filter(has_text=NOTE_UNKNOWN).count()}
    test.result["cases"].append({"case": "missing-data", "mechanism": "SIMULATED response (page.route)", "missing": missing, "recovered": recovered})
    page.context.close()


def focus_after_reread(test, rows):
    """Review F1/F2 (keyboard): a re-read never leaves the focus on <body>.
    F1: the focus is on «Annulla appuntamento», a return to the tab re-reads, the window is still open -> the focus stays.
    F2: the cancel dialog is open, the server passes the threshold, the timer re-reads and withdraws the dialog's trigger;
    Escape closes the dialog -> the focus goes to the closed-window note (not to <body>)."""
    still_open, closing = rows
    starts = datetime.fromisoformat(still_open["starts_at"])
    test.server(starts - DAY - timedelta(hours=3))
    page = test.open("PATIENT", 390)
    seen = test.counter(page, still_open["public_id"])
    test.detail(page, still_open["public_id"])
    button(page, "Annulla appuntamento").focus()
    gets = seen["get"]
    page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")      # the page is visible: one re-read
    page.wait_for_timeout(1500)        # observation window for the re-read answer
    test.result["cases"].append({"case": "focus-kept-on-reread", "mechanism": "visibilitychange dispatched on the visible page",
                                 "rereads": seen["get"] - gets, "focused": focused(page), "posts": seen["post"]})
    page.context.close()
    starts = datetime.fromisoformat(closing["starts_at"])
    test.server(starts - DAY - timedelta(seconds=3))
    page = test.open("PATIENT", 390)
    seen = test.counter(page, closing["public_id"])
    test.detail(page, closing["public_id"])
    button(page, "Annulla appuntamento").click()
    sheet(page).wait_for()
    test.server(starts - DAY + timedelta(seconds=2))               # the threshold passes while the dialog is open
    page.wait_for_function("() => !document.querySelector('.patient-appointment-detail__actions .button--danger')", timeout=12000)
    in_dialog = page.evaluate("() => Boolean(document.querySelector('dialog[open]')?.contains(document.activeElement))")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog[open]')")
    page.wait_for_timeout(300)         # the dialog's close handlers run in a later task
    test.shot(page, "focus-after-withdrawn-trigger")
    test.result["cases"].append({"case": "focus-after-withdrawn-trigger", "focus_in_dialog_before_escape": in_dialog,
                                 "focused": focused(page), "posts": seen["post"]})
    page.context.close()


def focused(page):
    return page.evaluate("""() => { const node = document.activeElement;
        return {tag: node ? node.tagName.toLowerCase() : null, role: node?.getAttribute('role') || null,
                text: (node?.getAttribute('aria-label') || node?.innerText || node?.textContent || '').trim().slice(0, 120)}; }""")


def dedicated(test):
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    booker = test.open("PATIENT")
    rows, far = test.book(booker, 8)
    booker.context.close()
    test.config["far"] = far.isoformat()
    rows.sort(key=lambda row: row["starts_at"])
    open_page_409(test, rows[0:2])
    threshold_timer(test, rows[2:4])
    tab_return(test, rows[4])
    missing_data(test, rows[5])
    focus_after_reread(test, rows[6:8])
    test.result["rows"] = [row["public_id"] for row in rows]


def responsive(test):
    """Open and closed detail at 320/390/768/1440 px: no horizontal overflow, keyboard path, scoped axe."""
    axe = os.environ.get("SALUS_C102_AXE")
    assert axe and Path(axe).is_file(), "axe-core is required for this lane (SALUS_C102_AXE)"
    test.result["axe_sha256"] = sha256(Path(axe).read_bytes()).hexdigest()
    t0 = datetime.fromisoformat(test.config["now"])
    test.server(t0)
    booker = test.open("PATIENT")
    rows, _far = test.book(booker, 2)
    booker.context.close()
    rows.sort(key=lambda row: row["starts_at"])
    for row, state, residual in ((rows[0], "open", DAY + timedelta(hours=1)), (rows[1], "closed", DAY - timedelta(hours=1))):
        starts = datetime.fromisoformat(row["starts_at"])
        test.server(starts - residual)
        page = test.open("PATIENT", 1440)
        for width in (320, 390, 768, 1440):
            page.set_viewport_size({"width": width, "height": 844 if width < 500 else 900})
            dom = test.detail(page, row["public_id"])
            page.evaluate("document.fonts.ready")
            geometry = page.evaluate(MEASURE)
            test.shot(page, f"responsive-{state}-{width}")
            page.add_script_tag(path=axe)
            audit = page.evaluate("""async () => { const r = await axe.run('main', {resultTypes: ['violations', 'incomplete']});
              return {violations: r.violations.map(v => [v.id, v.impact, v.nodes.length]), incomplete: r.incomplete.map(v => [v.id, v.nodes.length])}; }""")
            keyboard = None
            if width in (390, 1440):
                page.locator("#main-content").focus()
                order = []
                for _ in range(40):
                    page.keyboard.press("Tab")
                    order.append((page.evaluate(FOCUS_NAME) or "")[:40])
                    if order[-1] == "Annulla appuntamento":
                        break
                keyboard = {"reached": order[-1], "has_move": "Sposta appuntamento" in order, "steps": len(order)}
                if state == "open" and order[-1] == "Annulla appuntamento":
                    page.keyboard.press("Enter")
                    keyboard["dialog"] = page.get_by_role("dialog").is_visible()
                    page.keyboard.press("Escape")
                    keyboard["focus_back"] = button(page, "Annulla appuntamento").evaluate("node => node === document.activeElement")
            test.result["cases"].append({"case": f"responsive-{state}-{width}", "dom": dom, "geometry": geometry, "axe": audit, "keyboard": keyboard})
        page.context.close()


if __name__ == "__main__":
    mode = sys.argv[1]
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        lane = Lane(browser, json.load(sys.stdin))
        try:
            {"matrix": matrix, "dedicated": dedicated, "responsive": responsive}[mode](lane)
        finally:
            print("C102_RESULT " + json.dumps(lane.result, ensure_ascii=False))
