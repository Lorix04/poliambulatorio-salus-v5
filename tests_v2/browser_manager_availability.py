"""Chromium interactions with the real Salus scheduling API."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from browser_manager_care_relationships import sign_in


def save(page, route, status=201):
    review = page.get_by_role("button", name="Verifica e continua")
    review.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Conferma registrazione")
    expect(dialog.get_by_role("button", name="Indietro")).to_be_focused()
    confirm = dialog.get_by_role("button", name="Conferma")
    with page.expect_response(lambda response: response.url.endswith("/api/v2/admin/" + route)) as event:
        confirm.click()
    response = event.value
    assert response.status == status, (response.status, response.json())
    if status == 201:
        expect(dialog).to_be_hidden()
        expect(page.get_by_role("status").filter(has_text="Registrazione salvata")).to_be_visible()
        expect(review).to_be_focused()
    else:
        expect(dialog.get_by_role("alert")).to_contain_text("Conflitto")
        page.keyboard.press("Escape")
        expect(review).to_be_focused()
    return response


def screenshot(page, name, *, full_page=True):
    root = os.environ.get("SALUS_9E_EVIDENCE")
    if root:
        folder = Path(root) / "screenshots"
        folder.mkdir(exist_ok=True)
        phase = os.environ.get("SALUS_9E_RUN", "LOCAL").lower()
        page.screenshot(path=folder / f"{phase}-{name}.png", full_page=full_page)


def pick(page, name, value):
    try:
        page.get_by_label(name, exact=True).select_option(value)
    except Exception:
        print(page.get_by_role("main").aria_snapshot())
        screenshot(page, "field-unavailable")
        raise


def fill(page, name, value):
    page.get_by_label(name, exact=True).fill(value)


def context(browser, timezone, width, height):
    return browser.new_context(timezone_id=timezone, viewport={"width": width, "height": height})


def open_manager(browser_context, config, width, suffix=""):
    page = browser_context.new_page()
    page.set_default_timeout(5500)
    sign_in(page, config["origin"], config["manager"], config["password"], config["server_now"])
    expect(page.get_by_role("heading", name="Organizzazione", exact=True)).to_be_visible()
    if width < 768:
        page.get_by_role("button", name="Apri navigazione").click()
    screenshot(page, f"{width}-navigation{suffix}")
    link = page.get_by_role("link", name="Disponibilità", exact=True)
    expect(link).to_be_visible()
    link.click()
    expect(page.get_by_role("heading", name="Disponibilità professionisti")).to_be_visible()
    return page


def fill_template(page, config, day):
    pick(page, "Sede", config["site"])
    pick(page, "Professionista", config["doctor"])
    pick(page, "Prestazione", config["service"])
    pick(page, "Giorno della settimana", "1")
    fill(page, "Ora di inizio", "08:00")
    fill(page, "Ora di fine", "12:00")
    fill(page, "Valido dal", day)
    fill(page, "Valido fino al", day)


def check_civil_block_inputs(page):
    pick(page, "Operazione", "block")
    fill(page, "Inizio blocco", "2026-03-29T02:30")
    fill(page, "Fine blocco", "2026-03-29T03:30")
    page.get_by_role("button", name="Verifica e continua").click()
    expect(page.get_by_role("alert")).to_contain_text("Quest’ora non esiste")
    fill(page, "Inizio blocco", "2026-10-25T02:30")
    fill(page, "Fine blocco", "2026-10-25T03:30")
    offset = page.get_by_label("Offset dell’inizio", exact=True)
    expect(offset).to_be_visible()
    assert offset.locator("option").all_text_contents()[-2:] == ["UTC+02:00", "UTC+01:00"]
    pick(page, "Offset dell’inizio", "+02:00")
    return offset


def run(browser, config):
    origin = config["origin"]
    query = {"service_public_id": config["service"], "location_public_id": config["site"],
             "practitioner_public_id": config["doctor"]}
    reception = context(browser, "Europe/Rome", 1440, 900)
    reception_page = reception.new_page()
    sign_in(reception_page, origin, config["reception"], config["password"], config["server_now"])
    reception_page.goto(origin + "/app/manager/availability")
    expect(reception_page).to_have_url(origin + "/app/reception/today")

    def slots(day):
        request = reception.request.get(origin + "/api/v2/availability", params={**query, "date_from": day, "date_to": day})
        assert request.ok, request.status
        return request.json()["items"]

    tuesday = "2026-09-01"
    monday = "2026-08-31"
    assert not slots(tuesday)
    desktop = context(browser, "UTC", 1440, 900)
    page = open_manager(desktop, config, 1440)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    pick(page, "Operazione", "template")
    fill_template(page, config, tuesday)
    screenshot(page, "1440-template")
    result = save(page, "availability-templates")
    assert result.request.post_data_json["local_start"] == "08:00"
    assert result.request.post_data_json["weekday"] == 1
    page.reload()
    assert slots(tuesday)
    fill_template(page, config, tuesday)
    save(page, "availability-templates", status=409)
    check_civil_block_inputs(page)
    assert page.evaluate("document.documentElement.scrollWidth") == 1440
    assert not errors, errors
    desktop.close()

    mobile = context(browser, "America/New_York", 390, 844)
    page = open_manager(mobile, config, 390)
    page.on("pageerror", lambda error: errors.append(str(error)))
    pick(page, "Operazione", "exception")
    pick(page, "Sede", config["site"])
    pick(page, "Professionista", config["doctor"])
    pick(page, "Prestazione", config["service"])
    pick(page, "Effetto", "ADD")
    fill(page, "Data", tuesday)
    fill(page, "Ora di inizio", "14:00")
    fill(page, "Ora di fine", "18:00")
    fill(page, "Motivo", "Estensione orario QA")
    page.route("**/api/v2/admin/availability-exceptions", lambda route: route.abort("internetdisconnected"), times=1)
    review = page.get_by_role("button", name="Verifica e continua")
    review.click()
    dialog = page.get_by_role("dialog", name="Conferma registrazione")
    confirm = dialog.get_by_role("button", name="Conferma")
    confirm.click()
    expect(dialog.get_by_role("alert")).to_contain_text("Esito della registrazione incerto")
    expect(confirm).to_be_disabled()
    dialog.get_by_role("button", name="Indietro").click()
    expect(review).to_be_focused()
    added = save(page, "availability-exceptions")
    assert added.request.post_data_json["local_date"] == tuesday
    assert any(datetime.fromisoformat(slot["starts_at"]).hour >= 12 for slot in slots(tuesday))
    pick(page, "Sede", config["site"])
    pick(page, "Professionista", config["doctor"])
    pick(page, "Prestazione", config["service"])
    pick(page, "Effetto", "REMOVE")
    fill(page, "Data", monday)
    fill(page, "Ora di inizio", "08:00")
    fill(page, "Ora di fine", "09:00")
    fill(page, "Motivo", "Assenza QA")
    screenshot(page, "390-exception")
    screenshot(page, "390-exception-viewport", full_page=False)
    save(page, "availability-exceptions")
    assert all(datetime.fromisoformat(slot["starts_at"]).hour >= 7 for slot in slots(monday))

    offset = check_civil_block_inputs(page)
    pick(page, "Stanza", config["room"])
    fill(page, "Motivo", "Manutenzione QA")
    boundary = datetime.fromisoformat(config["occupied_end"])
    partial_start = (boundary - timedelta(minutes=15)).isoformat(timespec="minutes")
    end = (boundary + timedelta(hours=1)).isoformat(timespec="minutes")
    fill(page, "Inizio blocco", partial_start)
    fill(page, "Fine blocco", end)
    expect(offset).to_be_hidden()
    save(page, "schedule-blocks", status=409)
    fill(page, "Inizio blocco", config["occupied_end"])
    fill(page, "Fine blocco", end)
    before = slots(monday)
    block = save(page, "schedule-blocks")
    assert datetime.fromisoformat(block.request.post_data_json["starts_at"]).utcoffset() == timedelta(hours=2)
    after = slots(monday)
    assert len(after) < len(before) and any(slot["room_public_id"] == config["room"] for slot in before)

    pick(page, "Operazione", "closure")
    pick(page, "Sede", config["site"])
    fill(page, "Data", monday)
    fill(page, "Motivo", "Chiusura QA")
    screenshot(page, "390-closure")
    save(page, "closure-days")
    page.reload()
    assert not slots(monday)
    appointment = reception.request.get(origin + "/api/v2/appointments/" + config["appointment"])
    assert appointment.ok and appointment.json()["data"]["status"] == "BOOKED"
    assert page.evaluate("document.documentElement.scrollWidth") == 390
    assert not errors, errors
    mobile.close()
    rome = context(browser, "Europe/Rome", 1440, 900)
    page = open_manager(rome, config, 1440, "-rome")
    page.on("pageerror", lambda error: errors.append(str(error)))
    check_civil_block_inputs(page)
    pick(page, "Stanza", config["room"])
    fill(page, "Fine blocco", "2026-10-25T02:30")
    pick(page, "Offset della fine", "+01:00")
    fill(page, "Motivo", "Ritorno ora solare QA")
    fall = save(page, "schedule-blocks")
    fall_payload = fall.request.post_data_json
    assert fall_payload["starts_at"] == "2026-10-25T02:30:00+02:00"
    assert fall_payload["ends_at"] == "2026-10-25T02:30:00+01:00"
    assert not errors, errors
    rome.close()
    reception.close()
    print("Chromium 1440 UTC, 390 America/New_York and 1440 Europe/Rome: writes, keyboard, slot changes, conflict, adjacent block, DST and appointment integrity PASS")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            run(browser, json.load(sys.stdin))
        finally:
            browser.close()
