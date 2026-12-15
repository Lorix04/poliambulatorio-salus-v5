"""Evidence for Health Manager organization and site scope."""

from datetime import datetime
import json
import sys
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data
from browser_phase53_clinical import SIZES, capture
from browser_patient_booking_search import apply_zoom, zoom_context
from browser_patient_home_refinement import platform_fonts
from browser_reception_premium import check_axe


def flow(run, chromium):
    cfg = run.config
    reference = datetime.fromisoformat(cfg["reference"])
    manager = run.open("ORG_MANAGER", role="HEALTH_MANAGER", fixed_time=reference)
    names = {row["public_id"]: row["name"] for row in run.get(manager, "/governance/locations").json()["items"]}
    assert set(names) == {cfg["site"], cfg["alternate"]}
    prefix = "/app/manager"
    surfaces = (
        ("manager-panoramica", "overview", ".gov-kpi"),   # C07-T8: the overview shows KPI term/value pairs
        ("manager-organizzazione", "organization", ".gov-org-hero__title"),
        ("manager-sedi", "locations-rooms", ".gov-paged table"),
        ("manager-prestazioni", "services", ".gov-service-results table"),
        ("manager-professionisti", "practitioners", ".gov-practitioner-list table"),
        ("manager-disponibilita", "availability", "#availability-rule-site"),
        ("manager-relazioni", "care-relationships", ".gov-relationship-list .empty-state, .gov-relationship-list table"),
    )
    for surface, route, ready in surfaces:
        run.go(manager, f"{prefix}/{route}")
        expect(manager.locator(ready).first).to_be_visible()
        if route == "availability":
            expect(manager.get_by_label("Operazione", exact=True)).to_be_visible()
        for width, height in SIZES:
            manager.set_viewport_size({"width": width, "height": height})
            layout = capture(manager, surface, width, ready)
            assert layout["document"] <= width + 1, (surface, width, layout)
    manager.set_viewport_size({"width": 390, "height": 844})
    availability = prefix + "/availability"
    run.go(manager, availability)
    manager.get_by_role("link", name="Vai alle regole configurate").press("Enter")
    expect(manager.get_by_role("heading", name="Regole configurate")).to_be_focused()
    rule_site = manager.get_by_label("Sede delle regole", exact=True)
    editor = manager.get_by_label("Sede", exact=True)
    choice = manager.get_by_label("Operazione", exact=True)
    choice.select_option("closure")
    assert set(editor.locator("option").evaluate_all("options => options.map(option => option.value)")) == {"", *names}
    scope = manager.locator(".gov-availability-write-scope")
    expect(scope).to_contain_text("Sede di salvataggio")
    assert any(font.startswith("Manrope") for font in platform_fonts(manager, ".page-header h1"))
    assert any(font.startswith("Geist") for font in platform_fonts(manager, ".gov-availability-write-scope"))
    rule_site.select_option(cfg["site"])
    expect(scope).to_contain_text("Scegli la sede")
    created = {}
    for site in (cfg["alternate"], cfg["site"]):
        editor.select_option(site)
        expect(scope).to_contain_text(names[site])
        manager.get_by_label("Data", exact=True).fill(cfg["empty"])
        manager.get_by_label("Motivo", exact=True).fill("QA_FASE54")
        review = button(manager, "Verifica e continua")
        review.press("Enter")
        dialog = manager.get_by_role("dialog", name="Conferma registrazione")
        expect(dialog).to_contain_text(names[site])
        expect(button(dialog, "Indietro")).to_be_focused()
        manager.keyboard.press("Escape")
        expect(review).to_be_focused()
        review.click()
        with manager.expect_response(lambda r: r.url.endswith("/closure-days") and r.request.method == "POST") as event:
            button(dialog, "Conferma").click()
        row = data(event.value, 201)
        assert event.value.request.post_data_json["location_public_id"] == site
        created[site] = row["public_id"]
        expect(rule_site).to_have_value(site)
        expect(manager.locator(f'[data-rule-id="{row["public_id"]}"]')).to_be_visible()
    endpoint = "/governance/availability-rules"
    manager.reload()
    manager.get_by_label("Tipologia di regola", exact=True).select_option("closure")
    for site, public_id in created.items():
        rule_site.select_option(site)
        expect(manager.locator(f'[data-rule-id="{public_id}"]')).to_be_visible()
        actual = run.get(manager, endpoint, params={"kind": "closure", "location_public_id": site})
        assert actual.ok and any(row["public_id"] == public_id and row["location"]["public_id"] == site
                                 for row in actual.json()["items"])
        wrong = next(id for key, id in created.items() if key != site)
        expect(manager.locator(f'[data-rule-id="{wrong}"]')).to_have_count(0)
    auditor = run.open("AUDITOR", fixed_time=reference)
    print("MANAGER_CREATED " + json.dumps(created), flush=True)
    for account, only, forbidden in (("HEALTH_MANAGER", cfg["site"], cfg["alternate"]),
                                     ("FOREIGN_MANAGER", cfg["foreign_site"], cfg["site"])):
        scoped = run.open(account, role="HEALTH_MANAGER", fixed_time=reference)
        assert {row["public_id"] for row in run.get(scoped, "/governance/locations").json()["items"]} == {only}
        forbidden_read = run.get(scoped, endpoint, params={"kind": "closure", "location_public_id": forbidden})
        assert forbidden_read.ok and forbidden_read.json()["items"] == [] and forbidden_read.json()["total"] == 0
        assert run.post(scoped, "/admin/closure-days", {
            "location_public_id": forbidden, "closed_date": cfg["empty"], "reason": "QA_OUT_OF_SCOPE",
        }).status == 404
    assert run.get(auditor, endpoint, params={"kind": "closure"}).status == 403

    reception = run.open("RECEPTION", fixed_time=reference)
    booked = data(run.get(reception, "/appointments/" + cfg["booked"]))
    run.go(manager, availability)
    choice.select_option("block")
    manager.get_by_label("Stanza", exact=True).select_option(booked["room_public_id"])
    zone = ZoneInfo("Europe/Rome")
    for label, key in (("Inizio blocco", "starts_at"), ("Fine blocco", "ends_at")):
        manager.get_by_label(label, exact=True).fill(datetime.fromisoformat(booked[key]).astimezone(zone).strftime("%Y-%m-%dT%H:%M"))
    manager.get_by_label("Motivo", exact=True).fill("QA_CONFLITTO")
    button(manager, "Verifica e continua").click()
    dialog = manager.get_by_role("dialog", name="Conferma registrazione")
    run.action(manager, "/schedule-blocks", lambda: button(dialog, "Conferma").click(), 409)
    expect(dialog.get_by_role("alert")).to_contain_text("Conflitto")
    expect(dialog.get_by_role("alert")).to_be_focused()
    button(dialog, "Indietro").click()
    assert data(run.get(reception, "/appointments/" + cfg["booked"]))["status"] == "BOOKED"

    manager.route("**/api/v2/governance/availability-rules?*", lambda route: route.abort(), times=1)
    rule_site.select_option(cfg["alternate"])
    expect(manager.get_by_text("Impossibile caricare le regole", exact=True)).to_be_visible()
    button(manager, "Riprova").click()
    expect(manager.get_by_role("heading", name="Risultati", exact=True)).to_be_focused()
    check_axe(manager, "manager-disponibilita-390")
    with zoom_context(chromium) as (context, worker):
        context.add_cookies(manager.context.cookies())
        zoomed = context.pages[0]
        run.go(zoomed, availability)
        apply_zoom(worker, zoomed, 2)
        target = zoomed.get_by_label("Sede", exact=True)
        target.focus()
        expect(target).to_be_in_viewport()
        assert zoomed.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    print("MANAGER_MULTISITE 2 authorized sites, distinct writes and refresh, blocked cross-site/organization, conflict 409, retry, zoom 200%", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        flow(Rehearsal(browser, json.load(sys.stdin)), playwright.chromium)
