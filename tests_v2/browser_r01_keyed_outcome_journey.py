"""R01-BL-17 with the real router, the real FastAPI application and PostgreSQL. Answers are held at the network boundary AFTER
the server has answered; the Doctor then opens the access of another patient through the production router (a[data-route],
which aborts the requests of the page it leaves). Prints how many rows the database must contain."""
import json, sys
from urllib.parse import urlsplit
from playwright.sync_api import Error as PlaywrightError
from browser_macro_sprint import Rehearsal, button, data, expect, prepare_encounter, sync_playwright

FLOWS = {"observations": ("observations", None, "/observations", "Parametro registrato."),
         "allergies": ("conditions", "Aggiungi allergia", "/allergies", "Voce registrata."),
         "problems": ("conditions", "Aggiungi problema", "/problems", "Voce registrata."),
         "medications": ("conditions", "Aggiungi farmaco", "/medications", "Voce registrata.")}


class Hold:
    """Holds the answers to one request pattern once armed; the server has already executed them."""
    def __init__(self, page, pattern, method):
        self.page, self.method, self.armed, self.held, self.aborted = page, method, False, [], []
        page.route(pattern, self.handle)

    def handle(self, route):
        if self.armed and route.request.method == self.method: self.held.append((route, route.fetch()))
        else: route.fallback()

    def wait(self):
        for _ in range(200):
            if self.held: return
            self.page.wait_for_timeout(25)
        raise AssertionError("no request was held")

    def free(self):
        self.armed = False
        for route, response in self.held:
            try: route.fulfill(response=response)
            except PlaywrightError as error: self.aborted.append(str(error))   # already aborted by the router: what is being proved
        self.held.clear()


def journey(test):
    reception, doctor = test.open("RECEPTION"), test.open("DOCTOR")
    first, _, _ = prepare_encounter(test, reception, doctor)
    rows = [row for row in test.get(doctor, "/encounters?page=1&page_size=50").json()["items"] if row["public_id"] != first]
    mine = data(test.get(doctor, "/encounters/" + first))["patient"]
    other = next(row for row in rows if row["patient"]["public_id"] != mine["public_id"])
    status = lambda: doctor.locator("#route-status").inner_text()  # noqa: E731
    main = doctor.locator("#main-content")
    reread = Hold(doctor, f"**/api/v2/encounters/{first}", "GET")
    writes = Hold(doctor, f"**/api/v2/encounters/{first}/*", "POST")

    def fill(flow, step=1):                                # one code per step: an identical active entry is a 409 of the server
        section, opener, _, _ = FLOWS[flow]
        test.go(doctor, f"/app/doctor/encounters/{first}/{section}")
        if opener: button(doctor, opener).click()
        form = doctor.locator("#doctor-observation-form" if flow == "observations" else "form.doctor-inline-form:not([hidden])")
        choice = form.locator("select[name=clinical_code_public_id]"); expect(choice).to_be_enabled(); choice.select_option(index=1 if flow == "observations" else step)
        if flow == "observations": form.locator("[name=value_numeric]").fill("72"); form.locator("[name=unit_code]").fill("mmHg")
        return form

    notices = []
    def submit(form, where):
        button(form, "Registra").click()
        notice = form.locator(":scope > .alert button")    # ADR-049: an earlier submission is reconciled first, by choice
        doctor.wait_for_timeout(400)
        if not (reread.held or writes.held) and notice.count():
            notices.append([*where, form.locator(":scope > .alert").inner_text()]); notice.first.click()

    def open_other():
        doctor.evaluate("""path=>{const a=document.createElement('a');a.href=path;a.setAttribute('data-route','');a.textContent='altro';
          document.querySelector('#main-content').append(a);a.click()}""", "/app/doctor/encounters/" + other["public_id"])
        # C08 BL-19: a write not concluded asks first; the person chooses to leave, and everything below is proved as before.
        question = doctor.locator("dialog.state-dialog--unsaved"); expect(question).to_contain_text("Registrazione in corso")
        button(question, "Lascia pagina").click()
        expect(main.locator("h1").first).to_be_visible(); expect(main).to_contain_text(other["patient"]["display_name"])

    def clean(when, message):
        doctor.wait_for_timeout(500)
        assert message not in main.inner_text() and "Non ripetere" not in main.inner_text(), (when, "shown on another patient", main.inner_text()[:200])
        assert message not in status() and status().startswith("Pagina "), (when, "announced on another patient", status())
        assert mine["display_name"] not in main.inner_text(), when

    found = []
    def check(when, message):
        try: clean(when, message)
        except AssertionError as error: found.append(str(error))

    for flow, (_section, _opener, suffix, message) in FLOWS.items():
        form = fill(flow)                                              # the legitimate outcome, on its own page
        with doctor.expect_response(lambda r: r.url.endswith(suffix) and r.request.method == "POST") as event: submit(form, (flow, 1))
        assert event.value.status == 201, event.value.text()
        expect(doctor.locator("#route-status")).to_have_text(message); expect(main.locator("h1").first).to_be_focused()
        form = fill(flow, 2); reread.armed = True; submit(form, (flow, 2)); reread.wait()   # confirmed write, re-read in flight
        open_other(); reread.free(); check((flow, "left during the re-read"), message)
        form = fill(flow, 3); writes.armed = True; submit(form, (flow, 3)); writes.wait()   # the server has committed, the answer waits
        if not any(suffix in route.request.url for route, _ in writes.held): writes.free(); raise AssertionError("another POST was held")
        open_other(); writes.free(); check((flow, "left during the write"), message)
    # ADR-049 is unchanged: back on the access, the server knows the record whose answer was never read; nothing is resent
    form = fill("medications"); button(form, "Registra").click()
    expect(form.locator(":scope > .alert")).to_contain_text("risulta già registrato")
    assert notices == [], ("an unexpected reconciliation was accepted on the way", notices)   # each flow is its own operation
    assert not found, "\n".join(found)
    return {"encounter": first, "rows_per_flow": 3}


with sync_playwright() as p:
    browser = p.chromium.launch(); test = Rehearsal(browser, json.load(sys.stdin))
    assert urlsplit(test.origin).hostname == "127.0.0.1"
    print("R01_KEYED " + json.dumps(journey(test), ensure_ascii=False))
    browser.close()
