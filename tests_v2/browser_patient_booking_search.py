"""Real Chromium interactions for the patient booking catalogue."""

from contextlib import contextmanager
import json
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data


VIEWPORTS = ((320, 720), (390, 844), (1440, 900))
BOOK = "/app/patient/book"
SELECTOR = ".patient-service-choice"
FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "v2"


def layout(test, width, height):
    page = test.open("PATIENT", width)
    page.set_viewport_size({"width": width, "height": height})
    with page.expect_response(lambda response: response.url.endswith("/js/patient-pages.mjs")) as module:
        with page.expect_response(lambda response: response.url.endswith("/styles/pages.css")) as stylesheet:
            test.go(page, BOOK)
    for result, path in ((module, "js/patient-pages.mjs"), (stylesheet, "styles/pages.css")):
        fingerprint = sha256(result.value.body()).hexdigest()
        assert fingerprint == sha256((FRONTEND / path).read_bytes()).hexdigest()
        print(f"Served {path}: {fingerprint}")
    expect(page.locator(SELECTOR)).to_have_count(8)
    return page


def slot_lookup(test, page, location, day):
    with page.expect_response(lambda response: urlsplit(response.url).path == "/api/v2/availability") as received:
        button(page, "Mostra disponibilità").click()
    response = received.value
    query = parse_qs(urlsplit(response.url).query)
    assert query["service_public_id"] == [test.config["service"]]
    assert query["location_public_id"] == [location]
    assert query["date_from"] == query["date_to"] == [day]
    assert response.ok, response.status
    return response.json()["items"]


def geometry(page):
    measured = page.locator(".patient-booking-form").evaluate("""form => ({
      document: document.documentElement.scrollWidth, viewport: innerWidth, dpr: devicePixelRatio,
      clipped: [...form.querySelectorAll('.patient-service-search, .patient-service-choice, .patient-service-choice > span')]
        .filter(e => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1)
        .map(e => e.className || e.tagName)
    })""")
    assert measured["document"] <= measured["viewport"] + 1 and not measured["clipped"], measured
    return measured


@contextmanager
def zoom_context(chromium, width=1440, height=900):
    # Chromium's own tab zoom changes the layout viewport and runs all media queries.
    with TemporaryDirectory(prefix="salus-qa-booking-zoom-") as directory:
        extension = Path(directory, "extension")
        extension.mkdir()
        (extension / "manifest.json").write_text(json.dumps({
            "name": "Salus QA Zoom", "version": "1", "manifest_version": 3,
            "permissions": ["tabs"], "background": {"service_worker": "worker.js"},
        }), encoding="utf-8")
        (extension / "worker.js").write_text("chrome.runtime.onInstalled.addListener(() => {});", encoding="utf-8")
        with chromium.launch_persistent_context(
            str(Path(directory, "profile")), channel="chromium", viewport={"width": width, "height": height},
            args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"],
        ) as context:
            worker = context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker")
            yield context, worker


def apply_zoom(worker, page, zoom):
    applied = worker.evaluate("""async zoom => {
      const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
      await chrome.tabs.setZoom(tab.id, zoom);
      return chrome.tabs.getZoom(tab.id);
    }""", zoom)
    assert applied == zoom
    page.wait_for_function("zoom => Math.abs(devicePixelRatio - zoom) < .01", arg=zoom)


def native_zoom(chromium, test, cookies):
    with zoom_context(chromium) as (context, worker):
        context.add_cookies(cookies)
        page = context.pages[0]
        test.go(page, BOOK)
        search = page.get_by_role("searchbox", name="Cerca una prestazione")
        search.fill("Visita dimostrativa")
        page.locator(SELECTOR).first.focus()
        for zoom in (1.25, 1.5, 2):
            apply_zoom(worker, page, zoom)
            measured = geometry(page)
            assert abs(measured["viewport"] - 1440 / zoom) <= 1
            print(f"Chromium native zoom {zoom}: {measured}")
            test.shot(page, f"zoom-{int(zoom * 100)}")


def catalogue(test, chromium):
    misses = []
    for width, height in VIEWPORTS:
        page = layout(test, width, height)
        cfg = test.config
        services = test.get(page, "/services").json()["items"]
        assert len(services) == len({row["public_id"] for row in services}) == 9
        assert services[-1]["public_id"] == cfg["service"]
        assert cfg["foreign_service"] not in {row["public_id"] for row in services}
        # C10.1 B (was: alternate not in /locations). C04 D3 / F70, api-contracts.md:288: the runtime Principal of a
        # PATIENT carries no site even when the stored role row has one, so the general catalogue lists the ACTIVE sites
        # of the own organization (alternate included) and none of another organization.
        locations = {row["public_id"] for row in test.get(page, "/locations").json()["items"]}
        assert {cfg["site"], cfg["alternate"]} <= locations and cfg["foreign_location"] not in locations, locations
        # C04.1 F61, api-contracts.md:283: the bookable sites for the service are only those that offer it.
        offering = test.get(page, "/availability/locations", params={"service_public_id": cfg["service"]})
        assert [row["public_id"] for row in offering.json()["items"]] == [cfg["site"]], offering.json()
        actual_slots = test.get(page, "/availability", params={
            "service_public_id": cfg["service"], "location_public_id": cfg["site"],
            "date_from": cfg["available"], "date_to": cfg["available"],
        }).json()["items"]
        assert actual_slots
        print(f"{width}px: {len(services)} unique authorized services, ninth has {len(actual_slots)} real slots")
        search = page.get_by_role("searchbox", name="Cerca una prestazione")
        test.shot(page, f"initial-{width}")
        for item in (services[0], services[7], services[8]):
            search.fill(item["name"])
            if item == services[8]:
                test.shot(page, f"ninth-{width}")
            labels = page.locator(f"{SELECTOR}:visible strong").all_text_contents()
            if labels != [item["name"]]:
                misses.append((width, item["name"], labels))
        if misses:
            continue
        for query in ("nessuna corrispondenza QA", "Prestazione altra organizzazione QA", "Prestazione sintetica 09"):
            search.fill(query)
            expect(page.locator(f"{SELECTOR}:visible")).to_have_count(0)
            expect(page.get_by_role("status").filter(has_text="Nessuna prestazione trovata")).to_be_visible()
        button(page, "Cancella ricerca").click()
        expect(search).to_be_focused()
        expect(search).to_have_value("")
        expect(page.locator(SELECTOR)).to_have_count(8)
        assert page.locator(f"{SELECTOR} strong").all_text_contents() == [row["name"] for row in services[:8]]
        search.fill("sintetica")
        assert page.locator(f"{SELECTOR} strong").all_text_contents() == [row["name"] for row in services[:8]]
        print(f"{width}px reflow: {geometry(page)}")
        if width == 1440:
            native_zoom(chromium, test, page.context.cookies())
        page.context.close()
    assert not misses, f"PB-01 visible search results: {misses}"


def focus(test):
    failures = []
    for width, height in VIEWPORTS:
        page = layout(test, width, height)
        clear = button(page, "Cancella ricerca")
        search = page.get_by_role("searchbox", name="Cerca una prestazione")
        clear.focus()
        page.keyboard.press("Tab")
        sample = page.evaluate("""() => {
          const element = document.activeElement, rect = element.getBoundingClientRect();
          return {id: element.id, className: element.className, width: rect.width,
                  visibleFocus: element.matches(':focus-visible')};
        }""")
        print(f"{width}px after Tab from clear: {sample}")
        test.shot(page, f"focus-{width}")
        if "patient-service-choice" not in sample["className"] or sample["width"] <= 1 or not sample["visibleFocus"]:
            failures.append((width, sample))
            continue
        page.keyboard.press("Shift+Tab")
        expect(clear).to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(search).to_be_focused()
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        expect(page.locator(SELECTOR).first).to_be_focused()
        mobile = page.evaluate("matchMedia('(max-width:47.99rem)').matches")
        choices = page.locator(f"{SELECTOR}:visible")
        if mobile:
            expect(choices).to_have_count(2)
            page.keyboard.press("Tab")
            expect(choices.nth(1)).to_be_focused()
            page.keyboard.press("Tab")
            toggle = button(page, "Mostra tutte le prestazioni")
            expect(toggle).to_be_focused()
            toggle.press("Enter")
            expect(choices).to_have_count(9)
            search.focus()
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")
            expect(choices.first).to_be_focused()
        for option in choices.all()[1:]:
            page.keyboard.press("Tab")
            expect(option).to_be_focused()
        page.keyboard.press("Tab")
        if mobile:
            expect(button(page, "Mostra meno prestazioni")).to_be_focused()
            page.keyboard.press("Tab")
        expect(page.locator("#booking-location")).to_be_focused()
        page.keyboard.press("Shift+Tab")
        if mobile:
            expect(button(page, "Mostra meno prestazioni")).to_be_focused()
            page.keyboard.press("Shift+Tab")
        expect(choices.last).to_be_focused()
        expect(page.locator("#booking-service")).to_have_attribute("type", "hidden")
        page.locator("#booking-location").select_option(test.config["site"])
        search.fill("Visita dimostrativa")
        button(page, "Mostra disponibilità").click()
        expect(search).to_have_attribute("aria-invalid", "true")
        expect(search).to_have_accessible_description(
            "Cerca per nome e scegli una prestazione dall’elenco. Seleziona una prestazione dall’elenco."
        )
        page.locator(".error-summary a").get_by_text("Seleziona una prestazione", exact=False).click()
        expect(search).to_be_focused()
        search.press("Tab")
        page.keyboard.press("Tab")
        option = page.get_by_role("button", name="Visita dimostrativa", exact=False)
        expect(option).to_be_focused()
        page.keyboard.press("Space")
        if mobile:
            change = button(page, "Cambia prestazione")
            expect(change).to_be_focused()
            expect(search).to_be_hidden()
            change.press("Enter")
            expect(search).to_be_focused()
        else:
            expect(option).to_be_focused()
        expect(option).to_have_attribute("aria-pressed", "true")
        expect(search).not_to_have_attribute("aria-invalid", "true")
        print(f"{width}px accessibility tree:\n{page.locator('.patient-booking-form').aria_snapshot()}")
        axe = os.environ.get("SALUS_BOOKING_AXE_PATH")
        if axe:
            page.add_script_tag(path=axe)
            result = page.evaluate("""async () => {
              const {testEngine, violations, incomplete} = await axe.run('.patient-booking-form');
              const id = rules => rules.map(rule => rule.id);
              return {version: testEngine.version, violations: id(violations), incomplete: id(incomplete)};
            }""")
            print(f"{width}px scoped axe: {result}")
            assert not result["violations"], result
        page.context.close()
    assert not failures, f"PB-02 invisible stop: {failures}"


def booking(test):
    cfg = test.config
    page = layout(test, 390, 844)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    search = page.get_by_role("searchbox", name="Cerca una prestazione")
    search.fill("Visita dimostrativa")
    option = page.get_by_role("button", name="Visita dimostrativa", exact=False)
    option.click()
    button(page, "Cambia prestazione").click()
    expect(search).to_be_focused()
    expect(option).to_have_attribute("aria-pressed", "true")
    expect(search).to_have_value("Visita dimostrativa")
    option.scroll_into_view_if_needed()
    test.shot(page, "selected-390")
    button(page, "Cancella ricerca").click()
    expect(search).to_have_value("")
    expect(page.get_by_role("status").filter(has_text="Visita dimostrativa")).to_be_visible()
    location = page.locator("#booking-location")
    day = page.locator("#booking-date")
    location.select_option(cfg["site"])
    day.fill(cfg["empty"])
    assert slot_lookup(test, page, cfg["site"], cfg["empty"]) == []
    expect(page.get_by_role("heading", name="Nessuna disponibilità")).to_be_visible()
    # C10.1 B (was: select the alternate site and expect no slots). C04.1 F61: once the service is chosen the select
    # offers only the sites that offer it; the alternate site (same organization, no calendar) is not an option.
    expect(location.locator("option")).to_have_count(2)
    assert location.locator("option").evaluate_all("rows => rows.map(row => row.value)") == ["", cfg["site"]]
    expect(page.locator("#booking-location-hint")).to_have_text("Questa prestazione è disponibile in una sola sede.")
    day.fill(cfg["available"])
    # The server keeps the distinction the select no longer exposes: a site of the own organization that does not
    # offer the service computes no slots (200, empty); a site of another organization is out of scope (404).
    query = {"service_public_id": cfg["service"], "date_from": cfg["available"], "date_to": cfg["available"]}
    unavailable = test.get(page, "/availability", params={**query, "location_public_id": cfg["alternate"]})
    assert unavailable.status == 200 and unavailable.json()["items"] == [], unavailable.status
    assert test.get(page, "/availability", params={**query, "location_public_id": cfg["foreign_location"]}).status == 404
    location.select_option(cfg["site"])
    available = slot_lookup(test, page, cfg["site"], cfg["available"])
    assert available
    page.get_by_role("heading", name="Prime disponibilità").scroll_into_view_if_needed()
    expect(page.locator(".patient-slot-row").first).to_be_visible()
    test.shot(page, "availability-390")
    page.locator(".patient-slot-row").first.click()
    expect(page.locator(".patient-confirmation-list")).to_contain_text("Visita dimostrativa")
    booked = test.action(page, "/api/v2/appointments", lambda: button(page, "Conferma prenotazione").click(), 201)
    success = page.get_by_role("heading", name="Prenotazione confermata")
    expect(success).to_be_visible()
    success.scroll_into_view_if_needed()
    test.shot(page, "confirmation-390")
    page.get_by_role("link", name="Vedi appuntamento", exact=True).click()
    identifier = booked["public_id"]
    expect(page).to_have_url(test.origin + "/app/patient/appointments/" + identifier)
    assert data(test.get(page, f"/appointments/{identifier}"))["status"] == "BOOKED"
    for actor in ("OTHER_PATIENT", "SITE_B_RECEPTION"):
        other = test.open(actor, 390)
        assert test.get(other, f"/appointments/{identifier}").status == 404
        print(f"{actor}: 404 on appointment lookup")
    reception = test.open("RECEPTION")
    assert test.get(reception, f"/appointments/{identifier}").ok
    assert not errors, errors
    print(f"BOOKED {identifier}")


if __name__ == "__main__":
    config = json.load(sys.stdin)
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        print(f"Chromium {browser.version}")
        rehearsal = Rehearsal(browser, config)
        if sys.argv[1] == "catalogue":
            catalogue(rehearsal, playwright.chromium)
        else:
            {"focus": focus, "booking": booking}[sys.argv[1]](rehearsal)
