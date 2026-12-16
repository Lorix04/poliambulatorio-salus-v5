"""R01-A journey against the real FastAPI application and PostgreSQL: responses are held, delayed or dropped at the network
boundary AFTER the server has answered; nothing is simulated on the server side. Prints what the database must contain."""
import json, sys
from urllib.parse import urlsplit
from browser_macro_sprint import Rehearsal, button, data, expect, prepare_encounter, sync_playwright


def area(p): return p.locator('textarea[name="body"]')
def alert(p): return p.locator(".doctor-report-editor > .alert")
def line(p, text): expect(p.locator(".doctor-draft-status")).to_contain_text(text)


class Wire:
    """Counts the report writes of a page and decides when their answers arrive."""
    def __init__(self, page, report):
        self.page, self.sent, self.held, self.mode = page, [], [], "pass"
        page.route(f"**/api/v2/reports/{report}/*", self.handle)

    def handle(self, route):
        self.sent.append(route.request.url.rsplit("/", 1)[1])
        if self.mode == "hold":
            self.held.append((route, route.fetch())); return          # the server has committed; the answer waits
        if self.mode == "lose":
            route.fetch(); self.mode = "pass"; route.abort(); return   # committed, the answer is lost
        route.continue_()

    def wait_held(self):
        for _ in range(200):
            if self.held: return
            self.page.wait_for_timeout(25)
        raise AssertionError("the write never reached the server")

    def free(self):
        self.mode = "pass"
        for route, response in self.held: route.fulfill(response=response)
        self.held.clear()


def server(test, page, rid):
    row = data(test.get(page, "/reports/" + rid))
    return row["status"], row["version"], row["versions"][-1]["body"]


def start(test):
    reception, doctor = test.open("RECEPTION"), test.open("DOCTOR")
    eid, _, _ = prepare_encounter(test, reception, doctor)
    test.go(doctor, f"/app/doctor/encounters/{eid}/report")
    area(doctor).fill("Bozza iniziale")
    rid = test.action(doctor, "/reports", lambda: button(doctor, "Crea bozza").click(), 201)["public_id"]
    expect(doctor).to_have_url(test.origin + "/app/doctor/reports/" + rid); expect(area(doctor)).to_have_value("Bozza iniziale")
    return doctor, eid, rid


def main_journey(test):
    doctor, eid, rid = start(test); wire = Wire(doctor, rid); save = lambda: button(doctor, "Salva bozza").click()
    # 1. typing while the PATCH answer is on its way
    area(doctor).fill("Testo uno"); wire.mode = "hold"; save(); wire.wait_held()
    area(doctor).fill("Testo uno e seguito"); assert server(test, doctor, rid) == ("DRAFT", 2, "Testo uno")
    wire.free(); line(doctor, "modifiche successive non sono ancora salvate"); expect(area(doctor)).to_have_value("Testo uno e seguito")
    expect(button(doctor, "Finalizza referto")).to_be_disabled(); assert server(test, doctor, rid) == ("DRAFT", 2, "Testo uno")
    save(); line(doctor, "Nessuna modifica da salvare"); assert server(test, doctor, rid) == ("DRAFT", 3, "Testo uno e seguito")
    # 2. the answer is lost after the commit: nothing is claimed or resent, the verification recognises the save
    area(doctor).fill("Testo due"); wire.mode = "lose"; save(); expect(alert(doctor)).to_contain_text("Esito non confermato")
    area(doctor).fill("Testo due e oltre"); button(doctor, "Verifica l’esito").click(); line(doctor, "modifiche successive non sono ancora salvate")
    assert wire.sent == ["draft"] * 3 and server(test, doctor, rid) == ("DRAFT", 4, "Testo due")
    # 3. two tabs: the second one saves first; the first is refused, compares and keeps its own text with an explicit save
    other = doctor.context.new_page(); other.set_default_timeout(5500); test.go(other, "/app/doctor/reports/" + rid)
    area(other).fill("Dalla seconda scheda"); button(other, "Salva bozza").click(); line(other, "Nessuna modifica da salvare")
    save(); expect(alert(doctor)).to_contain_text("altra sessione"); expect(area(doctor)).to_have_value("Testo due e oltre")
    assert server(test, doctor, rid) == ("DRAFT", 5, "Dalla seconda scheda")
    button(doctor, "Confronta con la versione salvata").click(); expect(doctor.locator(".doctor-draft-compare")).to_contain_text("Dalla seconda scheda")
    button(doctor, "Continua con il mio testo").click(); assert server(test, doctor, rid)[1] == 5
    save(); line(doctor, "Nessuna modifica da salvare"); assert server(test, doctor, rid) == ("DRAFT", 6, "Testo due e oltre")
    # 4. the second tab finalizes the version it knows: refused, visible, still a draft
    button(other, "Finalizza referto").click(); button(other.get_by_role("dialog"), "Finalizza").click()
    expect(alert(other)).to_contain_text("altra sessione"); assert server(test, doctor, rid)[0] == "DRAFT"; other.close()
    # 5. the session ends elsewhere: the central flow leaves the page, the text is not kept and is never sent later
    area(doctor).fill("Testo mai registrato"); before = len(wire.sent)
    assert test.post(doctor, "/auth/logout").status in (200, 204)
    save(); expect(doctor).to_have_url(test.origin + "/staff/login"); assert "Testo mai registrato" not in doctor.content()
    stored = doctor.evaluate("async()=>JSON.stringify([{...localStorage},{...sessionStorage},history.state,(await indexedDB.databases()).length,(await caches.keys()).length])")
    assert "Testo mai registrato" not in stored and json.loads(stored)[3:] == [0, 0], stored
    again = test.open("DOCTOR"); test.go(again, "/app/doctor/reports/" + rid); expect(area(again)).to_have_value("Testo due e oltre")
    assert len(wire.sent) == before + 1 and server(test, again, rid) == ("DRAFT", 6, "Testo due e oltre")
    # 6. save and finalize at once: the finalization carries the version just saved
    area(again).fill("Testo definitivo"); test.action(again, "/draft", lambda: button(again, "Salva bozza").click(), 200, "PATCH")
    button(again, "Finalizza referto").click()
    test.action(again, "/finalize", lambda: button(again.get_by_role("dialog"), "Finalizza").click(), 200)
    expect(again.get_by_role("link", name="Crea correzione", exact=True)).to_be_visible()
    return {"report": rid, "status": "FINAL", "version": 8, "body": "Testo definitivo", "saves": 6,
            "never": ["Testo mai registrato"]}


def revoked(test):
    doctor, eid, rid = start(test)
    encounter = test.get(doctor, "/encounters/" + eid)
    area(doctor).fill("Testo dopo la revoca")
    page = doctor.context.new_page()
    done = test.post(page, f"/encounters/{eid}/entered-in-error", data={"reason_code": "DATA_ENTRY_ERROR"}, etag=encounter.headers["etag"]); page.close()
    assert done.status == 200, done.text()
    name = data(encounter)["patient"]["display_name"]; expect(doctor.locator("main")).to_contain_text(name)
    with doctor.expect_response(lambda r: r.url.endswith("/draft")) as event: button(doctor, "Salva bozza").click()
    assert event.value.status == 404, event.value.status
    expect(doctor.locator("main .alert")).to_contain_text("non più disponibile"); expect(area(doctor)).to_have_count(0)
    shown = doctor.locator("main").inner_text(); assert name not in shown and "revoca" not in shown.replace("revocata", ""), shown
    return {"report": rid, "status": "DRAFT", "version": 1, "body": "Bozza iniziale", "saves": 0, "never": ["Testo dopo la revoca"]}


with sync_playwright() as p:
    browser = p.chromium.launch(); test = Rehearsal(browser, json.load(sys.stdin))
    assert urlsplit(test.origin).hostname == "127.0.0.1"
    print("R01_DRAFT " + json.dumps({"main": main_journey, "revoked": revoked}[test.config["journey"]](test), ensure_ascii=False))
    browser.close()
