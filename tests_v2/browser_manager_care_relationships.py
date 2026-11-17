"""Chromium workflow for the existing Salus Governance surface."""

import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright


def sign_in(page, origin, email, password):
    page.goto(origin + "/staff/login")
    page.locator("#login-email").fill(email)
    page.locator("#login-password").fill(password)
    with page.expect_response(lambda response: response.url.endswith("/api/v2/auth/login")) as signed_in:
        page.get_by_role("button", name="Accedi", exact=True).click()
    assert signed_in.value.status == 200


def verify(browser, config, width, height):
    origin = config["origin"]
    path = "/app/manager/care-relationships"
    create_path = origin + "/api/v2/care-relationships/longitudinal"
    evidence = os.environ.get("SALUS_9D_EVIDENCE")
    phase = os.environ.get("SALUS_9D_PHASE", "local").lower()
    context = browser.new_context(viewport={"width": width, "height": height}, timezone_id="America/New_York")
    page = context.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    sign_in(page, origin, "care-manager@example.com", config["password"])
    page.goto(origin + path)
    expect(page.get_by_role("heading", name="Relazioni assistenziali")).to_be_visible()
    page.get_by_role("heading", name="Nessun risultato").or_(page.get_by_role("table")).first.wait_for()
    if evidence and phase != "full":
        page.screenshot(path=Path(evidence) / "screenshots" / f"{phase}-{width}-list.png", full_page=True)
    launch = page.get_by_role("button", name="Nuova relazione", exact=True)
    expect(launch).to_be_visible()
    launch.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Nuova relazione longitudinale")
    patient = dialog.get_by_label("ID pubblico del paziente", exact=True)
    doctor = dialog.get_by_label("Professionista", exact=True)
    site = dialog.get_by_label("Sede", exact=True)
    reason = dialog.get_by_label("Codice motivo", exact=True)
    expect(patient).to_be_focused()
    page.keyboard.press("Escape")
    expect(launch).to_be_focused()
    launch.click()
    patient.fill(config["foreign_patient"])
    doctor.select_option(config["doctor"])
    site.select_option(config["site"])
    dialog.get_by_label("Valida dal (UTC)", exact=True).fill("2026-11-14T10:00")
    dialog.get_by_label("Valida fino al (UTC)", exact=True).fill("2026-11-15T10:00")
    reason.fill("CONTINUITY_OF_CARE")
    save = dialog.get_by_role("button", name="Crea relazione")
    with page.expect_response(lambda r: r.url == create_path) as invalid:
        save.click()
    assert invalid.value.status == 404
    expect(dialog.get_by_role("alert")).to_contain_text("non disponibile")
    patient.fill(config["patient"])
    if evidence and phase != "full":
        page.screenshot(path=Path(evidence) / "screenshots" / f"{phase}-{width}-create.png")
    request_count = []
    page.on("request", lambda request: request_count.append(request.url) if request.url == create_path else None)
    if width == 390:
        page.route(create_path, lambda route: route.abort("internetdisconnected"), times=1)
        save.click()
        expect(dialog.get_by_role("alert")).to_contain_text("Verifica l’elenco")
        assert len(request_count) == 1
        request_count.clear()
    with page.expect_response(lambda r: r.url == create_path and r.status == 201) as created:
        save.focus()
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    assert len(request_count) == 1
    recorded = created.value.request.post_data_json
    assert recorded["valid_from"] == "2026-11-14T10:00:00.000Z"
    assert recorded["valid_until"] == "2026-11-15T10:00:00.000Z"
    relation = created.value.json()["data"]["public_id"]
    detail = page.get_by_role("complementary").filter(has=page.get_by_role("heading", name="Dettaglio relazione"))
    revoke = detail.get_by_role("button", name="Revoca relazione", exact=True)
    expect(revoke).to_be_visible()
    page.reload()
    revoke.focus()
    page.keyboard.press("Enter")
    confirmation = page.get_by_role("dialog", name="Revoca relazione")
    expect(confirmation).to_contain_text("storico")
    expect(confirmation.get_by_role("button", name="Annulla")).to_be_focused()
    page.keyboard.press("Escape")
    expect(revoke).to_be_focused()
    revoke.click()
    confirmation.get_by_label("Codice motivo", exact=True).fill("END_OF_CARE")
    if evidence and phase != "full":
        page.screenshot(path=Path(evidence) / "screenshots" / f"{phase}-{width}-revoke.png")
    with page.expect_response(lambda r: r.url.endswith(f"/{relation}/revoke")) as revoked:
        confirmation.get_by_role("button", name="Conferma revoca").click()
    assert revoked.value.status == 200
    assert revoked.value.request.headers["if-match"] == f'"care-relationship:{relation}:1"'
    expect(detail.locator('[data-status="REVOKED"]')).to_be_visible()
    page.reload()
    expect(detail.locator('[data-status="REVOKED"]')).to_be_visible()
    expect(revoke).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth") == width
    assert not errors, errors
    if evidence and phase != "full":
        page.screenshot(path=Path(evidence) / "screenshots" / f"{phase}-{width}-revoked.png", full_page=True)
    print(f"Chromium {width}x{height}: login, list, keyboard, eligible catalogs, 404, single submit, 201, 200, ETag, refresh and reflow PASS")
    context.close()


def verify_scope(browser, config):
    origin = config["origin"]
    path = "/app/manager/care-relationships"
    for account in ("other-site", "outsider", "reception"):
        page = browser.new_page()
        try:
            sign_in(page, origin, f"care-{account}@example.com", config["password"])
            if account == "reception":
                page.goto(origin + path)
                expect(page.get_by_role("heading", name="Relazioni assistenziali")).to_have_count(0)
                expect(page.get_by_role("button", name="Nuova relazione")).to_have_count(0)
            else:
                with page.expect_response(lambda r: "/api/v2/governance/care-relationships?" in r.url) as result:
                    page.goto(origin + path)
                assert result.value.status == 200 and result.value.json()["items"] == []
                expect(page.get_by_role("heading", name="Nessun risultato")).to_be_visible()
                expect(page.get_by_role("button", name="Revoca relazione")).to_have_count(0)
        finally:
            page.close()
    print("Chromium scope: other site and organization see an empty list; Reception route has no relation controls")


if __name__ == "__main__":
    scenario = json.load(sys.stdin)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for dimensions in ((1440, 900), (390, 844)):
            verify(browser, scenario, *dimensions)
        verify_scope(browser, scenario)
        browser.close()
