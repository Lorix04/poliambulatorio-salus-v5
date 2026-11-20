"""Browser evidence for the mobile Salus workflows with real API responses."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data, prepare_encounter
from browser_patient_booking_search import apply_zoom, zoom_context


WIDTHS = ((320, 720), (360, 800), (390, 844), (430, 932), (768, 1024), (1440, 900))
FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "v2"
MOBILE_ASSETS = ("js/patient-pages.mjs", "js/clinical-pages.mjs", "js/doctor-pages.mjs",
                 "js/workflow-pages.mjs", "js/nurse-pages.mjs", "identity.css", "styles/mobile-workflows.css")
MEASURE = """(el) => {
  const r = el.getBoundingClientRect(), s = getComputedStyle(el), v = visualViewport;
  const y = Math.max(0, r.top) + Math.min(Math.max(0, Math.min(v.height, r.bottom) - Math.max(0, r.top)) / 2, r.height / 2);
  const hit = y < v.height && r.top < v.height && r.bottom > 0 ? document.elementFromPoint(r.x + r.width / 2,y) : null;
  const main = document.querySelector('main');
  const bars = [...document.querySelectorAll('.app-header,.patient-nav,[data-mobile-actions]')]
    .map(node => {const b=node.getBoundingClientRect();return [node.className, Math.round(b.top), Math.round(b.bottom)]})
    .filter(row => row[1] !== row[2]);
  const targets = [...main.querySelectorAll('a[href],button,input:not([type=hidden]),select,summary,textarea')]
    .filter(item => item.getClientRects().length && getComputedStyle(item).visibility !== 'hidden')
    .map(item => item.getBoundingClientRect()).filter(box => box.height > 2 && box.width > 2);
  return {viewport:[innerWidth,innerHeight], document:document.documentElement.scrollWidth, visualHeight:v.height,
    startY: Math.round(scrollY), top: Math.round(r.top), bottom: Math.round(r.bottom),
    untilVisible: Math.max(0,Math.ceil(r.bottom-v.height)), width:Math.round(r.width), height:Math.round(r.height),
    font:s.fontSize, hit:!!hit&&(el.contains(hit)||el===hit), covering:hit&&!el.contains(hit)?hit.className:null,
    controls:targets.length, small:targets.filter(box=>box.width<44||box.height<44).length, bars};
}"""


class MobileRehearsal(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.scratch = TemporaryDirectory(prefix="salus-mobile-evidence-") if not os.environ.get("SALUS_MACRO1_EVIDENCE") else None
        self.evidence = Path(self.scratch.name if self.scratch else os.environ["SALUS_MACRO1_EVIDENCE"])
        self.folder = self.evidence / "mobile"
        self.folder.mkdir(exist_ok=True)
        self.measurements = []
        self.page_errors = []
        self.ax_checks = []
        self.variant_checks = []
        self.http_events = []
        self.contrast = []

    def open(self, actor, width=1440, **kwargs):
        page = super().open(actor, width, **kwargs)
        page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        return page

    def touch(self, actor, width=390, height=844):
        signed_in = self.open(actor)
        context = self.browser.new_context(
            viewport={"width": width, "height": height}, timezone_id="Europe/Rome", has_touch=True,
            storage_state=signed_in.context.storage_state(),
        )
        self.open_contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(5500)
        page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        page.on("response", self.record_response)
        signed_in.context.close()
        assert page.evaluate("navigator.maxTouchPoints") >= 1
        return page

    def save(self, page, name):
        page.screenshot(path=self.folder / f"{name}.png", animations="disabled")

    def record_response(self, response):
        path = urlsplit(response.url).path
        if path.startswith("/api/v2/") and not path.startswith("/api/v2/auth/"):
            self.http_events.append([response.request.method, path, response.status])

    def check_axe(self, page, name, selector):
        axe = os.environ.get("SALUS_MOBILE_AXE")
        if not axe:
            return
        if not page.evaluate("Boolean(window.axe)"):
            page.add_script_tag(path=axe)
        result = page.evaluate("""async selector => {
          const {testEngine, violations, incomplete} = await axe.run(selector, {
            runOnly: {type:"tag", values:["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]}
          });
          const details = rules => rules.map(rule => ({
            id:rule.id, impact:rule.impact, targets:rule.nodes.map(node => node.target)
          }));
          return {version:testEngine.version, violations:details(violations), incomplete:details(incomplete)};
        }""", selector)
        self.ax_checks.append({"state": name, **result})
        (self.folder / f"tree-{name}.txt").write_text(page.locator(selector).aria_snapshot(), encoding="utf-8")

    def check_contrast(self, page, name):
        selectors = {
            "doctor-encounter": ".doctor-safety strong, .doctor-safety__visit span, .doctor-safety__patient div span, .doctor-assignment-jump span",
            "nurse-vitals": ".nurse-patient-banner strong, .nurse-patient-banner__visit span, .nurse-person div span, .nurse-more-vitals summary, .nurse-vitals button[type=submit]",
            "reception-agenda": ".reception-mobile-filter-toggle, .reception-agenda-page .page-header a",
            "patient-book-search": ".patient-service-label, .patient-service-choice strong, .patient-booking-form button[type=submit]",
        }.get(name)
        if not selectors:
            return
        rows = page.locator(selectors).evaluate_all(r"""nodes => {
          const rgb = color => color.match(/[\d.]+/g).map(Number);
          const light = components => components.slice(0,3).map(value => value/255)
            .map(c => c <= 0.04045 ? c/12.92 : ((c+0.055)/1.055)**2.4)
            .reduce((sum,c,i) => sum + c*[0.2126,0.7152,0.0722][i], 0);
          return nodes.filter(el => el.getClientRects().length).map(el => {
            const fg = rgb(getComputedStyle(el).color);
            let bg = [255,255,255], plain = true;
            for (let node=el; node; node=node.parentElement) {
              const s = getComputedStyle(node), color = rgb(s.backgroundColor);
              if (s.backgroundImage !== "none") plain = false;
              if (color.length===3 || color[3]===1) { bg=color; break; }
              if (color[3]!==0) plain=false;
            }
            const tones=[light(fg),light(bg)];
            return {text:el.textContent.trim(), color:fg, background:bg,
              ratio:plain && fg.length===3 ? +((Math.max(...tones)+.05)/(Math.min(...tones)+.05)).toFixed(2) : null};
          });
        }""")
        self.contrast.append({"state": name, "samples": rows})

    def surface(self, page, name, path, selector, target=None, anchor=None):
        if path:
            self.go(page, path)
        node = page.locator(selector).filter(visible=True).first
        expect(node).to_be_visible()
        widths = WIDTHS if name in CORE_VISUALS else WIDTHS[:-1]
        for width, height in widths:
            page.set_viewport_size({"width": width, "height": height})
            page.evaluate("document.fonts.ready")
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
            if anchor:
                page.locator(anchor).evaluate("el => el.scrollIntoView({block:'start', behavior:'instant'})")
            page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            action = page.locator(target).filter(visible=True).first if target else node
            row = action.evaluate(MEASURE) if action.count() else node.evaluate(MEASURE)
            self.measurements.append({"surface": name, "path": urlsplit(page.url).path, **row})
            self.save(page, f"{name}-{width}")
            if width == 390 and name in CORE_VISUALS:
                self.check_axe(page, name, "main")
                self.check_contrast(page, name)

    def report_inventory(self):
        summary = {"browser": self.browser.version, "pages": self.measurements, "page_errors": self.page_errors,
                   "axe": self.ax_checks, "variants": self.variant_checks, "contrast": self.contrast}
        (self.folder / "inventory.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"MOBILE_INVENTORY surfaces={len({r['surface'] for r in self.measurements})} measurements={len(self.measurements)}")


CORE_VISUALS = {
    "patient-book-search", "patient-book-slots", "patient-book-review", "doctor-encounter",
    "doctor-observations", "doctor-conditions", "doctor-assignments", "doctor-report",
    "reception-agenda", "nurse-vitals",
}


def select_booking(test, page, *, day=None):
    cfg = test.config
    if not page.url.endswith("/app/patient/book"):
        test.go(page, "/app/patient/book")
    search = page.get_by_role("searchbox", name="Cerca una prestazione")
    search.fill("Visita dimostrativa")
    page.locator(".patient-service-choice").first.click()
    page.locator("#booking-location").select_option(cfg["site"])
    page.locator("#booking-date").fill(day or cfg["available"])


def inventory(test, chromium):
    cfg = test.config
    patient, reception, doctor, nurse, manager, auditor, admin = [
        test.open(role) for role in ("PATIENT", "RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN")
    ]
    test.surface(patient, "patient-home", "/app/patient/home", ".patient-home-content .page-header, .patient-home-content h1",
                 'main a[href="/app/patient/book"]')
    test.surface(patient, "patient-book-search", "/app/patient/book", "#booking-service-search", ".patient-booking-form button[type=submit]")
    select_booking(test, patient)
    button(patient, "Mostra disponibilità").click()
    test.surface(patient, "patient-book-slots", None, ".patient-slot-row")
    patient.locator(".patient-slot-row").first.click()
    test.surface(patient, "patient-book-review", None, "#confirm-patient-booking")
    test.surface(patient, "patient-appointments", "/app/patient/appointments", "main h1", 'main a[href^="/app/patient/appointments/"]')
    test.surface(patient, "patient-appointment", "/app/patient/appointments/" + cfg["booked"], ".patient-appointment-page h1",
                 "main button")
    test.surface(patient, "patient-reports", "/app/patient/reports", "main h1", 'main a[href^="/app/patient/reports/"]')

    test.go(reception, "/app/reception/agenda")
    page_date = reception.locator("#agenda-date")
    booked = data(test.get(reception, "/appointments/" + cfg["booked"]))
    local_day = reception.evaluate("(at) => new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome',dateStyle:'short'}).format(new Date(at))", booked["starts_at"])
    page_date.fill(local_day)
    agenda_row = f'main a[href="/app/reception/appointments/{cfg["booked"]}"]'
    test.surface(reception, "reception-agenda", None, agenda_row, 'main a[href="/app/reception/book"]')
    test.surface(reception, "reception-patients", "/app/reception/patients", "#patient-query")
    test.surface(reception, "reception-book", "/app/reception/book", "#booking-date", "main button[type=submit]")
    test.surface(reception, "reception-appointment", "/app/reception/appointments/" + cfg["booked"], ".reception-appointment-actions",
                 ".reception-appointment-actions button")
    eid, _, _ = prepare_encounter(test, reception, doctor)
    base = f"/app/doctor/encounters/{eid}"
    test.surface(doctor, "doctor-accesses", "/app/doctor/accesses", "main h1", 'main a[href^="/app/doctor/encounters/"]')
    test.surface(doctor, "doctor-encounter", base, ".doctor-tabs", ".doctor-tabs a:last-child")
    test.surface(doctor, "doctor-assignments", None, "#nurse-assignments-title", 'section[aria-labelledby="nurse-assignments-title"] button',
                 "#nurse-assignments-title")
    test.surface(doctor, "doctor-observations", base + "/observations", ".doctor-tabs", "main button")
    test.surface(doctor, "doctor-conditions", base + "/conditions", ".doctor-tabs", "main button")
    test.surface(doctor, "doctor-report", base + "/report", ".doctor-tabs", "main textarea, main button")
    test.surface(nurse, "nurse-today", "/app/nurse/today", "main h1", "main button")
    test.surface(nurse, "nurse-detail", f"/app/nurse/encounters/{eid}", ".nurse-detail", "main button[type=submit]")
    test.surface(nurse, "nurse-vitals", f"/app/nurse/encounters/{eid}/observations", ".nurse-vitals-form", "main button[type=submit]",
                 ".nurse-vitals")

    test.surface(manager, "manager-practitioners", "/app/manager/practitioners", ".gov-practitioners input", ".gov-practitioners tbody button")
    test.surface(manager, "manager-availability", "/app/manager/availability", ".gov-availability select", ".gov-availability button[type=submit]")
    test.surface(auditor, "auditor-register", "/app/auditor/audit", ".gov-audit form", ".gov-audit button[type=submit]")
    test.surface(admin, "admin-users", "/administration/users", "main h1", 'main a[href^="/administration/users/"]')
    user = test.get(admin, "/admin/users", params={"q": cfg["accounts"]["MANAGED"]}).json()["items"][0]
    test.surface(admin, "admin-account", "/administration/users/" + user["public_id"], "main h1", "main button")
    if not os.environ.get("SALUS_MOBILE_BASELINE"):
        variants(test, chromium, eid, patient, doctor, reception, nurse)
    test.report_inventory()
    assert not test.page_errors, test.page_errors


def variants(test, chromium, eid, patient, doctor, reception, nurse):
    surfaces = (
        ("patient", patient, "/app/patient/book", "#booking-service-search"),
        ("doctor", doctor, f"/app/doctor/encounters/{eid}", ".doctor-tabs a:last-child"),
        ("reception", reception, "/app/reception/agenda", "#agenda-date"),
        ("nurse", nurse, f"/app/nurse/encounters/{eid}/observations", ".nurse-more-vitals summary"),
    )

    def measure(page, name, selector, variant):
        target = page.locator(selector)
        expect(target).to_be_visible()
        target.focus()
        target.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        expect(target).to_be_focused()
        row = target.evaluate(MEASURE)
        assert row["document"] <= row["viewport"][0] + 1 and row["hit"], (name, variant, row)
        test.variant_checks.append({"state": name, "variant": variant, **row})
        test.save(page, f"{name}-{variant}")

    responses = {}

    def record_response(response):
        if response.status == 200:
            responses[urlsplit(response.url).path] = response

    for name, page, path, selector in surfaces:
        page.route("**/*", lambda route: route.continue_())
        page.on("response", record_response)
        page.set_viewport_size({"width": 700, "height": 360})
        test.go(page, path)
        measure(page, name, selector, "landscape")
        page.set_viewport_size({"width": 390, "height": 410})
        measure(page, name, selector, "low-height")
    assets = {}
    for file in MOBILE_ASSETS:
        (response,) = [response for path, response in responses.items() if path in (f"/{file}", f"/v2/{file}")]
        loaded = sha256(response.body()).hexdigest()
        assert loaded == sha256((FRONTEND / file).read_bytes()).hexdigest(), file
        assets[file] = loaded
    (test.folder / "loaded-assets.json").write_text(json.dumps(assets, indent=2), encoding="utf-8")

    with zoom_context(chromium, width=780, height=980) as (context, worker):
        page = context.pages[0]
        for name, session, path, selector in surfaces:
            context.clear_cookies()
            context.add_cookies(session.context.cookies())
            test.go(page, path)
            apply_zoom(worker, page, 2)
            assert abs(page.evaluate("innerWidth") - 390) <= 1
            measure(page, name, selector, "native-200")


def first_viewport(target, label):
    expect(target).to_be_visible()
    seen = target.evaluate(MEASURE)
    assert seen["height"] >= 44 and seen["width"] >= 44 and seen["top"] >= 0 and seen["bottom"] <= seen["visualHeight"] and seen["hit"], (
        label, seen
    )


def patient_task(test):
    cfg = test.config
    page = test.touch("PATIENT", 320, 720)
    test.go(page, "/app/patient/home")
    page.locator('main a[href="/app/patient/book"]:visible').first.tap()
    search = page.get_by_role("searchbox", name="Cerca una prestazione")
    expect(search).to_be_visible()
    primary = button(page, "Mostra disponibilità")
    first_viewport(primary, "Patient can see and activate availability immediately")
    choices = page.get_by_role("group", name="Prestazioni disponibili")
    expect(choices.get_by_role("button")).to_have_count(2)
    toggle = button(page, "Mostra tutte le prestazioni")
    toggle.tap()
    expect(choices.get_by_role("button")).to_have_count(9)
    button(page, "Mostra meno prestazioni").tap()
    expect(choices.get_by_role("button")).to_have_count(2)
    primary.tap()
    expect(search).to_have_attribute("aria-invalid", "true")
    search.fill("Visita dimostrativa")
    choice = choices.get_by_role("button", name="Visita dimostrativa", exact=False)
    choice.tap()
    expect(search).to_be_hidden()
    expect(page.locator(".patient-service-selection")).to_contain_text("Visita dimostrativa")
    button(page, "Cambia prestazione").tap()
    expect(search).to_be_focused()
    expect(choice).to_have_attribute("aria-pressed", "true")
    expect(search).not_to_have_attribute("aria-invalid", "true")
    choice.tap()
    page.locator("#booking-location").select_option(cfg["site"])
    page.locator("#booking-date").fill(cfg["empty"])
    primary.tap()
    expect(page.get_by_role("heading", name="Nessuna disponibilità")).to_be_visible()
    page.locator("#booking-date").fill(cfg["available"])
    primary.tap()
    results = page.get_by_role("heading", name="Prime disponibilità")
    expect(results).to_be_focused()
    expect(search).to_be_hidden()
    expect(page.locator('.patient-booking-steps [aria-current="step"]')).to_contain_text("Disponibilità")
    first_slot = page.locator(".patient-slot-row").first
    first_viewport(first_slot, "First available appointment is visible on step two")
    test.save(page, "task-patient-slots")
    button(page, "Modifica ricerca").tap()
    expect(page.locator("#booking-date")).to_be_focused()
    expect(page.locator("#booking-date")).to_have_value(cfg["available"])
    expect(page.locator(".patient-service-selection")).to_contain_text("Visita dimostrativa")
    button(page, "Cambia prestazione").tap()
    expect(search).to_have_value("Visita dimostrativa")
    choice.tap()
    primary.tap()
    first_slot.tap()
    expect(page.get_by_role("heading", name="Conferma la prenotazione")).to_be_focused()
    confirm = button(page, "Conferma prenotazione")
    first_viewport(confirm, "Confirmation remains above bottom navigation")
    test.save(page, "task-patient-review")
    button(page, "Indietro").tap()
    expect(results).to_be_focused()
    first_slot.tap()
    booked = test.action(page, "/api/v2/appointments", confirm.tap, 201)
    expect(page.get_by_role("heading", name="Prenotazione confermata")).to_be_focused()
    page.get_by_role("link", name="Vedi appuntamento", exact=True).tap()
    expect(page).to_have_url(test.origin + "/app/patient/appointments/" + booked["public_id"])
    page.reload()
    expect(page.locator(".patient-appointment-page h1")).to_be_visible()
    assert data(test.get(page, "/appointments/" + booked["public_id"]))["status"] == "BOOKED"
    print("MOBILE_PATIENT landing, catalogue, validation, empty, date, slot, edit, review, 201, refresh", flush=True)


def doctor_task(test):
    cfg = test.config
    reception, doctor = test.open("RECEPTION"), test.open("DOCTOR")
    eid, participant, _ = prepare_encounter(test, reception, doctor)
    saved = test.post(doctor, f"/encounters/{eid}/allergies", {
        "clinical_code_public_id": cfg["allergy"], "assertion": "PRESENT", "clinical_status": "ACTIVE",
    })
    assert saved.status == 201, saved.status
    page = test.touch("DOCTOR", 320, 720)
    base = f"/app/doctor/encounters/{eid}"
    test.go(page, base)
    nav = page.get_by_role("navigation", name="Sezioni accesso")
    expect(nav).to_be_visible()
    assert nav.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), "Doctor sections require horizontal discovery"
    for label in ("Riepilogo", "Parametri", "Problemi e allergie", "Referto"):
        first_viewport(nav.get_by_role("link", name=label, exact=True), label)
    expect(page.get_by_role("region", name="Contesto clinico del paziente")).to_contain_text("ALBA ESEMPIO")
    expect(page.locator(".doctor-mobile-allergy")).to_contain_text("Allergene sintetico QA")
    test.save(page, "task-doctor-alert")
    nav.get_by_role("link", name="Riepilogo", exact=True).focus()
    page.keyboard.press("ArrowDown")
    expect(nav.get_by_role("link", name="Problemi e allergie", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(nav.get_by_role("link", name="Problemi e allergie", exact=True)).to_have_attribute("aria-current", "page")
    expect(page.locator(".doctor-mobile-allergy")).to_be_visible()
    nav.get_by_role("link", name="Parametri", exact=True).tap()
    expect(page).to_have_url(test.origin + base + "/observations")
    nav.get_by_role("link", name="Referto", exact=True).tap()
    expect(page).to_have_url(test.origin + base + "/report")
    expect(page.locator(".doctor-safety__patient strong")).to_have_text("ALBA ESEMPIO")
    nav.get_by_role("link", name="Riepilogo", exact=True).tap()
    jump = page.get_by_role("link", name="Attività infermieristiche", exact=True)
    first_viewport(jump, "Doctor can find the Nurse assignment from the summary")
    jump.tap()
    panel = page.get_by_role("region", name="Attività infermieristiche")
    title = panel.get_by_role("heading")
    expect(title).to_be_focused()
    test.save(page, "task-doctor-assignment")
    button(panel, "Termina attività").tap()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(button(panel, "Termina attività")).to_be_focused()
    button(panel, "Termina attività").press("Enter")
    endpoint = f"/api/v2/encounter-participants/{participant}/end"
    with page.expect_response(lambda response: urlsplit(response.url).path == endpoint) as ended:
        button(dialog, "Termina attività").tap()
    assert ended.value.status == 200 and ended.value.request.headers.get("if-match")
    expect(title).to_be_focused()
    page.reload()
    expect(panel).to_contain_text("Nessuna attività infermieristica attiva.")
    print("MOBILE_DOCTOR identity, allergy, all sections, keyboard, Nurse jump, Escape, If-Match, revoke, refresh", flush=True)


def reception_task(test):
    cfg = test.config
    page = test.touch("RECEPTION", 320, 720)
    test.go(page, "/app/reception/today")
    button(page, "Apri navigazione").tap()
    page.locator('#staff-navigation a[href="/app/reception/agenda"]').tap()
    booking = page.get_by_role("link", name="Nuova prenotazione", exact=True).filter(visible=True)
    first_viewport(booking, "Reception booking must be visible above the agenda")
    picker = page.get_by_role("textbox", name="Seleziona la data dell’agenda")
    first_viewport(picker, "Native date picker has a full hit target")
    booked = data(test.get(page, "/appointments/" + cfg["booked"]))
    day = page.evaluate("(at) => new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome',dateStyle:'short'}).format(new Date(at))", booked["starts_at"])
    picker.fill(day)
    appointment = page.locator(f'main a[href="/app/reception/appointments/{cfg["booked"]}"]')
    first_viewport(appointment, "First appointment and action are visible without scrolling")
    test.save(page, "task-reception-populated")
    filters = button(page, "Filtra appuntamenti")
    control_id = filters.get_attribute("aria-controls")
    expect(page.locator("#" + control_id)).to_have_count(1)
    expect(page.locator("#" + control_id)).to_be_hidden()
    filters.tap()
    dialog = page.get_by_role("dialog", name="Filtri agenda")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("combobox", name="Stato", exact=True)).to_be_visible()
    expect(dialog.locator("#" + control_id)).to_be_visible()
    test.check_axe(page, "reception-filters", ".reception-filter-sheet")
    page.keyboard.press("Escape")
    expect(filters).to_be_focused()
    expect(filters).to_have_attribute("aria-expanded", "false")
    filters.press("Enter")
    status = dialog.get_by_role("combobox", name="Stato", exact=True)
    status.select_option("CANCELLED")
    test.save(page, "task-reception-filters")
    button(dialog, "Mostra appuntamenti").tap()
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    expect(filters).to_have_attribute("aria-description", "1 filtro attivo")
    filters.tap()
    expect(status).to_have_value("CANCELLED")
    button(dialog, "Azzera filtri").tap()
    button(dialog, "Mostra appuntamenti").tap()
    expect(appointment).to_be_visible()
    button(page, "Giorno successivo").tap()
    expect(appointment).to_have_count(0)
    button(page, "Giorno precedente").tap()
    expect(picker).to_have_value(day)
    appointment.tap()
    expect(page.locator(".reception-appointment-actions")).to_be_visible()
    page.reload()
    expect(page.locator(".reception-appointment-actions")).to_be_visible()
    assert data(test.get(page, "/appointments/" + cfg["booked"]))["status"] == "BOOKED"
    page.go_back()
    booking.tap()
    expect(page.locator("#booking-patient")).to_be_visible()
    print("MOBILE_RECEPTION drawer, date, first entry, filters, empty, reset, detail, refresh, booking", flush=True)


def nurse_task(test):
    reception, doctor = test.open("RECEPTION"), test.open("DOCTOR")
    eid, _, _ = prepare_encounter(test, reception, doctor)
    page = test.touch("NURSE", 320, 720)
    test.go(page, "/app/nurse/accesses")
    activity = page.locator(".nurse-worklists").get_by_role("button", name="Apri attività")
    activity.tap()
    expect(page.locator(".nurse-patient-banner")).to_contain_text("Alba Esempio")
    # The same editor is also served from an address reachable after a refresh.
    path = f"/app/nurse/encounters/{eid}/observations"
    test.go(page, path)
    controls = page.locator(".nurse-more-vitals > summary")
    first_viewport(controls, "Nurse can reach additional available parameters without scrolling")
    status = page.locator(".nurse-field-note")
    expect(status).to_contain_text("Alcuni parametri non sono configurati")
    expect(page.locator('[name="systolic"]')).to_be_hidden()
    submit = button(page, "Salva rilevazioni")
    submit.tap()
    expect(page.locator(".nurse-message")).to_contain_text("Inserisci almeno un parametro")
    endpoint = f"/api/v2/encounters/{eid}/observations"
    writes = []
    page.on("request", lambda request: writes.append(request) if request.method == "POST" and urlsplit(request.url).path == endpoint else None)
    controls.tap()
    page.locator('[name="extra_code"]').select_option(index=1)
    field = page.locator('[name="extra_value"]')
    expect(field).to_have_attribute("inputmode", "decimal")
    field.fill("123")
    test.save(page, "task-nurse-fields")
    submit.tap()
    dialog = page.get_by_role("dialog", name="Controlla le rilevazioni")
    expect(dialog).to_contain_text("Alba Esempio")
    expect(dialog).to_contain_text("Parametro sintetico")
    expect(dialog).to_contain_text("123")
    test.check_axe(page, "nurse-review", ".nurse-review-dialog")
    cancel = button(dialog, "Torna ai campi")
    confirm = button(dialog, "Conferma registrazione")
    expect(cancel).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(confirm).to_be_focused()
    page.keyboard.press("Tab")
    expect(cancel).to_be_focused()
    test.save(page, "task-nurse-review")
    page.keyboard.press("Escape")
    expect(submit).to_be_focused()
    expect(field).to_have_value("123")
    assert not writes
    field.fill("124")
    submit.press("Enter")
    expect(dialog).to_contain_text("124")
    test.action(page, endpoint, confirm.tap, 201)
    expect(page.locator(".nurse-message")).to_contain_text("rilevazione salvata")
    expect(page.locator(".nurse-message")).to_be_focused()
    expect(field).to_have_value("")
    assert len(writes) == 1
    page.reload()
    expect(page.locator(".nurse-recent")).to_contain_text("124")
    expect(page.locator(".nurse-recent li").filter(has_text="124")).to_have_count(1)
    page.get_by_role("link", name="Torna a oggi").tap()
    expect(page.get_by_role("heading", name="Attività di oggi")).to_be_visible()
    print("MOBILE_NURSE worklist, patient, first field, validation, review, focus loop, escape, single 201, refresh, return", flush=True)


if __name__ == "__main__":
    name = sys.argv[1]
    with sync_playwright() as playwright, playwright.chromium.launch(channel=os.environ.get("SALUS_MOBILE_BROWSER")) as browser:
        test = MobileRehearsal(browser, json.load(sys.stdin))
        print(f"Mobile browser version {browser.version}", flush=True)
        if name == "inventory":
            inventory(test, playwright.chromium)
        else:
            {"patient": patient_task, "doctor": doctor_task, "reception": reception_task, "nurse": nurse_task}[name](test)
            proof = {"browser": browser.version, "http": test.http_events, "axe": test.ax_checks}
            (test.folder / f"task-{name}.json").write_text(json.dumps(proof, indent=2), encoding="utf-8")
        assert not test.page_errors, test.page_errors
