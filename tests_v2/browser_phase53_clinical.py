"""Browser interactions and reproducible screen captures for Phase 5.3."""

from datetime import datetime
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data, prepare_encounter
from browser_mobile_ux_sprint1 import MEASURE
from browser_patient_booking_search import apply_zoom, zoom_context
from browser_patient_home_refinement import platform_fonts
from browser_reception_premium import check_axe


SIZES = ((320, 720), (390, 844), (768, 1024), (1440, 900))


def capture(page, surface, width, target):
    page.evaluate("document.fonts.ready")
    page.evaluate("window.scrollTo({top:0, behavior:'instant'})")
    page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    layout = page.locator(target).first.evaluate(MEASURE)
    print("CLINICAL_LAYOUT " + json.dumps({"surface": surface, "screen": width, **layout}), flush=True)
    if root := os.environ.get("SALUS_CLINICAL_EVIDENCE"):
        folder = Path(root)
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{surface}-{width}.png", animations="disabled")
    return layout


def doctor_flow(run, chromium):
    cfg = run.config
    reference = datetime.fromisoformat(cfg["reference"])
    reception = run.open("RECEPTION", fixed_time=reference)
    doctor = run.open("DOCTOR", fixed_time=reference)
    eid, _, _ = prepare_encounter(run, reception, doctor)
    assert run.post(doctor, f"/encounters/{eid}/allergies", {
        "clinical_code_public_id": cfg["allergy"], "assertion": "PRESENT", "clinical_status": "ACTIVE"
    }).status == 201
    endpoint = "/encounters/" + eid
    encounter = data(run.get(doctor, endpoint))
    doctor.clock.set_fixed_time(datetime.fromisoformat(encounter["appointment"]["starts_at"]))
    base = "/app/doctor" + endpoint
    jump = 'a[href="#nurse-assignments-title"]'
    location = encounter["location"]["name"]
    visit_link = f'a[href="{base}"]'
    selected = f".doctor-worklist-table {visit_link}"
    observations = [
        ("doctor-oggi", "/app/doctor/today", selected),
        ("doctor-accessi", "/app/doctor/accesses", selected),
        ("doctor-visita", base, ".doctor-safety__patient strong"),
        ("doctor-parametri", base + "/observations", ".doctor-section-heading h1"),
        ("doctor-allergie", base + "/conditions", ".doctor-section-heading h1"),
        ("doctor-referto", base + "/report", ".doctor-report-title h1"),
    ]
    for semantic, route, landmark in observations:
        run.go(doctor, route)
        expect(doctor.locator(landmark).first).to_be_visible()
        for width, height in SIZES:
            doctor.set_viewport_size({"width": width, "height": height})
            layout = capture(doctor, semantic, width, landmark)
            assert layout["document"] <= width + 1, (semantic, width, layout)
    run.go(doctor, base)
    panel = doctor.get_by_role("region", name="Attività infermieristiche")
    title = panel.get_by_role("heading")
    expect(title).to_be_visible()
    for width, height in SIZES:
        doctor.set_viewport_size({"width": width, "height": height})
        title.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        if root := os.environ.get("SALUS_CLINICAL_EVIDENCE"):
            doctor.screenshot(path=Path(root) / f"doctor-assegnazioni-{width}.png", animations="disabled")
    doctor.set_viewport_size({"width": 320, "height": 720})
    doctor.locator(jump).click()
    expect(title).to_be_focused()
    for width, height in SIZES:
        doctor.set_viewport_size({"width": width, "height": height})
        run.go(doctor, "/app/doctor/today")
        expect(doctor.get_by_role("table").get_by_role("columnheader", name="Prestazione e sede")).to_have_count(1)
        row = doctor.locator(".doctor-worklist-table tr").filter(has=doctor.locator(visit_link))
        expect(row).to_contain_text(location)
        expect(row).to_contain_text("Esempio Venturi di Vallelunga")
        expect(row.get_by_role("link", name="Apri accesso di Alba Esempio Venturi di Vallelunga")).to_be_in_viewport()
        assert any(font.startswith("Manrope") for font in platform_fonts(doctor, ".doctor-page-heading h1"))
        assert any(font.startswith("Geist") for font in platform_fonts(doctor, ".doctor-person-cell strong"))
        row.locator(visit_link).press("Enter")
        nav = doctor.get_by_role("navigation", name="Sezioni accesso")
        expect(nav).to_be_visible()
        expect(doctor.locator(".doctor-allergy-alert")).to_contain_text("Allergene sintetico QA")
        expect(doctor.locator(".doctor-allergy-alert")).to_be_in_viewport()
        assert doctor.locator(".doctor-allergy-alert").evaluate(
            "el => Boolean(el.compareDocumentPosition(document.querySelector('.doctor-encounter-toolbar')) & 4)"
        ), f"Safety notice must precede encounter actions at {width}px"
        for label in ("Riepilogo", "Parametri", "Problemi e allergie", "Referto"):
            expect(nav.get_by_role("link", name=label, exact=True)).to_be_in_viewport()
        nav.get_by_role("link", name="Parametri", exact=True).click()
        expect(doctor.locator(".doctor-allergy-alert")).to_contain_text("Allergene sintetico QA")
        expect(doctor.locator(".doctor-allergy-alert")).to_be_in_viewport()
        expect(doctor.locator(".doctor-safety__patient strong")).to_contain_text("VALLELUNGA")
        if width == 390:
            check_axe(doctor, "doctor-parametri-390")
    print("DOCTOR_WORKLIST, ADJACENT_ACCESS, SAFETY_NOTICE and SECTION_NAV confirmed", flush=True)

    run.go(doctor, base + "/report")
    expect(button(doctor, "Completa accesso")).to_have_count(0)
    draft = doctor.locator('textarea[name="body"]')
    draft.fill("Nota sintetica non salvata.")
    leave = doctor.get_by_role("link", name="Parametri", exact=True)
    leave.click()
    unsaved = doctor.get_by_role("dialog", name="Modifiche non salvate")
    expect(button(unsaved, "Resta qui")).to_be_focused()
    button(unsaved, "Resta qui").click()
    expect(leave).to_be_focused()
    expect(draft).to_have_value("Nota sintetica non salvata.")
    with zoom_context(chromium) as (context, worker):
        context.add_cookies(doctor.context.cookies())
        zoomed = context.pages[0]
        run.go(zoomed, base + "/observations")
        apply_zoom(worker, zoomed, 2)
        expect(zoomed.locator(".doctor-allergy-alert")).to_be_in_viewport()
        navigation = zoomed.get_by_role("navigation", name="Sezioni accesso")
        target = navigation.get_by_role("link", name="Problemi e allergie")
        target.focus()
        expect(target).to_be_in_viewport()
        assert target.evaluate("""el => {
            const b = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2))
                && document.documentElement.scrollWidth <= innerWidth + 1;
        }""")
        print("DOCTOR_ZOOM 200% with visible warning, focus and reflow", flush=True)

    stale = run.open("DOCTOR", 390, fixed_time=reference)
    run.go(stale, base)
    complete = button(stale, "Completa accesso")
    expect(complete).to_be_visible()
    fresh = run.get(doctor, endpoint)
    assert run.post(doctor, endpoint + "/complete", etag=fresh.headers["etag"]).status == 200
    run.action(stale, "/complete", complete.click, 412)
    expect(stale.get_by_text("L’accesso è stato aggiornato in un’altra sessione.", exact=True)).to_be_visible()
    expect(complete).to_be_disabled()
    stale.reload()
    expect(stale.locator(".doctor-safety__state")).to_contain_text("ACCESSO COMPLETATO")
    expect(complete).to_have_count(0)
    print("DOCTOR_STALE_ETAG 412 and confirmed encounter on refresh", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        doctor_flow(Rehearsal(browser, json.load(sys.stdin)), playwright.chromium)
