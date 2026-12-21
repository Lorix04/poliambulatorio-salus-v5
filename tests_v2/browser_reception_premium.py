"""Reception screenshots and real browser/API assertions on synthetic fixtures."""

import base64
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, acknowledge_identity, button, data
from browser_patient_home_refinement import platform_fonts


SIZES = ((320, 720), (390, 844), (768, 1024), (1440, 900))
EVIDENCE = os.environ.get("SALUS_RECEPTION_EVIDENCE")
AXE = os.environ.get("SALUS_MOBILE_AXE")


def capture(page, label, width, selector):
    page.evaluate("document.fonts.ready")
    page.evaluate("scrollTo(0, 0)")
    page.mouse.move(1, 1)
    if EVIDENCE:
        root = Path(EVIDENCE)
        root.mkdir(parents=True, exist_ok=True)
        for mode, full in (("viewport", False), ("pagina", True)):
            page.screenshot(path=root / f"{label}-{width}-{mode}.png", full_page=full, animations="disabled")
    layout = page.locator(selector).first.evaluate("""el => {
        const box = el.getBoundingClientRect();
        return {top: Math.round(box.top), bottom: Math.round(box.bottom), viewport: innerHeight,
            overflow: document.documentElement.scrollWidth - innerWidth};
    }""")
    layout.update(label=label, width=width, fonts=platform_fonts(page, "main h1"))
    print("RECEPTION_LAYOUT " + json.dumps(layout), flush=True)
    return layout


def check_axe(page, label):
    if not AXE:
        return
    if not page.evaluate("Boolean(window.axe)"):
        page.add_script_tag(path=AXE)
    result = page.evaluate("""async () => {
        const data = await axe.run({runOnly: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']});
        return {violations:data.violations.map(rule => [rule.id, rule.nodes.map(node => node.target)]),
            incomplete:data.incomplete.map(rule => [rule.id, rule.nodes.map(node => node.target)])};
    }""")
    print(f"RECEPTION_AXE {label} " + json.dumps(result), flush=True)
    assert not result["violations"], result
    if result["incomplete"] and label.endswith("-1440"):
        assert all(rule == "color-contrast" for rule, _ in result["incomplete"]), result
        check_sidebar_contrast(page, label)


def check_sidebar_contrast(page, label):
    # Measure the decorated backdrop directly: capture it without the label ink.
    labels = page.locator("#staff-navigation .nav-link > span, .sidebar__help strong, .sidebar__help p")
    samples = labels.evaluate_all("""els => els.map(el => {
        const range = document.createRange();
        range.selectNodeContents(el);
        const r = range.getBoundingClientRect();
        const entry = {text:el.textContent, style:el.style.cssText,
            rgb:getComputedStyle(el).color.match(/[0-9]+/g).slice(0,3).map(Number),
            box:[Math.ceil(r.left), Math.ceil(r.top), Math.floor(r.right), Math.floor(r.bottom)]};
        el.style.setProperty('color','transparent','important');
        return entry;
    })""")
    try:
        uri = "data:image/png;base64," + base64.b64encode(page.screenshot(animations="disabled")).decode("ascii")
        ratios = page.evaluate("""async ({uri, samples}) => {
            const image = new Image();
            image.src = uri;
            await image.decode();
            const canvas = document.createElement('canvas');
            canvas.width = image.width;
            canvas.height = image.height;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(image, 0, 0);
            const luminance = channels => channels.reduce((total, value, i) => {
                const srgb = value / 255;
                const linear = srgb <= .04045 ? srgb / 12.92 : ((srgb + .055) / 1.055) ** 2.4;
                return total + linear * [.2126, .7152, .0722][i];
            }, 0);
            return samples.map(({text, rgb, box:[x,y,r,b]}) => {
                const fg = luminance(rgb);
                const colors = ctx.getImageData(x,y,r-x,b-y).data;
                let min = Infinity;
                for (let i=0; i<colors.length; i+=4) {
                    const bg = luminance([colors[i],colors[i+1],colors[i+2]]);
                    min = Math.min(min, (Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05));
                }
                return [text, Math.floor(min * 100) / 100];
            });
        }""", {"uri": uri, "samples": samples})
    finally:
        labels.evaluate_all("(els, samples) => els.forEach((el, i) => el.style.cssText = samples[i].style)", samples)
    print(f"RECEPTION_SIDEBAR_CONTRAST {label} " + json.dumps(ratios), flush=True)
    assert len(ratios) == 7 and all(ratio >= 4.5 for _, ratio in ratios), ratios


def workspace(run, cfg, reference):
    page = run.open("RECEPTION", 390, fixed_time=reference)
    endpoint = "/appointments/" + cfg["booked"]
    appointment = data(run.get(page, endpoint))
    day = date.fromisoformat(page.evaluate("""value => new Intl.DateTimeFormat('en-CA',
        {timeZone:'Europe/Rome'}).format(new Date(value))""", appointment["starts_at"]))
    agenda = f"/app/reception/agenda?data={day}"
    detail = "/app/reception" + endpoint
    detail_link = f'a[href="{detail}"]'
    measured = []
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        run.go(page, agenda)
        expect(page.locator(detail_link)).to_be_visible()
        measured.append(capture(page, "agenda", width, detail_link))
        assert page.locator('td[data-label="Ora"] strong').first.evaluate("""el => {
            const range = document.createRange();
            range.selectNodeContents(el);
            return range.getClientRects().length === 1;
        }""")
        check_axe(page, f"agenda-{width}")
        run.go(page, detail)
        expect(button(page, "Registra check-in")).to_be_visible()
        measured.append(capture(page, "dettaglio", width, ".reception-primary-action .button"))
        check_axe(page, f"dettaglio-{width}")

    page.set_viewport_size({"width": 390, "height": 844})
    run.go(page, f"/app/reception/agenda?data={day + timedelta(days=1)}")
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    capture(page, "agenda-vuota", 390, ".reception-agenda-results")
    run.go(page, agenda)
    row = page.locator(detail_link)
    expect(row).to_be_visible()
    search = page.get_by_role("searchbox", name="Cerca appuntamenti")
    expect(search).to_be_visible()
    search.fill("nessuna corrispondenza")
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    search.fill(" " + appointment["service_name"].upper() + " ")
    expect(row).to_be_visible()
    search.fill("")
    expect(row).to_contain_text("Check-in")
    assert all(item["bottom"] <= item["viewport"] for item in measured if item["width"] <= 390), measured
    assert all(item["overflow"] <= 1 and any(font.startswith("Manrope") for font in item["fonts"])
               for item in measured), measured
    assert any(name.startswith("Geist") for name in platform_fonts(page, ".reception-person__copy strong")), "Expected Geist on agenda"

    toggle = button(page, "Filtra appuntamenti")
    toggle.press("Enter")
    dialog = page.get_by_role("dialog", name="Filtri agenda")
    for label in ("Sede", "Professionista", "Prestazione", "Stato"):
        expect(dialog.get_by_label(label, exact=True)).to_be_visible()
    dialog.get_by_label("Sede", exact=True).select_option(cfg["site"])
    dialog.get_by_label("Stato", exact=True).select_option("CHECKED_IN")
    page.keyboard.press("Escape")
    expect(toggle).to_be_focused()
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    check_axe(page, "filtri-attivi-390")
    toggle.click()
    capture(page, "filtri", 390, ".reception-filter-sheet")
    check_axe(page, "filtri-dialog-390")
    button(dialog, "Azzera filtri").click()
    button(dialog, "Mostra appuntamenti").click()
    expect(row).to_be_visible()
    check_axe(page, "agenda-390")
    page.set_viewport_size({"width": 768, "height": 1024})
    toggle.click()
    expect(dialog.get_by_label("Sede", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(toggle).to_be_focused()
    page.set_viewport_size({"width": 1440, "height": 900})
    expect(page.get_by_role("form", name="Filtri agenda").get_by_label("Sede", exact=True)).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})

    def agenda_request(url):
        return urlsplit(url).path == "/api/v2/appointments/agenda"

    page.route(agenda_request, lambda route: route.abort())
    button(page, "Giorno successivo").click()
    retry = button(page, "Riprova")
    expect(retry).to_be_visible()
    expect(row).to_have_count(0)
    capture(page, "agenda-errore", 390, ".reception-agenda-results")
    page.unroute(agenda_request)
    retry.click()
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    button(page, "Giorno precedente").click()
    expect(row).to_be_visible()
    row.click()
    checkin = button(page, "Registra check-in")
    expect(checkin).to_be_visible()
    page.route("**/api/v2" + endpoint, lambda route: route.abort())
    page.reload()
    expect(button(page, "Riprova")).to_be_visible()
    expect(checkin).to_have_count(0)
    capture(page, "dettaglio-errore", 390, ".service-error")
    page.unroute("**/api/v2" + endpoint)
    button(page, "Riprova").click()
    expect(checkin).to_be_visible()
    check_axe(page, "dettaglio-390")
    expect(button(page, "Sposta appuntamento")).to_be_in_viewport()
    cancel = button(page, "Annulla appuntamento")
    expect(cancel).to_be_in_viewport()
    expect(cancel).to_have_css("color", "rgb(107, 23, 18)")
    expect(cancel).to_have_css("background-color", "rgb(255, 255, 255)")
    page.set_viewport_size({"width": 320, "height": 480})
    checkin.focus()
    page.keyboard.press("Tab")
    expect(button(page, "Sposta appuntamento")).to_be_focused()
    assert button(page, "Sposta appuntamento").evaluate("""el => {
        const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.x + r.width/2, r.y + r.height/2);
        return Boolean(hit && el.contains(hit) && el.matches(':focus-visible'));
    }""")
    page.set_viewport_size({"width": 390, "height": 844})
    checkin.press("Enter")
    confirm = page.get_by_role("dialog", name="Confermare il check-in?")
    # C10.1 B (was: "Verifica l’identità"). C03 8e59ee0 / C03-F16: identity comparison text plus an explicit check.
    expect(confirm).to_contain_text("Confronta nome, cognome e data di nascita con un documento d’identità del paziente prima di confermare.")
    expect(confirm.get_by_label("Ho verificato l’identità del paziente con un documento")).not_to_be_checked()
    capture(page, "conferma-checkin", 390, ".state-dialog")
    page.keyboard.press("Escape")
    expect(checkin).to_be_focused()
    checkin.click()
    run.action(page, "/check-in", acknowledge_identity(confirm).click, 200)
    expect(page.locator(".reception-checkin-success")).to_be_focused()
    page.reload()
    expect(page.get_by_text("Note amministrative", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Apri paziente")).to_be_visible()
    assert data(run.get(page, endpoint))["status"] == "CHECKED_IN"
    capture(page, "dettaglio-checkin", 390, ".reception-checkin-success")
    page.get_by_role("link", name="Agenda", exact=True).click()
    expect(page.locator("#agenda-date")).to_have_value(day.isoformat())
    expect(page.locator(detail_link)).to_contain_text("Apri")
    expect(page.get_by_role("link", name="Nuova prenotazione")).to_be_visible()
    for actor, role in (("SITE_B_RECEPTION", None), ("FOREIGN_RECEPTION", "RECEPTION")):
        other = run.open(actor, 390, role=role, fixed_time=reference)
        assert run.get(other, endpoint).status == 404
        run.go(other, agenda)
        expect(other.locator(detail_link)).to_have_count(0)
        if actor == "SITE_B_RECEPTION":
            expect(other.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
        else:
            expect(other.locator(".reception-table--agenda tbody tr").first).to_be_visible()
            expect(other.locator(detail_link)).to_have_count(0)
    patient = run.open("PATIENT", 390, fixed_time=reference)
    assert run.get(patient, "/appointments/agenda", params={"local_date": day.isoformat()}).status == 403
    print("Scope: other site, other organization and Patient denied on Reception projections")


def no_show(run, cfg, reference):
    page = run.open("RECEPTION", 390, fixed_time=reference)
    endpoint = "/appointments/" + cfg["booked"]
    run.go(page, "/app/reception" + endpoint)
    button(page, "Segna assente").click()
    dialog = page.get_by_role("dialog", name="Registrare l’assenza?")
    dialog.get_by_label("Motivo").fill("QA_NO_SHOW")
    result = run.action(page, "/no-show", lambda: button(dialog, "Segna assente").click(), 200)
    assert result["status"] == "NO_SHOW"
    page.reload()
    expect(page.locator(".reception-header-status")).to_contain_text("Assente")
    expect(button(page, "Registra check-in")).to_have_count(0)
    assert data(run.get(page, endpoint))["status"] == "NO_SHOW"


def dense_agenda(run, cfg, reference):
    page = run.open("RECEPTION", 390, fixed_time=reference)
    day = reference.date().isoformat()
    agenda = f"/app/reception/agenda?data={day}"
    entries = cfg["dense"]
    rows = page.locator(".reception-table--agenda tbody tr")
    footer = page.locator(".app-footer--staff")
    search = page.get_by_role("searchbox", name="Cerca appuntamenti")

    def endpoint(entry):
        return "/appointments/" + entry["id"]

    def row_link(entry, browser_page=page):
        return browser_page.locator(f'a[href="/app/reception{endpoint(entry)}"]')

    def shown(browser_page=page):
        return browser_page.locator('.reception-table--agenda td[data-label="Azioni"] a').evaluate_all(
            "links => links.map(link => link.pathname.split('/').at(-1))")

    expected = [entry["id"] for entry in entries]
    upcoming = next(entry for entry in entries if datetime.fromisoformat(entry["starts_at"]) >= reference)
    jump = button(page, "Prossimo · 12:30")
    metrics = []
    unreadable_widths = []
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        run.go(page, agenda)
        expect(rows).to_have_count(len(entries))
        assert shown() == expected, "All records must be ordered and displayed once"
        layout = capture(page, "agenda-affollata", width, '.reception-table--agenda td[data-label="Azioni"] a')
        target = row_link(upcoming)
        metrics.append((width, layout["overflow"],
                        round(target.bounding_box()["y"]), round(footer.bounding_box()["height"])))
        if not rows.evaluate_all("""items => items.every(row => {
            const name = row.querySelector('.reception-person__copy strong');
            const time = row.querySelector('[data-label="Ora"] strong');
            const range = document.createRange();
            range.selectNodeContents(name);
            const bounds = name.getBoundingClientRect();
            const unclipped = [...range.getClientRects()].every(r => r.left >= bounds.left - 1
                && r.right <= bounds.right + 1 && r.bottom <= bounds.bottom + 1);
            range.selectNodeContents(time);
            return unclipped && range.getClientRects().length === 1;
        })"""):
            unreadable_widths.append(width)
    print("DENSE_METRICS width,overflow,next-y,footer-height " + json.dumps(metrics), flush=True)

    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        run.go(page, agenda)
        expect(rows).to_have_count(len(entries))
        expect(page.locator('label[for="agenda-search"]')).to_have_text("Cerca appuntamenti")
        expect(page.locator('label[for="agenda-search"]')).to_be_visible()
        expect(search).to_have_attribute("placeholder", "Nome o visita")
        expect(search).to_have_accessible_description("Solo gli appuntamenti autorizzati della giornata.")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        expect(jump).to_be_in_viewport()
        jump.press("Enter")
        target = row_link(upcoming)
        expect(target).to_be_focused()
        expect(target).to_be_in_viewport()
        print(f"DENSE_JUMP {width} target-y={round(target.bounding_box()['y'])}", flush=True)
        assert target.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
                && el.matches(':focus-visible');
        }"""), f"Focused appointment is covered at {width}px"
        row_link(entries[-1]).scroll_into_view_if_needed()
        expect(row_link(entries[-1])).to_be_in_viewport()
        expect(footer).to_contain_text("Tutti i diritti riservati")
        # C11-QA phase 3 (owner mandate): the footer text that led to no page is removed.
        expect(footer.get_by_text("Informazioni su accessibilità e assistenza")).to_have_count(0)
        if width <= 768:
            assert footer.bounding_box()["height"] <= 64
            menu = button(page, "Apri navigazione")
            menu.press("Enter")
            drawer = page.get_by_role("dialog", name="Navigazione")
            expect(drawer.get_by_role("link", name="Agenda", exact=True)).to_have_attribute("aria-current", "page")
            expect(drawer.get_by_role("link", name="Pazienti", exact=True)).to_be_visible()
            expect(drawer.get_by_role("link", name="Prenotazioni", exact=True)).to_be_visible()
            page.keyboard.press("Escape")
            expect(menu).to_be_focused()
        expect(page.get_by_role("link", name="Nuova prenotazione", exact=True)).to_be_visible()
        page.evaluate("scrollTo(0, 0)")
        check_axe(page, f"agenda-affollata-{width}")
    assert not unreadable_widths, f"Name or time clipped at {unreadable_widths}px"

    page.set_viewport_size({"width": 390, "height": 844})
    button(page, "Apri navigazione").click()
    page.get_by_role("dialog", name="Navigazione").get_by_role("link", name="Pazienti", exact=True).click()
    expect(page).to_have_url(run.origin + "/app/reception/patients")
    button(page, "Apri navigazione").press("Enter")
    page.get_by_role("dialog", name="Navigazione").get_by_role("link", name="Agenda", exact=True).press("Enter")
    expect(rows).to_have_count(len(entries))
    page.get_by_role("link", name="Nuova prenotazione", exact=True).click()
    expect(page).to_have_url(run.origin + "/app/reception/book")
    page.go_back()
    expect(rows).to_have_count(len(entries))

    toggle = button(page, "Filtra appuntamenti")
    toggle.click()
    dialog = page.get_by_role("dialog", name="Filtri agenda")
    dialog.get_by_label("Sede", exact=True).select_option(cfg["site"])
    dialog.get_by_label("Stato", exact=True).select_option("BOOKED")
    dialog.get_by_label("Prestazione", exact=True).select_option(cfg["service"])
    button(dialog, "Mostra appuntamenti").click()
    expect(toggle).to_be_focused()
    local_booked = [entry["id"] for entry in entries if entry["site"] == "site" and entry["status"] == "BOOKED"]
    assert shown() == local_booked
    search.fill("  vallèverde 26  ")
    assert shown() == [entries[-1]["id"]]
    search.fill("Valleverde 25")
    expect(page.get_by_role("heading", name="Nessun appuntamento")).to_be_visible()
    expect(jump).to_have_count(0)
    search.fill("")
    assert shown() == local_booked
    toggle.click()
    button(dialog, "Azzera filtri").click()
    button(dialog, "Mostra appuntamenti").click()
    assert shown() == expected

    upcoming_response = run.get(page, endpoint(upcoming))
    assert upcoming_response.ok
    for actor, expected_scope in (
        ("SITE_B_RECEPTION", {entry["id"] for entry in entries if entry["site"] == "alternate"}),
        ("FOREIGN_RECEPTION", set()),
    ):
        other = run.open(actor, 390, role="RECEPTION", fixed_time=reference)
        run.go(other, agenda)
        expect(other.get_by_role("heading", name="Appuntamenti della giornata")).to_be_visible()
        assert set(shown(other)) & set(expected) == expected_scope
        assert run.get(other, endpoint(upcoming)).status == 404
        assert run.post(other, endpoint(upcoming) + "/check-in", etag=upcoming_response.headers["etag"]).status == 404
        expect(row_link(upcoming, other)).to_have_count(0)
    patient = run.open("PATIENT", 390, fixed_time=reference)
    assert run.get(patient, "/appointments/agenda", params={"local_date": day}).status == 403

    row_link(entries[0]).click()
    expect(page.get_by_role("heading", name="Dettaglio appuntamento")).to_be_visible()
    expect(button(page, "Registra check-in")).to_have_count(0)
    expect(button(page, "Sposta appuntamento")).to_have_count(0)
    finished = run.get(page, endpoint(entries[0]))
    assert run.post(page, endpoint(entries[0]) + "/check-in", etag=finished.headers["etag"]).status == 409
    run.go(page, agenda)
    row_link(upcoming).click()
    button(page, "Registra check-in").click()
    confirm = page.get_by_role("dialog", name="Confermare il check-in?")
    run.action(page, "/check-in", acknowledge_identity(confirm).click, 200)
    page.reload()
    expect(page.locator(".reception-checkin-success")).to_be_visible()
    assert data(run.get(page, endpoint(upcoming)))["status"] == "CHECKED_IN"
    run.go(page, agenda)
    expect(row_link(upcoming)).to_have_text("Apri")

    moved = entries[11]
    row_link(moved).click()
    button(page, "Sposta appuntamento").click()
    page.locator("#reschedule-date").fill(cfg["available"])
    button(page, "Cerca nuovi orari").click()
    page.locator(".slot-button").first.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Motivo").fill("QA_RESCHEDULE")
    run.action(page, "/reschedule", lambda: button(dialog, "Sposta appuntamento").click(), 200)
    page.reload()
    assert data(run.get(page, endpoint(moved)))["starts_at"][:10] == cfg["available"]
    run.go(page, agenda)
    expect(rows).to_have_count(len(entries) - 1)
    expect(row_link(moved)).to_have_count(0)

    cancelled = entries[13]
    row_link(cancelled).click()
    button(page, "Annulla appuntamento").click()
    dialog.get_by_label("Motivo").fill("QA_CANCEL")
    run.action(page, "/cancel", lambda: button(dialog, "Annulla appuntamento").click(), 200)
    page.reload()
    expect(page.locator(".reception-header-status")).to_contain_text("Annullata")
    assert data(run.get(page, endpoint(cancelled)))["status"] == "CANCELLED"
    run.go(page, agenda)
    expect(row_link(cancelled)).to_have_text("Apri")
    print("DENSE_SCOPE and DENSE_TRANSITIONS confirmed: response, refresh and agenda")


if __name__ == "__main__":
    cfg = json.load(sys.stdin)
    reference = datetime.fromisoformat(cfg["reference"])
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        action = {"workspace": workspace, "no-show": no_show, "dense": dense_agenda}[sys.argv[1]]
        action(Rehearsal(browser, cfg), cfg, reference)
