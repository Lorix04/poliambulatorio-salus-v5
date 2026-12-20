"""Browser checks for the governance rule inventory."""

import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from browser_manager_availability import context, fill, pick, save
from browser_manager_care_relationships import sign_in


READ = "**/api/v2/governance/availability-rules?*"


def screenshot(page, label):
    evidence = os.environ.get("SALUS_9E1_EVIDENCE")
    if evidence:
        target = Path(evidence) / "screenshots"
        target.mkdir(exist_ok=True)
        phase = os.environ.get("SALUS_9E1_RUN", "local").lower()
        page.screenshot(path=target / f"{phase}-{label}.png")


def open_inventory(browser, config, timezone, width, height):
    session = context(browser, timezone, width, height)
    page = session.new_page()
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    sign_in(page, config["origin"], config["manager"], config["password"], config["server_now"])
    page.goto(config["origin"] + "/app/manager/availability")
    expect(page.get_by_role("heading", name="Disponibilità professionisti")).to_be_visible()
    listing = page.get_by_role("region", name="Regole configurate")
    if os.environ.get("SALUS_9E1_RUN") == "UI_RED":
        expect(page.get_by_label("Operazione", exact=True)).to_be_visible()
        screenshot(page, "desktop-baseline")
    expect(listing).to_be_visible()
    return session, page, listing, errors


def select_kind(listing, kind):
    listing.get_by_label("Tipologia di regola").select_option(kind)


def assert_saved(listing, response):
    public_id = response.json()["data"]["public_id"]
    cell = listing.locator(f'[data-rule-id="{public_id}"]')
    expect(cell).to_be_visible()
    return public_id


def choose_site_and_doctor(page, config):
    pick(page, "Sede", config["site"])
    pick(page, "Professionista", config["doctor"])
    pick(page, "Prestazione", config["service"])


def run(browser, config):
    desktop, page, listing, errors = open_inventory(browser, config, "UTC", 1440, 900)
    pick(page, "Operazione", "template")
    choose_site_and_doctor(page, config)
    pick(page, "Giorno della settimana", "2")
    fill(page, "Ora di inizio", "15:00")
    fill(page, "Ora di fine", "18:00")
    fill(page, "Valido dal", "2026-09-02")
    fill(page, "Valido fino al", "2026-09-30")
    template = assert_saved(listing, save(page, "availability-templates"))
    page.reload()
    expect(listing.locator(f'[data-rule-id="{template}"]')).to_be_visible()

    select_kind(listing, "closure")
    expect(listing.get_by_role("row")).to_have_count(26)
    ids = listing.locator("[data-rule-id]").evaluate_all("(rows) => rows.map(row => row.dataset.ruleId)")
    next_page = listing.get_by_role("button", name="Successivi")
    next_page.focus()
    page.keyboard.press("Enter")
    expect(listing.get_by_role("row")).to_have_count(3)
    expect(listing.get_by_role("heading", name="Risultati")).to_be_focused()
    rest = listing.locator("[data-rule-id]").evaluate_all("(rows) => rows.map(row => row.dataset.ruleId)")
    assert len(set(ids + rest)) == 27
    listing.get_by_label("Sede delle regole").select_option(config["other_site"])
    expect(listing.get_by_role("row")).to_have_count(2)
    expect(listing.get_by_role("cell", name="Sede fuori perimetro")).to_be_visible()
    pick(page, "Operazione", "closure")
    pick(page, "Sede", config["site"])
    fill(page, "Data", "2026-11-01")
    fill(page, "Motivo", "Chiusura sintetica 9E.1")
    closure = assert_saved(listing, save(page, "closure-days"))
    listing.get_by_role("heading", name="Regole configurate").scroll_into_view_if_needed()
    screenshot(page, "desktop-closure")
    page.reload()
    select_kind(listing, "closure")
    expect(listing.locator(f'[data-rule-id="{closure}"]')).to_be_visible()
    assert "Chiusura sintetica 9E.1" not in listing.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") == 1440
    assert not errors, errors
    desktop.close()

    mobile, page, listing, errors = open_inventory(browser, config, "America/New_York", 390, 844)
    select_kind(listing, "exception")
    expect(listing.get_by_text("Nessuna regola configurata")).to_be_visible()
    pick(page, "Operazione", "exception")
    choose_site_and_doctor(page, config)
    pick(page, "Effetto", "REMOVE")
    fill(page, "Data", "2026-03-29")
    fill(page, "Ora di inizio", "01:30")
    fill(page, "Ora di fine", "03:30")
    fill(page, "Motivo", "Eccezione sintetica 9E.1")
    exception = assert_saved(listing, save(page, "availability-exceptions"))
    expect(listing.get_by_text("01:30–03:30", exact=False)).to_be_visible()
    page.reload()
    select_kind(listing, "exception")
    expect(listing.locator(f'[data-rule-id="{exception}"]')).to_be_visible()
    pick(page, "Operazione", "block")
    pick(page, "Stanza", config["room"])
    fill(page, "Inizio blocco", "2026-10-25T02:30")
    fill(page, "Fine blocco", "2026-10-25T02:30")
    pick(page, "Offset dell’inizio", "+02:00")
    pick(page, "Offset della fine", "+01:00")
    fill(page, "Motivo", "Blocco sintetico 9E.1")
    block = assert_saved(listing, save(page, "schedule-blocks"))
    expect(listing.get_by_text("GMT+02:00", exact=False)).to_be_visible()
    expect(listing.get_by_text("GMT+01:00", exact=False)).to_be_visible()
    period = listing.get_by_role("cell").filter(has_text="GMT+02:00").text_content()
    page.route(READ, lambda route: route.abort("internetdisconnected"), times=1)
    select_kind(listing, "closure")
    expect(listing.get_by_role("alert")).to_contain_text("Impossibile caricare")
    listing.get_by_role("button", name="Riprova").click()
    expect(listing.get_by_role("alert")).to_have_count(0)
    select_kind(listing, "block")
    expect(listing.locator(f'[data-rule-id="{block}"]')).to_be_visible()
    listing.scroll_into_view_if_needed()
    screenshot(page, "mobile-block")
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    assert not errors, errors
    mobile.close()

    rome, page, listing, errors = open_inventory(browser, config, "Europe/Rome", 1440, 900)
    select_kind(listing, "block")
    expect(listing.locator(f'[data-rule-id="{block}"]')).to_be_visible()
    assert listing.get_by_role("cell").filter(has_text="GMT+02:00").text_content() == period
    assert not errors, errors
    rome.close()
    print("Rules Chromium: 4 POST read-back, persistence, 27 distinct rows, site filter, network retry, keyboard and DST PASS")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            run(browser, json.load(sys.stdin))
        finally:
            browser.close()
