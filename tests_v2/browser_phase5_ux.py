"""Chromium measurements against the actual application and synthetic QA API."""

import json
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, acknowledge_identity, button


def clipped(page):
    return page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")


def typography(rehearsal):
    page = rehearsal.open("PATIENT", 390)
    expect(page.locator(".patient-visit-card")).to_be_visible()
    page.evaluate("document.fonts.ready")
    cdp = page.context.new_cdp_session(page)
    cdp.send("DOM.enable")
    cdp.send("CSS.enable")
    document = cdp.send("DOM.getDocument")["root"]["nodeId"]
    for selector, family in ((".patient-home h1", "Manrope"), (".patient-home-visit__facts time", "Geist")):
        node = cdp.send("DOM.querySelector", {"nodeId": document, "selector": selector})["nodeId"]
        fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
        print(f"{selector}: {fonts}")
        assert any(font["isCustomFont"] and family in font["familyName"] for font in fonts), fonts
        page.locator(selector).first.evaluate("""(element, family) => {
            const probe = document.createElement('span');
            probe.id = 'font-probe'; probe.style.fontFamily = family;
            probe.textContent = 'àèéìòùÀÈ';
            element.append(probe);
        }""", family)
        page.evaluate("document.fonts.ready")
        probe = cdp.send("DOM.querySelector", {"nodeId":document,"selector":"#font-probe"})["nodeId"]
        glyphs=cdp.send("CSS.getPlatformFontsForNode", {"nodeId":probe})["fonts"]
        assert sum(item["glyphCount"] for item in glyphs if item["isCustomFont"] and family in item["familyName"])==8, glyphs
        print(f"{family}: all eight Italian accented glyphs render through the downloaded font")
        page.locator("#font-probe").evaluate("e => e.remove()")


def shell(rehearsal):
    page = rehearsal.open("PATIENT", 390)
    nav = page.get_by_role("navigation", name="Portale Paziente")
    assert nav.get_by_role("link").all_text_contents() == ["Home", "Appuntamenti", "Referti", "Profilo"]
    for width, height in [(320, 720), (390, 844), (768, 1024), (1440, 900)]:
        page.set_viewport_size({"width":width,"height":height})
        assert not clipped(page)
        expect(nav.locator('[aria-current="page"]')).to_have_text("Home")
        if width < 768:
            rect = nav.bounding_box()
            assert rect and rect["height"] <= 74, (width, rect)
            for link in nav.get_by_role("link").all():
                target = link.bounding_box()
                assert target and target["height"] >= 44 and target["width"] >= 44
    page.set_viewport_size({"width":320,"height":720})
    nav.get_by_role("link",name="Referti").press("Enter")
    expect(nav.locator('[aria-current="page"]')).to_have_text("Referti")
    page.go_back()
    expect(nav.locator('[aria-current="page"]')).to_have_text("Home")


def patient(rehearsal):
    page = rehearsal.open("PATIENT", 390)
    cfg = rehearsal.config
    expect(page.get_by_role("link",name="Cerca e prenota una visita",exact=True)).to_be_visible()
    page.get_by_role("link",name="Cerca e prenota una visita",exact=True).click()
    search = page.get_by_role("searchbox",name="Cerca una prestazione")
    expect(search).to_be_focused()
    page.evaluate("""() => {
      Object.defineProperty(visualViewport, 'height', {value: innerHeight - 225, configurable: true});
      visualViewport.dispatchEvent(new Event('resize'));
    }""")
    expect(page.locator(".patient-nav")).to_be_hidden()
    assert page.locator("[data-mobile-actions]").first.evaluate("el => getComputedStyle(el).position")=="static"
    page.evaluate("""() => { delete visualViewport.height; visualViewport.dispatchEvent(new Event('resize')); }""")
    expect(page.locator(".patient-nav")).to_be_visible()
    print("Virtual keyboard: simulated visual viewport shrink and recovery")
    search.fill("dimostrativa")
    page.locator(".patient-service-choice").first.press("Enter")
    expect(page.get_by_role("button",name="Cambia prestazione",exact=True)).to_be_visible()
    expect(search).to_be_hidden()
    page.locator("#booking-location").select_option(cfg["site"])
    page.locator("#booking-date").fill(cfg["available"])
    button(page,"Mostra disponibilità").click()
    page.locator(".patient-slot-row").first.click()
    button(page,"Indietro").click()
    expect(page.locator("#booking-date")).to_have_value(cfg["available"])
    page.locator(".patient-slot-row").first.click()
    appointment = rehearsal.action(page,"/api/v2/appointments",lambda: button(page,"Conferma prenotazione").click(),201)
    expect(page.get_by_text("Prenotazione confermata",exact=True)).to_be_visible()
    page.get_by_role("link",name="Vedi appuntamento",exact=True).click()
    page.reload()
    assert rehearsal.get(page,"/appointments/"+appointment["public_id"]).json()["data"]["status"]=="BOOKED"


def reception(rehearsal):
    page = rehearsal.open("RECEPTION", 390)
    cfg = rehearsal.config
    rehearsal.go(page,"/app/reception/appointments/"+cfg["booked"])
    checkin=button(page,"Registra check-in")
    expect(checkin).to_be_visible()
    for width, height in [(320, 720), (390, 844), (768, 1024), (1440, 900)]:
        page.set_viewport_size({"width":width,"height":height})
        rect=checkin.bounding_box()
        assert rect and rect["y"]+rect["height"]<=height, (width, rect)
        assert not clipped(page)
    page.set_viewport_size({"width":390,"height":844})
    checkin.press("Enter")
    dialog=page.get_by_role("dialog")
    # C10.1 B (was: "Verifica l’identità"). C03 8e59ee0 / C03-F16: identity comparison text plus an explicit check.
    expect(dialog).to_contain_text("Confronta nome, cognome e data di nascita con un documento d’identità del paziente prima di confermare.")
    expect(dialog.get_by_label("Ho verificato l’identità del paziente con un documento")).not_to_be_checked()
    page.keyboard.press("Escape")
    expect(checkin).to_be_focused()
    checkin.click()
    confirm = acknowledge_identity(dialog)
    rehearsal.action(page,"/check-in",confirm.click,200)
    expect(page.get_by_text("Check-in registrato",exact=True).first).to_be_visible()
    expect(page.locator(".reception-checkin-success")).to_be_focused()
    page.reload()
    expect(page.get_by_text("Note amministrative",exact=True)).to_be_visible()
    current=rehearsal.get(page,"/appointments/"+cfg["booked"]).json()["data"]
    assert current["status"]=="CHECKED_IN"
    day = page.evaluate("date=>new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome'}).format(new Date(date))",current["starts_at"])
    page.locator(".reception-back-link").click()
    expect(page.locator("#agenda-date")).to_have_value(day)
    page.reload()
    expect(page.locator("#agenda-date")).to_have_value(day)
    expect(page.locator(f'a[href^="/app/reception/appointments/{cfg["booked"]}"]').first).to_be_visible()
    outside=rehearsal.open("SITE_B_RECEPTION")
    assert rehearsal.get(outside,"/appointments/"+cfg["booked"]).status==404
    unauthorized=rehearsal.open("OTHER_PATIENT")
    assert rehearsal.get(unauthorized,"/appointments/"+cfg["booked"]).status==404


with sync_playwright() as playwright, playwright.chromium.launch() as browser:
    test = Rehearsal(browser, json.load(sys.stdin))
    {"fonts":typography,"shell":shell,"patient":patient,"reception":reception}[sys.argv[1]](test)
