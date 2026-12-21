"""Browser geometry and workflow contracts on the real synthetic QA server."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data, prepare_encounter
from browser_c102_patient_window import choose_day, first_time, sheet

ROOT = Path(__file__).resolve().parents[1]
VIEWPORTS = ((320, 720), (360, 800), (390, 844), (768, 1024),
             (1024, 768), (1440, 900), (1920, 1080))
EVIDENCE = Path(os.environ["SALUS_MACRO1_EVIDENCE"])
PHASE = os.environ.get("SALUS_MACRO2_PHASE", "local").lower()

MEASURE = """() => {
  const viewport = document.documentElement.clientWidth;
  const body = document.querySelector('main');
  const out = body ? [...body.querySelectorAll('*')].filter(e => {
    if (!e.getClientRects().length || e.closest('[aria-hidden=true]') ||
        getComputedStyle(e).visibility === 'hidden') return false;
    const r = e.getBoundingClientRect();
    return r.width > 0 && (r.right > viewport + 2 || r.left < -2) &&
        !e.closest('.table-scroll, .table-wrap, .table-region');
  }).slice(0, 10).map(e => {
    const r = e.getBoundingClientRect();
    return [e.tagName, e.id, typeof e.className === 'string' ? e.className : '', Math.round(r.left), Math.round(r.right)];
  }) : [];
  return {viewport, width: document.documentElement.scrollWidth, main: body?.scrollWidth,
    headline: body?.querySelector('h1,h2')?.textContent,
    font: body ? getComputedStyle(body).fontFamily : null, out};
}"""


def routes():
    code = (
        "import { ROUTES } from './frontend/v2/js/router.mjs'; "
        "process.stdout.write(JSON.stringify(ROUTES));"
    )
    raw = subprocess.check_output(["node", "--input-type=module", "-e", code], cwd=ROOT, text=True)
    for path, name, role in json.loads(raw):
        if ":context" in path:
            for context in ("patient", "staff", "administration"):
                yield path.replace(":context", context), name, role
        else:
            yield path, name, role


def verified_assets(test):
    page = test.browser.new_page()
    page.goto(test.origin + "/staff/login")
    entries = []
    for url in page.evaluate("""() => [...new Set([
      ...[...document.querySelectorAll('link[rel=stylesheet],script[src]')].map(e => e.href || e.src),
      ...performance.getEntriesByType('resource').map(r => r.name)
    ])].filter(url => url.startsWith(location.origin))"""):
        path = urlsplit(url).path.lstrip("/")
        source = ROOT / "frontend" / "v2" / path
        if source.suffix not in (".css", ".js", ".mjs", ".woff2") or not source.is_file():
            continue
        http = page.request.get(url)
        assert http.ok
        digest = sha256(http.body()).hexdigest()
        assert digest == sha256(source.read_bytes()).hexdigest(), path
        entries.append({"path": path, "sha256": digest})
    assert any(item["path"].endswith("/app.mjs") for item in entries)
    (EVIDENCE / f"{PHASE}-http-assets.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
    page.close()


def capture(page, name):
    folder = EVIDENCE / "screenshots"
    folder.mkdir(exist_ok=True)
    page.screenshot(path=folder / f"{PHASE}-{name}.png", animations="disabled")


class WorkflowRehearsal(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.page_errors = []
        self.console_errors = []
        self.responses = []

    def open(self, *args, **kwargs):
        page = super().open(*args, **kwargs)
        page.on("pageerror", lambda error: self.page_errors.append(str(error)[:220]))
        page.on("console", lambda entry: self.console_errors.append(entry.text[:220]) if entry.type == "error" else None)
        page.on("response", lambda item: self.responses.append({
            "path": urlsplit(item.url).path, "status": item.status, "method": item.request.method,
        }) if urlsplit(item.url).path.startswith("/api/") else None)
        return page

    def save(self, mode):
        name = mode + ("-inside" if self.config["inside"] else "-exact") if mode == "patient" else mode
        if self.config.get("change_date_only"):
            name += "-change-date"
        (EVIDENCE / f"{PHASE}-workflow-{name}.json").write_text(json.dumps({
            "page_errors": self.page_errors, "console_errors": self.console_errors, "responses": self.responses,
        }, indent=2, ensure_ascii=False), encoding="utf-8")


def audit(test):
    verified_assets(test)
    pages = {role: test.open(role) for role in (
        "RECEPTION", "PATIENT", "DOCTOR", "NURSE", "SYSADMIN", "HEALTH_MANAGER", "AUDITOR"
    )}
    reception, doctor, admin = (pages[role] for role in ("RECEPTION", "DOCTOR", "SYSADMIN"))
    encounter, _, _ = prepare_encounter(test, reception, doctor)
    users = test.get(admin, "/admin/users", params={"q": test.config["accounts"]["MANAGED"]}).json()["items"]
    patient_id = test.config["linked_patient"]
    identifiers = {"reception-patient-detail": patient_id, "reception-appointment": test.config["booked"],
                   "patient-appointment": test.config["booked"], "patient-report": test.config["own_report"],
                   "doctor-report": test.config["own_report"], "doctor-report-amend": test.config["own_report"],
                   "administration-user": users[0]["public_id"], "administration-user-assignment": users[0]["public_id"]}
    public = test.browser.new_page()
    audit_rows = []
    errors = []
    for page in [*pages.values(), public]:
        page.on("pageerror", lambda error: errors.append({"message": str(error)[:220]}))
    priority = {"/app/reception/book", "/app/reception/agenda", "/app/reception/patients", "/app/patient/book",
                "/app/reception/appointments/:id", "/app/patient/appointments/:id", "/app/doctor/encounters/:id",
                "/app/nurse/today", "/administration/users/:id/assignment", "/app/manager/availability"}
    for pattern, name, role in sorted(routes(), key=lambda row: row[0] not in priority):
        page = public if role == "public" else pages["RECEPTION" if role == "STAFF_ANY" else role]
        target = pattern.replace(":id", identifiers.get(name, encounter))
        if target == "/administration":
            target += "/"
        response = page.goto(test.origin + target, wait_until="networkidle")
        expect(page.locator("main"), target).to_be_visible()
        page.evaluate("document.fonts.ready")
        for width, height in VIEWPORTS:
            page.set_viewport_size({"width": width, "height": height})
            metrics = page.evaluate(MEASURE)
            evidence = pattern in priority and width in (320, 390, 1440)
            if evidence or metrics["width"] - metrics["viewport"] > 1:
                capture(page, f"{pattern.replace('/', '_').replace(':', '')}-{width}")
            audit_rows.append({"path": pattern, "role": role, "status": response.status,
                               "actual": urlsplit(page.url).path, "height": height, **metrics})
    (EVIDENCE / f"{PHASE}-geometry.json").write_text(
        json.dumps({"visits": audit_rows, "page_errors": errors}, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    assert all(row["status"] == 200 for row in audit_rows)
    print(f"RESPONSIVE_INVENTORY patterns={len(audit_rows)//len(VIEWPORTS)} measurements={len(audit_rows)} page_errors={len(errors)}")


@contextmanager
def trace(page, name):
    # Preserve screenshot and action timelines. Do not retain the network archive,
    # which includes authenticated headers and financial/clinical response bodies.
    folder = EVIDENCE / "traces"
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="salus-trace-") as temporary:
        raw = Path(temporary) / "trace.zip"
        page.context.tracing.start(screenshots=True, snapshots=False)
        try:
            yield
        finally:
            page.context.tracing.stop(path=raw)
            with ZipFile(raw) as source, ZipFile(folder / f"{PHASE}-{name}.zip", "w", ZIP_DEFLATED) as target:
                for member in source.namelist():
                    if member.endswith(".trace") or (member.startswith("resources/page@") and member.endswith(".jpeg")):
                        target.writestr(member, source.read(member))


def reception_booking(test):
    cfg = test.config
    page = test.open("RECEPTION", 390, timezone="Asia/Tokyo")
    change_only = cfg.get("change_date_only", False)
    with trace(page, "reception-date-picker" if change_only else "reception-booking"):
        test.go(page, "/app/reception/book")
        capture(page, "assisted-form")
        # C10.1 B (was: #booking-patient as a <select>). C03-F17 replaced it with a server search of ACTIVE patients:
        # search by the e-mail (unique per patient), require exactly one result, choose it and check the identity shown.
        # Not the fiscal code: the demo generator writes lowercase hex into normalized_fiscal_code while the server
        # search upper-cases the needle, so a generated patient is never found by it (finding DATA-C101-01, demo seed).
        patient = data(test.get(page, "/patients/" + cfg["linked_patient"]))
        search = page.locator("#booking-patient")
        expect(search).to_have_attribute("type", "search")
        with page.expect_response(lambda r: "/api/v2/patients?" in r.url and r.request.method == "GET") as found:
            search.fill(patient["email"])
            search.press("Enter")
        listed = found.value.json()
        assert found.value.status == 200 and listed["total"] == 1, listed.get("total")
        assert [row["public_id"] for row in listed["items"]] == [cfg["linked_patient"]]
        options = page.get_by_role("list", name="1 paziente trovato").get_by_role("button")
        expect(options).to_have_count(1)
        options.first.click()
        chosen = page.locator(".reception-booking-selected-patient")
        expect(chosen).to_contain_text(f"{patient['first_name']} {patient['last_name']}")
        expect(chosen).to_contain_text("Selezionato")
        for prefix, value in (("service", cfg["service"]), ("location", cfg["site"]), ("practitioner", cfg["doctor"])):
            page.locator(f"#booking-{prefix}").select_option(value)
        if change_only:
            page.locator("#booking-date").fill(cfg["available"])
            button(page, "Cerca disponibilità").click()
            expect(page.locator(".reception-availability-card")).to_be_visible()
            capture(page, "assisted-date-picker-before-change")
            button(page, "Altre date").click()
            # C11 D-FIG-09 (owner design): «Altre date» opens the month calendar in step 3, focus on a day of the grid
            expect(page.locator(".reception-availability-card")).to_be_visible()
            expect(page.get_by_role("dialog")).to_be_visible()
            expect(page.locator("#booking-other-date-dialog .date-picker__day:focus")).to_have_count(1, timeout=3000)
            assert page.locator("#booking-other-date-dialog .date-picker__day:focus").evaluate("""input => {
              const r = input.getBoundingClientRect();
              return input.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
            }"""), "Date input obscured by the sticky header"
            capture(page, "assisted-date-picker-focused")
            return
        page.locator("#booking-date").fill(cfg["empty"])
        with page.expect_response(lambda r: "/api/v2/availability/first?" in r.url) as first:
            button(page, "Cerca disponibilità").click()
        available = first.value.json()["data"]
        assert available
        expect(page.locator(".reception-availability-card")).to_be_visible()
        capture(page, "assisted-slots")
        button(page, "Altre date").click()
        # C11 D-FIG-09: the other day is chosen in the calendar of step 3 and its slots are searched without going back
        expect(page.get_by_role("dialog")).to_be_visible()
        day = page.locator('#booking-other-date-dialog .date-picker__day[data-date="%s"]' % cfg["available"])
        for _ in range(7):
            if day.count():
                break
            page.get_by_role("button", name="Mese successivo").click()
        with page.expect_response(lambda r: "/api/v2/availability?" in r.url and f"date_from={cfg['available']}" in r.url):
            day.click()
        expect(page.get_by_role("dialog")).to_be_hidden()
        expect(page.locator(".reception-availability-card")).to_be_visible()
        page.locator(".reception-slot-select").first.click()
        button(page, "Continua").click()
        capture(page, "assisted-review")
        with page.expect_response(lambda r: r.url.endswith("/api/v2/appointments") and r.request.method == "POST") as sent:
            button(page, "Conferma prenotazione").click()
        # C10.1 B: the command carries the patient chosen above (and only that one).
        assert sent.value.request.post_data_json["patient_public_id"] == cfg["linked_patient"]
        booked = data(sent.value, 201)
        assert booked["patient_public_id"] == cfg["linked_patient"]
        page.get_by_role("link", name="Apri appuntamento").click()
        expect(page).to_have_url(test.origin + "/app/reception/appointments/" + booked["public_id"])
        row = data(test.get(page, "/appointments/" + booked["public_id"]))
        assert row["status"] == "BOOKED" and row["practitioner_public_id"] == cfg["doctor"]
        for actor in ("OTHER_PATIENT", "SITE_B_RECEPTION"):
            assert test.get(test.open(actor), "/appointments/" + booked["public_id"]).status == 404
        button(page, "Sposta appuntamento").click()
        later = (date.fromisoformat(cfg["available"]) + timedelta(days=7)).isoformat()
        page.locator("#reschedule-date").fill(later)
        button(page, "Cerca nuovi orari").click()
        page.locator(".slot-button").first.click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Motivo").fill("QA_SPOSTAMENTO")
        test.action(page, "/reschedule", lambda: button(dialog, "Sposta appuntamento").click(), 200)
        assert data(test.get(page, "/appointments/" + booked["public_id"]))["starts_at"][:10] == later
        button(page, "Annulla appuntamento").click()
        dialog.get_by_label("Motivo").fill("QA_ANNULLAMENTO")
        test.action(page, "/cancel", lambda: button(dialog, "Annulla appuntamento").click(), 200)
        assert data(test.get(page, "/appointments/" + booked["public_id"]))["status"] == "CANCELLED"
        print("MS2_BOOKED", booked["public_id"])


def reception_no_show(test):
    identifier = test.config["booked"]
    page, fresh = test.open("RECEPTION", 390), test.open("RECEPTION")
    path = "/app/reception/appointments/" + identifier
    with trace(page, "reception-no-show"):
        test.go(page, path)
        button(page, "Segna assente").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Motivo").fill("QA_ASSENTE")
        test.go(fresh, path)
        button(fresh, "Segna assente").click()
        current = fresh.get_by_role("dialog")
        current.get_by_label("Motivo").fill("QA_ASSENTE")
        test.action(fresh, "/no-show", lambda: button(current, "Segna assente").click(), 200)
        test.action(page, "/no-show", lambda: button(dialog, "Segna assente").click(), 412)
        # C10.1 B (was: contains "I dati sono cambiati"). C03 reception-logic.mjs:176 wording for a 412: conflict,
        # warning and next action in one message; the stale command changed nothing (state and history checked below
        # and in the pytest wrapper).
        expect(dialog.get_by_role("alert")).to_have_text(
            "I dati della visita sono cambiati nel frattempo. Chiudi e ricarica il dettaglio.")
        dialog.get_by_role("button", name="Indietro").click()
        page.reload()
        expect(button(page, "Segna assente")).to_have_count(0)
        assert data(test.get(page, "/appointments/" + identifier))["status"] == "NO_SHOW"
        capture(page, "no-show-after-refresh")


def patient_service(test):
    cfg = test.config
    now = datetime.fromisoformat(cfg["now"])
    page = test.open("PATIENT", 390)
    path = "/app/patient/appointments/" + cfg["booked"]
    label = ("inside" if cfg["inside"] else "boundary") + ("-" + cfg["case"] if cfg.get("case") else "")  # C10.1: one trace per case
    with trace(page, "patient-" + label):
        # Deliberately place the browser clock on the opposite side of the cutoff (original cases); the C10.1 aligned
        # cases pass browser_skew_minutes=0, i.e. the browser clock equals the server FrozenClock instant.
        skew = cfg.get("browser_skew_minutes", -2 if cfg["inside"] else 2)
        page.clock.set_fixed_time(now + timedelta(minutes=skew))
        test.go(page, path)
        if cfg["inside"]:
            # C10.2 (D-C101-01 B, owner decision): the server clock alone decides the window, so inside the window the
            # initial UI shows the reason and no command whatever the browser clock (was, with the browser 2 min behind:
            # both commands offered, then 409). The UI 409 checks (alert, focus, no second request, persisted outcome)
            # moved to tests_v2/browser_c102_patient_window.py open_page_409, where the page or dialog is already open
            # and the server time passes the threshold before the write. The server still refuses (API check, not UI).
            expect(page.get_by_role("note")).to_contain_text("Mancano meno di 24 ore alla visita")
            expect(button(page, "Sposta appuntamento")).to_have_count(0)
            expect(button(page, "Annulla appuntamento")).to_have_count(0)
            capture(page, "patient-" + label)
            current = test.get(page, "/appointments/" + cfg["booked"])
            refused = test.post(page, f"/appointments/{cfg['booked']}/cancel", {"reason_code": "PATIENT_REQUEST"},
                                etag=current.headers.get("etag"))
            assert refused.status == 409 and refused.json()["code"] == "BOOKING_WINDOW_CLOSED", refused.status
            assert test.get(test.open("OTHER_PATIENT"), "/appointments/" + cfg["booked"]).status == 404
            return
        expect(button(page, "Sposta appuntamento")).to_be_visible()
        capture(page, "patient-" + label)
        if not cfg["inside"]:
            # C10.1 B: the second tab uses the same browser clock as the first one (was: real clock, which in the
            # aligned cases is later than the server FrozenClock instant and hides the commands as in the skew case).
            # C11: deterministic old reading. At exactly 24 h the detail schedules a background re-read 1 s after its load
            # (patientChangeWindow: closes_at - evaluated_at + afterThresholdMs); a re-read after the move would hold the
            # command in this tab (superseded reading), so the outcome used to depend on how fast the move was. This tab's
            # timers are fake and paused: they run only when the test advances them, always by less than that 1 s, so the
            # re-read cannot happen and the command reaches the server with the old version (412). No real-time waiting.
            browser_now = now + timedelta(minutes=skew)
            stale = test.open("PATIENT", clock_install=browser_now - timedelta(minutes=1))
            stale.clock.pause_at(browser_now)                  # the same browser clock as the first tab, now frozen
            background = []
            stale.on("request", lambda r: background.append(r.url) if r.headers.get("x-salus-background") == "1" else None)
            test.go(stale, path)
            stale.clock.run_for(300)                           # short UI timers only (focus, indicators); 300 ms < 1 s
            button(stale, "Annulla appuntamento").click()
            stale.clock.run_for(300)                           # 600 ms in all since the load: the re-read timer has not fired
            expect(button(sheet(stale), "Sì, annulla la visita")).to_be_enabled()
            button(page, "Sposta appuntamento").click(timeout=3000)
            later = (date.fromisoformat(cfg["available"]) + timedelta(days=7)).isoformat()
            # C11: the «Sposta» sheet - the day in the calendar (month navigation if needed), the first time, the confirmation
            choose_day(page, later)
            first_time(page)
            dialog = sheet(page)
            test.action(page, "/reschedule", lambda: button(dialog, "Conferma spostamento").click(), 200)
            page.reload()
            expect(button(page, "Annulla appuntamento")).to_be_enabled()
            assert data(test.get(page, "/appointments/" + cfg["booked"]))["starts_at"][:10] == later
            stale_dialog = sheet(stale)
            test.action(stale, "/cancel", lambda: button(stale_dialog, "Sì, annulla la visita").click(), 412)
            assert background == [], background                # the 412 comes from the old reading, not from a race
            expect(stale_dialog.get_by_role("alert")).to_contain_text("I dati sono cambiati")
        button(page, "Annulla appuntamento").click()
        dialog = sheet(page)
        # C10.2: only the outside-window cases reach this point (the inside ones return above), so the cancel succeeds.
        test.action(page, "/cancel", lambda: button(dialog, "Sì, annulla la visita").click(), 200)
        page.reload()
        # C10.1 B (was: to_be_disabled). For a cancelled visit the detail offers no command at all (appointmentActions,
        # C04 D5); the state itself is checked through the API here and in the database by the pytest wrapper.
        expect(button(page, "Annulla appuntamento")).to_have_count(0)
        expect(button(page, "Sposta appuntamento")).to_have_count(0)
        assert data(test.get(page, "/appointments/" + cfg["booked"]))["status"] == "CANCELLED"
        capture(page, "patient-cancelled")
        assert test.get(test.open("OTHER_PATIENT"), "/appointments/" + cfg["booked"]).status == 404


def clinical_scope(test):
    reception, doctor, nurse = (test.open(role) for role in ("RECEPTION", "DOCTOR", "NURSE"))
    with trace(doctor, "clinical-scope"):
        eid, participant, etag = prepare_encounter(test, reception, doctor)
        test.go(nurse, "/app/nurse/encounters/" + eid)
        expect(nurse.get_by_text("Indicazioni per l’attività")).to_be_visible()
        assert test.get(doctor, "/staff").status == 403
        assert "participants" not in data(test.get(doctor, "/encounters/" + eid))
        end = f"/encounter-participants/{participant}/end"
        assert test.post(nurse, end, etag=etag).status == 403
        assert test.post(doctor, end, etag=etag.replace(":1", ":2")).status == 412
        assert data(test.post(doctor, end, etag=etag))["status"] == "ENDED"
        assert test.get(nurse, "/encounters/" + eid).status == 404
        audit = test.get(test.open("AUDITOR"), "/audit-events", params={"target_public_id": eid})
        assert {"ENCOUNTER_PARTICIPANT_ASSIGNED", "ENCOUNTER_PARTICIPANT_ENDED"} <= {
            item["event_code"] for item in audit.json()["items"]
        }


def edge_audit(playwright, config):
    with TemporaryDirectory(prefix="salus-edge-") as temporary:
        root = Path(temporary)
        extension = root / "zoom"
        extension.mkdir()
        (extension / "manifest.json").write_text(json.dumps({
            "manifest_version": 3, "name": "Salus isolated QA zoom", "version": "1.0",
            "host_permissions": ["http://127.0.0.1/*"], "background": {"service_worker": "worker.js"},
        }), encoding="utf-8")
        (extension / "worker.js").write_text("chrome.runtime.onInstalled.addListener(()=>{});", encoding="utf-8")
        results = []
        with playwright.chromium.launch() as chromium:
            test = Rehearsal(chromium, config)
            for role, paths in (("RECEPTION", ["/app/reception/book", "/app/reception/patients", "/app/reception/agenda"]),
                                ("PATIENT", ["/app/patient/book", "/app/patient/appointments/" + config["booked"]])):
                reference = test.open(role)
                context = playwright.chromium.launch_persistent_context(
                    root / role, channel="msedge", headless=False, no_viewport=True,
                    args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}", "--window-size=1440,900"],
                )
                try:
                    context.add_cookies(reference.context.cookies())
                    worker = context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker", timeout=12000)
                    page = context.pages[0]
                    with trace(page, "edge-" + role.lower()):
                        for index, path in enumerate(paths):
                            page.goto(test.origin + path, wait_until="networkidle")
                            expect(page.locator("main")).to_be_visible()
                            for factor in (1, 1.25, 1.5, 2):
                                actual = worker.evaluate("""async ([url, factor]) => {
                                  const pages = await chrome.tabs.query({url: url + '/*'});
                                  if (pages.length !== 1) throw Error('Expected one synthetic QA tab');
                                  await chrome.tabs.setZoom(pages[0].id, factor);
                                  return chrome.tabs.getZoom(pages[0].id);
                                }""", [test.origin, factor])
                                assert abs(factor - actual) < 0.001
                                if factor == 1:
                                    baseline = page.evaluate("devicePixelRatio")
                                    continue
                                page.wait_for_function("([factor,base]) => Math.abs(devicePixelRatio/base-factor)<0.02",
                                                       arg=[factor, baseline])
                                metrics = page.evaluate(MEASURE)
                                results.append({"role": role, "surface": index, "zoom": actual,
                                                "dpr": page.evaluate("devicePixelRatio"), **metrics})
                                capture(page, f"edge-{role.lower()}-{index}-{int(factor*100)}")
                finally:
                    context.close()
        (EVIDENCE / f"{PHASE}-geometry.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"EDGE_NATIVE measurements={len(results)}")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        config = json.load(sys.stdin)
        if sys.argv[1] == "edge":
            edge_audit(playwright, config)
        else:
            with playwright.chromium.launch() as browser:
                mode = sys.argv[1]
                if mode == "audit":
                    audit(Rehearsal(browser, config))
                else:
                    test = WorkflowRehearsal(browser, config)
                    try:
                        {"reception": reception_booking, "no-show": reception_no_show,
                         "patient": patient_service, "clinical": clinical_scope}[mode](test)
                        assert not test.page_errors, test.page_errors
                    finally:
                        test.save(mode)
