"""Capture and verify Administration journeys against FastAPI and PostgreSQL QA."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data, fill
from browser_patient_booking_search import apply_zoom, zoom_context


VIEWPORTS = ((320, 720), (390, 844), (768, 1024), (1440, 900))
OPTIONS = "**/api/v2/admin/provisioning-options"


def shot(page, name, width):
    root = os.environ.get("SALUS_SYSADMIN_EVIDENCE")
    if root:
        output = Path(root)
        output.mkdir(parents=True, exist_ok=True)
        page.evaluate("document.fonts.ready")
        page.screenshot(path=output / f"sysadmin-{name}-{width}.png", animations="disabled")


def assert_reflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def collect_screens(test, page, path, config):
    for width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        for name, route, ready in (
            ("utenti", "/administration/users", ".admin-user-table"),
            ("account", path, ".admin-detail-heading"),
            ("nuovo", "/administration/users/new", "#staff-organization option[value]:not([value=''])"),
            ("ruoli", "/administration/roles", ".admin-data-table"),
            ("sessioni", "/administration/sessions", ".admin-user-table a[href$='?view=sessions']"),
            ("sicurezza", "/administration/security", ".administration-main--security h1"),
        ):
            test.go(page, route)
            expect(page.locator(ready).first).to_have_count(1)
            if name == "sessioni":
                expect(page.get_by_role("heading", name="Sessioni per account", level=1)).to_be_visible()
            assert_reflow(page)
            shot(page, name, width)
        test.go(page, path + "/assignment")
        page.locator("#assignment-org").select_option(config["org"])
        page.locator("#assignment-role").select_option("RECEPTION")
        page.locator("#assignment-location").select_option(config["alternate"])
        assert_reflow(page)
        shot(page, "assegnazione", width)


def premium_assignment(test, page, path, user, former, config):
    page.set_viewport_size({"width": 390, "height": 844})
    test.go(page, path + "/assignment")
    form = page.locator(".admin-assignment-form")
    current = page.get_by_role("region", name="Assegnazione attuale")
    expect(current).to_contain_text("managed.macro@demo.example.com")
    expect(current).to_contain_text(former["assignment"]["role_name"])
    expect(current).to_contain_text(former["assignment"]["location"])
    org, loc, role = (form.locator(f"#assignment-{name}") for name in ("org", "location", "role"))
    assert org.evaluate("(el) => el.compareDocumentPosition(el.form.querySelector('#assignment-location')) & 4")
    assert loc.evaluate("(el) => el.compareDocumentPosition(el.form.querySelector('#assignment-role')) & 4")
    expect(loc).to_be_disabled()
    expect(loc.locator("option")).to_have_text("Seleziona prima l’organizzazione")
    options = data(test.get(page, "/admin/provisioning-options"))
    foreign = next(row for row in options["locations"] if row["organization_public_id"] != config["org"])
    org.select_option(config["org"])
    expect(loc.locator(f"option[value='{foreign['public_id']}']")).to_have_count(0)
    loc.select_option(config["alternate"])
    role.select_option("RECEPTION")
    destination = page.get_by_role("region", name="Nuova assegnazione")
    expect(destination).to_contain_text("Sede B sintetica")
    expect(destination).to_contain_text("Reception")
    destination.scroll_into_view_if_needed()
    shot(page, "riepilogo-assegnazione", 390)
    org.select_option(foreign["organization_public_id"])
    expect(loc).to_have_value("")
    expect(loc.locator(f"option[value='{config['alternate']}']")).to_have_count(0)
    expect(destination).not_to_contain_text("Sede B sintetica")
    org.select_option(config["empty_org"])
    expect(loc).to_be_disabled()
    expect(loc.locator("option")).to_have_text("Nessuna sede disponibile")
    assert_reflow(page)
    page.route(OPTIONS, lambda route: route.abort("failed"))
    test.go(page, path + "/assignment")
    retry = button(page, "Riprova")
    expect(retry).to_be_visible()
    expect(button(page, "Conferma riassegnazione")).to_have_count(0)
    page.unroute(OPTIONS)
    retry.click()
    expect(current).to_be_visible()
    org.select_option(config["org"])
    loc.select_option(config["alternate"])
    role.select_option("RECEPTION")
    form.locator("#assignment-reason").fill("QA_PHASE54")
    endpoint = "/admin/users/" + user
    detail = test.get(page, endpoint)
    wrong_site = test.post(page, endpoint + "/roles", {
        "role_code": "RECEPTION", "organization_public_id": config["org"],
        "location_public_id": foreign["public_id"], "reason_code": "QA_BAD_SCOPE",
    }, etag=detail.headers["etag"])
    assert wrong_site.status == 404
    assert data(test.get(page, endpoint))["assignment"] == former["assignment"]
    assigned = test.action(page, "/roles", lambda: button(form, "Conferma riassegnazione").click(), 201)
    expect(page).to_have_url(test.origin + path)
    page.reload()
    expect(page.get_by_role("cell", name=re.compile(r"Sede B sintetica · MACRO-B$"))).to_be_visible()
    new_data = data(test.get(page, endpoint))["assignment"]
    assert (new_data["role_code"], new_data["organization_public_id"], new_data["location_public_id"]) == (
        "RECEPTION", config["org"], config["alternate"])
    audit = test.get(page, "/audit-events", params={"event_code": "USER_ROLE_REASSIGNED",
                                                    "target_public_id": assigned["public_id"]})
    assert audit.ok and len(audit.json()["items"]) == 1
    # C09 (RV-C09-02-1): a code typed by hand is never shown back, to any reader; only the codes the application knows are.
    assert audit.json()["items"][0]["metadata"]["reason_code"] == "UNCODED_REASON"
    stale = test.post(page, endpoint + "/roles", {
        "role_code": "RECEPTION", "organization_public_id": config["org"],
        "location_public_id": config["site"], "reason_code": "QA_STALE",
    }, etag=detail.headers["etag"])
    assert stale.status == 412
    assert data(test.get(page, endpoint))["assignment"] == new_data
    return endpoint


def check_remaining(test, page, target, account, endpoint, config):
    assert test.get(target, "/auth/session").status == 401
    moved = test.open("MANAGED", role="RECEPTION")
    assert test.get(moved, endpoint).status == 403
    assert test.get(moved, "/governance/locations").status == 403
    page.reload()
    button(page, "Revoca tutte le sessioni").click()
    dialog = page.get_by_role("dialog", name="Revocare tutte le sessioni?")
    expect(dialog).to_contain_text(account)
    expect(button(dialog, "Indietro")).to_be_focused()
    shot(page, "conferma-revoca", 390)
    page.keyboard.press("Escape")
    expect(button(page, "Revoca tutte le sessioni")).to_be_focused()
    assert test.get(moved, "/auth/session").status == 200
    button(page, "Revoca tutte le sessioni").click()
    test.action(page, "/sessions/revoke", lambda: button(dialog, "Revoca tutte").click(), 204)
    assert test.get(moved, "/auth/session").status == 401
    page.reload()
    expect(page.get_by_text("Nessuna sessione", exact=True)).to_be_visible()
    revoked = test.get(page, "/audit-events", params={"event_code":"SESSION_REVOKED", "target_public_id": endpoint.rsplit("/", 1)[1]})
    assert revoked.ok and revoked.json()["items"]

    restored = test.open("MANAGED", role="RECEPTION")
    page.get_by_label("Motivo della modifica").select_option("ADMIN_REQUEST")
    button(page, "Sospendi account").click()
    status_dialog = page.get_by_role("dialog", name="Sospendi account?")
    expect(status_dialog).to_contain_text(account)
    expect(status_dialog).to_contain_text("Sede B sintetica")
    test.action(page, "/status", lambda: button(status_dialog, "Conferma").click(), 200, "PATCH")
    assert test.get(restored, "/auth/session").status == 401
    page.reload()
    expect(page.locator(".admin-detail-title")).to_contain_text("Sospeso")
    page.get_by_label("Motivo della modifica").select_option("ADMIN_REQUEST")
    button(page, "Riattiva account").click()
    status_dialog = page.get_by_role("dialog", name="Riattiva account?")
    expect(status_dialog).to_contain_text(account)
    test.action(page, "/status", lambda: button(status_dialog, "Conferma").click(), 200, "PATCH")
    page.reload()
    expect(page.locator(".admin-detail-title")).to_contain_text("Attivo")
    assert data(test.get(page, endpoint))["status"] == "ACTIVE"
    assert test.get(restored, "/auth/session").status == 401
    audits = test.get(page, "/audit-events", params={"target_public_id": endpoint.rsplit("/", 1)[1]})
    assert {"USER_SUSPENDED", "USER_REENABLED"} <= {event["event_code"] for event in audits.json()["items"]}

    page.route(OPTIONS, lambda route: route.abort("failed"))
    test.go(page, "/administration/users/new")
    create = button(page, "Crea account")
    expect(create).to_be_disabled()
    retry = button(page, "Riprova")
    expect(retry).to_be_visible()
    page.unroute(OPTIONS)
    retry.click()
    expect(create).to_be_enabled()
    form = page.locator(".admin-new-form")
    loc = form.locator("#staff-location")
    expect(loc).to_be_disabled()
    form.locator("#staff-organization").select_option(config["org"])
    loc.select_option(config["alternate"])
    form.locator("#staff-role").select_option("RECEPTION")
    fill(page, {"#staff-first-name": "Alessandra Stefania", "#staff-last-name": "Conti della Valle Sintetica",
                "#staff-email": "fase54-nuovo-account@demo.example.com", "#staff-code":"F54-SYNTH"})
    created = test.action(page, "/admin/staff-accounts", lambda: button(page, "Crea account").click(), 201)
    expect(page.get_by_role("heading", name="Account creato")).to_be_visible()
    new = data(test.get(page, "/admin/users/" + created["public_id"]))
    assert new["status"] == "INVITED" and new["assignment"]["location_public_id"] == config["alternate"]

    test.go(page, "/administration/users")
    search = page.get_by_role("textbox", name="Cerca per nome o e-mail")
    search.fill("risultato-inesistente-fase54")
    button(page, "Cerca").click()
    expect(page.get_by_role("heading",name="Nessun account")).to_be_visible()
    search.fill("fase54-nuovo-account")
    button(page, "Cerca").click()
    expect(page.locator(".admin-user-table")).to_contain_text("Conti della Valle Sintetica")
    assert_reflow(page)
    button_route = f"/administration/users/{created['public_id']}"
    page.get_by_role("link", name="Apri", exact=True).click()
    expect(page).to_have_url(test.origin + button_route)
    page.get_by_label("Motivo della modifica").select_option("ADMIN_REQUEST")
    button(page, "Disabilita account").click()
    disable = page.get_by_role("dialog", name="Disabilita account?")
    expect(disable).to_contain_text("fase54-nuovo-account@demo.example.com")
    test.action(page, "/status", lambda: button(disable, "Conferma").click(), 200, "PATCH")
    page.reload()
    expect(page.locator(".admin-detail-title")).to_contain_text("Disabilitato")
    assert data(test.get(page, "/admin/users/" + created["public_id"]))["status"] == "DISABLED"
    audit = test.get(page, "/audit-events", params={"event_code": "USER_DISABLED", "target_public_id": created["public_id"]})
    assert audit.ok and audit.json()["items"]


def check_accessibility(test, chromium, page, path):
    with zoom_context(chromium) as (context, worker):
        context.add_cookies(page.context.cookies())
        view = context.new_page()
        test.go(view, path + "/assignment")
        apply_zoom(worker, view, 2)
        expect(view.get_by_role("heading", name="Cambia assegnazione")).to_be_visible()
        assert_reflow(view)
        org = view.locator("#assignment-org")
        org.focus()
        expect(org).to_be_focused()
        expect(org).to_be_in_viewport()
    test.go(page, path + "/assignment")
    page.evaluate("document.fonts.ready")
    assert "Manrope" in page.locator("h1").evaluate("(node) => getComputedStyle(node).fontFamily")
    assert "Geist" in page.locator("#assignment-org").evaluate("(node) => getComputedStyle(node).fontFamily")
    assert page.evaluate("['Manrope','Geist'].every(name => [...document.fonts].some(face => face.family === name && face.status === 'loaded'))")
    if axe := os.environ.get("SALUS_MOBILE_AXE"):
        page.add_script_tag(path=axe)
        findings = page.evaluate("""async () => {
          const {violations, incomplete} = await axe.run('main', {
            runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa']}
          });
          return {violations: violations.map(r => r.id), incomplete: incomplete.map(r => r.id)};
        }""")
        print("ADMIN54_AXE", json.dumps(findings), flush=True)
        assert not findings["violations"]


def run(browser, chromium, config):
    test = Rehearsal(browser, config)
    page = test.open("SYSADMIN", fixed_time=datetime.fromisoformat(config["fixed_time"]))
    target = test.open("MANAGED")
    account = config["accounts"]["MANAGED"]
    users = test.get(page, "/admin/users", params={"q": account})
    user = users.json()["items"][0]["public_id"]
    path = "/administration/users/" + user
    current = data(test.get(page, "/admin/users/" + user))
    collect_screens(test, page, path, config)
    endpoint = premium_assignment(test, page, path, user, current, config)
    check_remaining(test, page, target, account, endpoint, config)
    check_accessibility(test, chromium, page, path)
    print("ADMIN54_PASS viewport=320/390/768/1440 scope/creation/reassignment/revocation/audit+zoom", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as chromium:
        run(chromium, playwright.chromium, json.load(sys.stdin))
