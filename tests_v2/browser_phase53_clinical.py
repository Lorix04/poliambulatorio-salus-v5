"""Browser interactions and reproducible screen captures for Phase 5.3."""

from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, acknowledge_identity, button, data, fill_observation, prepare_encounter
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
    doctor.set_viewport_size({"width": 390, "height": 460})
    draft.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
    draft.focus()
    doctor_identity = doctor.locator(".doctor-safety__patient strong").evaluate(MEASURE)
    print("CLINICAL_IDENTITY_DOCTOR_EDIT " + json.dumps(doctor_identity), flush=True)
    if root := os.environ.get("SALUS_PHASE54_CLINICAL_REVIEW"):
        doctor.screenshot(path=Path(root) / "doctor-identita-compilazione.png", animations="disabled")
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
    # C10.1 B (was: complete.click answered directly). C05 e07b917: "Completa accesso" opens the confirmation dialog
    # "Completare l’accesso?"; the stale tab confirms there and the server answers 412.
    complete.click()
    run.action(stale, "/complete", lambda: button(stale.get_by_role("dialog", name="Completare l’accesso?"),
                                                  "Completa accesso").click(), 412)
    expect(stale.get_by_text("L’accesso è stato aggiornato in un’altra sessione.", exact=True)).to_be_visible()
    expect(complete).to_be_disabled()
    stale.reload()
    expect(stale.locator(".doctor-safety__state")).to_contain_text("ACCESSO COMPLETATO")
    expect(complete).to_have_count(0)
    print("DOCTOR_STALE_ETAG 412 and confirmed encounter on refresh", flush=True)


def nurse_flow(run, chromium):
    cfg = run.config
    reference = datetime.fromisoformat(cfg["reference"])
    reception = run.open("RECEPTION", fixed_time=reference)
    doctor = run.open("DOCTOR", fixed_time=reference)
    run.go(reception, "/app/reception/appointments/" + cfg["booked"])
    button(reception, "Registra check-in").click()
    confirm = acknowledge_identity(reception.get_by_role("dialog"))
    checked = run.action(reception, "/check-in", confirm.click, 200)
    eid = checked["encounter"]["public_id"]
    endpoint = "/encounters/" + eid
    doctor_path = "/app/doctor" + endpoint
    run.go(doctor, doctor_path)
    encounter = data(run.get(doctor, endpoint))
    panel = doctor.get_by_role("region", name="Attività infermieristiche")
    panel.get_by_label("Infermiere").select_option(cfg["nurse"])
    panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
    run.action(doctor, "/participants", lambda: button(panel, "Assegna attività").click(), 201)
    expect(panel).to_contain_text("Attività assegnata.")

    day = datetime.fromisoformat(encounter["appointment"]["starts_at"])
    signed = run.open("NURSE", fixed_time=day)
    touch = run.browser.new_context(timezone_id="Europe/Rome", has_touch=True, locale="it-IT",
                                    storage_state=signed.context.storage_state())
    run.open_contexts.append(touch)
    nurse = touch.new_page()
    nurse.set_default_timeout(5500)
    nurse.clock.set_fixed_time(day)
    path = "/app/nurse" + endpoint
    run.go(nurse, "/app/nurse/accesses")
    expect(nurse.locator(".nurse-pending")).to_contain_text("Da eseguire")
    run.action(doctor, "/start", lambda: button(doctor, "Avvia accesso").click(), 200)
    expect(doctor.locator(".doctor-safety__state")).to_contain_text("IN CORSO")
    if sys.argv[1] == "nurse-partial":
        run.go(nurse, path + "/observations")
        expect(nurse.locator("#nurse-systolic")).to_be_enabled()
        expect(nurse.locator("#nurse-diastolic")).to_be_disabled()
        nurse.locator("#nurse-systolic").fill("120")
        button(nurse, "Salva rilevazioni").click()
        expect(nurse.locator(".nurse-message")).to_contain_text("Un parametro non è disponibile")
        assert not any(row.get("value_numeric") is not None and Decimal(str(row["value_numeric"])) == 120
                       for row in data(run.get(nurse, f"/patients/{encounter['patient']['public_id']}/dossier"))["observations"])
        return
    fixtures = (
        ("nurse-oggi", "/app/nurse/today", ".nurse-pending .nurse-button"),
        ("nurse-accessi", "/app/nurse/accesses", ".nurse-pending .nurse-button"),
        ("nurse-attivita", "/app/nurse/activities", ".nurse-pending .nurse-button"),
        ("nurse-dettaglio", path, ".nurse-patient-banner"),
        ("nurse-parametri", path + "/observations", "#nurse-systolic"),
    )
    for surface, route, target in fixtures:
        run.go(nurse, route)
        expect(nurse.locator(target).first).to_be_visible()
        if "/encounters/" in route:
            expect(nurse.locator("#nurse-systolic")).to_be_enabled()
        for width, height in SIZES:
            nurse.set_viewport_size({"width": width, "height": height})
            layout = capture(nurse, surface, width, target)
            assert layout["document"] <= width + 1, (surface, width, layout)
    nurse.set_viewport_size({"width": 390, "height": 844})
    run.go(nurse, "/app/nurse/today")
    expect(nurse.locator(".nurse-pending")).to_contain_text("In corso")
    expect(nurse.locator(".nurse-completed")).to_contain_text("Nessun accesso completato")
    assert any(font.startswith("Manrope") for font in platform_fonts(nurse, ".nurse-heading h1"))
    assert any(font.startswith("Geist") for font in platform_fonts(nurse, ".nurse-pending .nurse-person strong"))
    activity = nurse.locator(".nurse-pending").get_by_role("button", name="Apri attività di Alba Esempio Venturi di Vallelunga")
    nurse.route("**/api/v2" + endpoint, lambda route: route.abort(), times=1)
    activity.press("Enter")
    expect(nurse.locator(".nurse-selection .service-error")).to_be_focused()
    button(nurse.locator(".nurse-selection"), "Riprova").click()
    expect(nurse.locator(".nurse-selection .nurse-detail")).to_be_focused()
    expect(nurse.locator(".nurse-selection .nurse-patient-banner")).to_contain_text("Alba Esempio Venturi di Vallelunga")
    run.go(nurse, path + "/observations")
    with zoom_context(chromium) as (context, worker):
        context.add_cookies(nurse.context.cookies())
        zoomed = context.pages[0]
        run.go(zoomed, path + "/observations")
        apply_zoom(worker, zoomed, 2)
        field = zoomed.get_by_role("spinbutton", name="Frequenza cardiaca", exact=True)
        expect(field).to_be_enabled()
        field.focus()
        expect(field).to_have_accessible_description("bpm")
        assert field.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return el === document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
                && document.documentElement.scrollWidth <= innerWidth + 1;
        }""")
        print("NURSE_ZOOM 200% with focused field, unit and reflow", flush=True)
    save = button(nurse, "Salva rilevazioni")
    expect(save).to_be_enabled()
    systolic = nurse.locator("#nurse-systolic")
    diastolic = nurse.locator("#nurse-diastolic")
    systolic.fill("120")
    save.click()
    feedback = nurse.get_by_text("Per registrare la pressione inserisci entrambi i valori, sistolica e diastolica.", exact=True)
    expect(feedback).to_be_visible()
    if root := os.environ.get("SALUS_CLINICAL_EVIDENCE"):
        nurse.screenshot(path=Path(root) / "nurse-errore-390.png", animations="disabled")
    expect(diastolic).to_have_attribute("aria-invalid", "true")
    expect(diastolic).to_have_accessible_description("mmHg Per registrare la pressione inserisci entrambi i valori, sistolica e diastolica.")
    nurse.get_by_role("link", name="Diastolica:", exact=False).click()
    expect(diastolic).to_be_focused()
    diastolic.fill("130")
    save.click()
    expect(systolic).to_have_attribute("aria-invalid", "true")
    expect(nurse.locator("#nurse-systolic-error")).to_contain_text("maggiore")
    systolic.fill("")
    diastolic.fill("")
    heart = nurse.get_by_role("spinbutton", name="Frequenza cardiaca", exact=True)
    expect(heart).to_have_accessible_description("bpm")
    heart.fill("351")
    save.click()
    expect(heart).to_have_attribute("aria-invalid", "true")
    expect(nurse.locator("#nurse-heart-error")).to_be_visible()
    nurse.set_viewport_size({"width": 390, "height": 460})
    nurse.get_by_role("link", name="Frequenza cardiaca:", exact=False).press("Enter")
    expect(heart).to_be_focused()
    expect(heart).to_be_in_viewport()
    nurse_identity = nurse.locator(".nurse-patient-banner .nurse-person strong").evaluate(MEASURE)
    print("CLINICAL_IDENTITY_NURSE_EDIT " + json.dumps(nurse_identity), flush=True)
    if root := os.environ.get("SALUS_PHASE54_CLINICAL_REVIEW"):
        nurse.screenshot(path=Path(root) / "nurse-identita-compilazione.png", animations="disabled")
    assert heart.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return el === document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    }""")
    nurse.set_viewport_size({"width": 390, "height": 844})
    heart.fill("")
    systolic.fill("120")
    save.click()
    expect(nurse.locator("#nurse-diastolic-error")).to_contain_text("sistolica e diastolica")
    expect(nurse.locator(".error-summary")).not_to_contain_text("servono entrambi i valori")
    expect(nurse.locator(".error-summary")).not_to_contain_text("inserisci entrambi i valori")
    fill_observation(nurse, "125")
    reset = button(nurse, "Annulla")
    reset.click()
    expect(nurse.locator("#nurse-extra-code")).to_have_value("")
    expect(nurse.locator("#nurse-extra-value")).to_be_disabled()
    expect(heart).to_have_value("")
    expect(nurse.locator(".error-summary")).to_have_count(0)
    heart.fill("81")
    nurse.set_viewport_size({"width": 390, "height": 844})
    save.tap()
    review = nurse.get_by_role("dialog", name="Controlla le rilevazioni")
    expect(review).to_contain_text("Alba Esempio Venturi di Vallelunga")
    expect(review).to_contain_text("81 bpm")
    expect(button(review, "Torna ai campi")).to_be_focused()
    if root := os.environ.get("SALUS_CLINICAL_EVIDENCE"):
        nurse.screenshot(path=Path(root) / "nurse-revisione-390.png", animations="disabled")
    check_axe(nurse, "nurse-review-390")
    nurse.keyboard.press("Escape")
    expect(save).to_be_focused()
    expect(heart).to_have_value("81")
    save.tap()
    obs_endpoint = endpoint + "/observations"
    saved = run.action(nurse, obs_endpoint, lambda: button(review, "Conferma registrazione").tap(), 201)
    expect(nurse.locator(".nurse-message")).to_contain_text("rilevazione salvata")
    nurse.reload()
    expect(nurse.locator(".nurse-recent")).to_contain_text(re.compile(r"81(?:\.0+)? bpm"))
    patient_id = encounter["patient"]["public_id"]
    dossier = f"/patients/{patient_id}/dossier"
    run.go(doctor, doctor_path + "/observations")
    expect(doctor.locator(".doctor-table").get_by_role("cell", name="81", exact=False)).to_be_visible()
    assert any(row["public_id"] == saved["public_id"] for row in data(run.get(doctor, dossier))["observations"])

    fill_observation(nurse, "127")
    upstream = []
    def lose_response(route):
        upstream.append(route.fetch().status)
        route.abort("internetdisconnected")
    nurse.route("**/api/v2" + obs_endpoint, lose_response, times=1)
    save.tap()
    button(review, "Conferma registrazione").tap()
    expect(nurse.locator(".nurse-message")).to_contain_text("Esito non confermato")
    expect(save).to_be_disabled()
    assert upstream == [201]
    button(nurse, "Rileggi le rilevazioni").click()
    expect(nurse.locator(".nurse-recent")).to_contain_text("127")
    assert sum(row.get("value_numeric") is not None and Decimal(str(row["value_numeric"])) == 127
               for row in data(run.get(doctor, dossier))["observations"]) == 1

    for account, role in (("MANAGED", "NURSE"), ("NURSE_SITE_B", "NURSE"), ("FOREIGN_DOCTOR", "DOCTOR")):
        other = run.open(account, role=role, fixed_time=reference)
        assert run.get(other, endpoint).status == 404
    run.go(doctor, doctor_path)
    button(panel, "Termina attività").click()
    revoke = doctor.get_by_role("dialog")
    with doctor.expect_response(lambda response: urlsplit(response.url).path.endswith("/end")) as ended:
        button(revoke, "Termina attività").click()
    assert ended.value.status == 200 and ended.value.request.headers["if-match"]
    fill_observation(nurse, "128")
    save.tap()
    # C10.1 B (was: the confirmation posted at once and the UI said "Registrazione rifiutata"). C06 cf0673f, ADR-049 Rev2:
    # the reading 127 above was saved with a lost answer; once the participation has ended, the outcome of that earlier
    # operation can no longer be checked with the nurse's current permissions ("not-reconcilable"), so the new reading is
    # held until the nurse states that the history was checked; nothing is sent before that choice. Then the server
    # refuses the write (404, participation ended) and the UI gives the C06 text for a 404.
    held = []
    watch = lambda request: held.append(request.url) if request.method == "POST" and request.url.endswith(obs_endpoint) else None
    nurse.on("request", watch)
    with nurse.expect_response(lambda r: "/api/v2/operations" in r.url and r.request.method == "GET") as checked:
        button(review, "Conferma registrazione").tap()
    assert checked.value.status == 200
    expect(nurse.locator(".nurse-message")).to_contain_text(
        "L’esito di un invio precedente non è più verificabile con le tue autorizzazioni attuali")
    nurse.remove_listener("request", watch)
    assert held == [], held
    button(nurse, "Ho controllato lo storico").tap()
    run.action(nurse, obs_endpoint, lambda: button(review, "Conferma registrazione").tap(), 404)
    expect(nurse.locator(".nurse-message")).to_contain_text("L’accesso non è più disponibile per la tua assegnazione.")
    assert run.get(nurse, endpoint).status == 404
    nurse.reload()
    expect(save).to_have_count(0)
    auditor = run.open("AUDITOR", fixed_time=reference)
    for target, events in ((cfg["booked"], {"PATIENT_CHECKED_IN"}), (eid, {
        "ENCOUNTER_STARTED", "ENCOUNTER_PARTICIPANT_ASSIGNED", "ENCOUNTER_PARTICIPANT_ENDED",
    }), (saved["public_id"], {"OBSERVATION_CREATED"})):
        audit = run.get(auditor, "/audit-events", params={"target_public_id": target})
        assert audit.ok and events <= {entry["event_code"] for entry in audit.json()["items"]}
    print("CLINICAL_PASS check-in, assignment, observation, lost response 201/one row, revoke 404, site/organization and audit", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        {"doctor": doctor_flow, "nurse": nurse_flow, "nurse-partial": nurse_flow}[sys.argv[1]](
            Rehearsal(browser, json.load(sys.stdin)), playwright.chromium)
