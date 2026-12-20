"""Chromium workflow for the existing Salus Governance surface."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright
from browser_mfa import complete_mfa


def sign_in(page, origin, email, password, server_now=None):
    page.goto(origin + "/staff/login")
    page.locator("#login-email").fill(email)
    page.locator("#login-password").fill(password)
    with page.expect_response(lambda response: response.url.endswith("/api/v2/auth/login")) as signed_in:
        page.get_by_role("button", name="Accedi", exact=True).click()
    assert signed_in.value.status == 200
    # C02 ADR-042: real second factor. C10.1 B: a lane whose server runs on FrozenClock passes its instant (server_now), so
    # the TOTP code is computed for the time step the server checks; without it the real clock is used (unchanged).
    # C10.1 B: the factor is completed through the API, so the page still shows the MFA step; reopening the login page
    # lets the app itself route the now satisfied session to the role landing (same as Rehearsal.open).
    if complete_mfa(page, origin, email, server_now):
        page.goto(origin + "/staff/login")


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
    # C07 DEC-C07-04: the UI no longer creates relationships (no hand-typed patient identifier); the reason is stated.
    # The relationship is created through the API with the same command the dialog sent; list, detail, keyboard,
    # revoke, ETag, refresh and reflow assertions below are unchanged. The 390 px lost-answer case on creation was removed
    # with the dialog (the lost answer on revoke is covered by the C07.CARE_UNCERTAIN component contract).
    expect(page.get_by_role("button", name="Nuova relazione")).to_have_count(0)
    expect(page.get_by_text("Nuove relazioni non disponibili da questa pagina")).to_be_visible()
    csrf = page.request.get(origin + "/api/v2/auth/session").json()["data"]["csrf_token"]
    headers = {"Origin": origin, "X-CSRF-Token": csrf}
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)   # DEC-C07-03: the end must be future
    command = {"activation": "SCHEDULED", "practitioner_public_id": config["doctor"], "location_public_id": config["site"],
               "valid_from": start.isoformat(), "valid_until": (start + timedelta(days=1)).isoformat(),
               "reason_code": "CONTINUITY_OF_CARE"}
    invalid = page.request.post(create_path, data={**command, "patient_public_id": config["foreign_patient"]}, headers=headers)
    assert invalid.status == 404
    created = page.request.post(create_path, data={**command, "patient_public_id": config["patient"]}, headers=headers)
    assert created.status == 201, created.status
    relation = created.json()["data"]["public_id"]
    page.reload()
    page.get_by_role("table").first.wait_for()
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
    # C07 final closure: the revocation reason is chosen from the closed list (was a free code field until rc6).
    confirmation.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE")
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
    print(f"Chromium {width}x{height}: login, list, no creation control (DEC-C07-04), API 404/201, keyboard, 200, ETag, refresh and reflow PASS")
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
