"""Patient Home checks through Chromium, FastAPI and disposable PostgreSQL."""

from datetime import datetime
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, data


SIZES = ((320, 720), (390, 844), (768, 1024))
CTA = "Cerca e prenota una visita"
NAV = ("Home", "Appuntamenti", "Referti", "Profilo")
EVIDENCE = os.environ.get("SALUS_HOME_EVIDENCE")
AXE = os.environ.get("SALUS_MOBILE_AXE")


def platform_fonts(page, selector):
    client = page.context.new_cdp_session(page)
    try:
        client.send("DOM.enable")
        client.send("CSS.enable")
        root = client.send("DOM.getDocument")["root"]["nodeId"]
        node = client.send("DOM.querySelector", {"nodeId": root, "selector": selector})["nodeId"]
        return [font["familyName"] for font in client.send(
            "CSS.getPlatformFontsForNode", {"nodeId": node}
        )["fonts"] if font["isCustomFont"] and font["glyphCount"]]
    finally:
        client.detach()


def axe_results(page):
    if not page.evaluate("Boolean(window.axe)"):
        page.add_script_tag(path=AXE)
    return page.evaluate("""async () => {
        const result = await axe.run({runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]});
        const issues = rows => rows.map(row => [row.id, row.nodes.map(node => node.target)]);
        return {violations: issues(result.violations), incomplete: issues(result.incomplete)};
    }""")


def capture_home(page, state, width):
    page.evaluate("document.fonts.ready")
    page.evaluate("scrollTo(0, 0)")
    page.mouse.move(1, 1)
    if EVIDENCE:
        folder = Path(EVIDENCE)
        folder.mkdir(parents=True, exist_ok=True)
        for full, label in ((False, "viewport"), (True, "pagina")):
            page.screenshot(path=folder / f"{state}-{width}-{label}.png", full_page=full, animations="disabled")
    metrics = page.evaluate("""() => {
        const style = selector => getComputedStyle(document.querySelector(selector));
        const cta = document.querySelector('main a[href="/app/patient/book"]').getBoundingClientRect();
        const nav = document.querySelector('.patient-nav').getBoundingClientRect();
        const kicker = document.querySelector('.patient-home-visit__label');
        const ctaStyle = style('.patient-book-cta');
        const activeIcon = style('.patient-nav [aria-current=page] > .icon');
        const luminance = color => color.match(/[\\d.]+/g).slice(0, 3).map(value => {
            const channel = Number(value) / 255;
            return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
        }).reduce((sum, channel, index) => sum + channel * [0.2126, 0.7152, 0.0722][index], 0);
        const contrast = (foreground, background) => {
            const [light, dark] = [luminance(foreground), luminance(background)].sort((a, b) => b - a);
            return Number(((light + 0.05) / (dark + 0.05)).toFixed(2));
        };
        const range = document.createRange();
        if (kicker) range.selectNodeContents(kicker);
        return {overflow: document.documentElement.scrollWidth - innerWidth,
            pageHeight: document.documentElement.scrollHeight, ctaTop: Math.round(cta.top),
            ctaHeight: Math.round(cta.height), navTop: Math.round(nav.top),
            ctaAboveNav: cta.bottom <= nav.top,
            ctaContrast: contrast(ctaStyle.color, ctaStyle.backgroundColor),
            ctaChevron: style('.patient-book-cta > .icon:last-child').display !== 'none',
            headerHeight: document.querySelector('.patient-header').getBoundingClientRect().height,
            headingWeight: Number(style('.patient-home h1').fontWeight),
            titleWeight: Number(style('.patient-home h2').fontWeight),
            dateWeight: kicker ? Number(style('.patient-home-visit__facts time').fontWeight) : null,
            reportWeight: Number(style('.patient-home-recent__copy strong').fontWeight),
            actionWeight: Number(style('.patient-book-cta').fontWeight),
            kickerLines: kicker ? range.getClientRects().length : 0,
            activeTab: style('.patient-nav [aria-current=page]').backgroundColor,
            activeIcon: activeIcon.backgroundColor,
            activeIconContrast: contrast(activeIcon.color, activeIcon.backgroundColor === 'rgba(0, 0, 0, 0)'
                ? style('.patient-nav [aria-current=page]').backgroundColor : activeIcon.backgroundColor)};
    }""")
    metrics.update(state=state, width=width, headingFonts=platform_fonts(page, ".patient-home h1"),
                   actionFonts=platform_fonts(page, 'main a[href="/app/patient/book"]'))
    if AXE:
        metrics["axe"] = axe_results(page)
    print("HOME_METRICS " + json.dumps(metrics), flush=True)
    return metrics


def check_target(control):
    assert control.evaluate("""el => {
        const r = el.getBoundingClientRect();
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return r.width >= 44 && r.height >= 44 && !!hit && (el === hit || el.contains(hit));
    }"""), control.aria_snapshot()


def verify_compact_home(page):
    page.set_viewport_size({"width": 320, "height": 480})
    title = page.locator(".patient-home-visit__header h2")
    original = title.text_content()
    title.evaluate("""el => { el.textContent =
        'Valutazione specialistica di prevenzione cardiovascolare con controllo ambulatoriale'; }""")
    try:
        assert title.evaluate("""el => {
            const title = el.getBoundingClientRect();
            const badge = el.parentElement.querySelector('.badge').getBoundingClientRect();
            return title.top >= badge.bottom && el.scrollWidth <= el.clientWidth + 1;
        }""")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    finally:
        title.evaluate("(el, text) => { el.textContent = text; }", original)

    shell = page.locator(".patient-shell")
    nav = page.get_by_role("navigation", name="Portale Paziente")
    before = nav.bounding_box()
    shell.evaluate("el => el.style.setProperty('--premium-safe-bottom', '24px')")
    try:
        current = nav.bounding_box()
        assert round(current["height"] - before["height"]) == 24
        assert round(current["y"] + current["height"]) == 480
        tab = nav.get_by_role("link", name="Home", exact=True)
        assert round(tab.bounding_box()["y"] + tab.bounding_box()["height"]) <= 456
        check_target(tab)
        tab.focus()
        page.keyboard.press("Tab")
        next_tab = nav.get_by_role("link", name="Appuntamenti", exact=True)
        expect(next_tab).to_be_focused()
        assert next_tab.evaluate("""el => {
            const style = getComputedStyle(el);
            return el.matches(':focus-visible') && style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 2;
        }""")
        report = page.locator(".patient-home-recent__link")
        report.scroll_into_view_if_needed()
        check_target(report)
        if EVIDENCE:
            page.screenshot(path=Path(EVIDENCE) / "focus-safe-area-320-viewport.png", animations="disabled")
    finally:
        shell.evaluate("el => el.style.removeProperty('--premium-safe-bottom')")
    print("320px: long title and simulated 24px bottom inset preserve access to navigation and report")


def verify_previous_destinations(run, page, cfg):
    """Exercise the routes formerly linked or duplicated by Home widgets."""
    nav = page.get_by_role("navigation", name="Portale Paziente")
    detail = page.locator('main a[href="/app/patient/appointments/' + cfg["booked"] + '"]').first
    disclosure = page.locator("summary").filter(has_text="Gestisci appuntamento")
    if disclosure.count() and not detail.is_visible():
        disclosure.click()
    detail.click()
    expect(page.get_by_role("heading", name="Dettagli appuntamento")).to_be_visible()
    move = page.get_by_role("button", name="Sposta appuntamento", exact=True)
    expect(move).to_be_enabled()
    move.click()
    # C11: «Sposta» opens the change sheet; its heading takes the focus (was: the inline date field); Escape returns to «Sposta»
    sheet = page.get_by_role("dialog", name="Scegli il giorno")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("heading", name="Scegli il giorno")).to_be_focused()
    page.keyboard.press("Escape")
    expect(move).to_be_focused()
    cancel = page.get_by_role("button", name="Annulla appuntamento", exact=True)
    expect(cancel).to_be_enabled()
    cancel.click()
    expect(page.get_by_role("dialog", name="Annullare la visita?")).to_be_visible()
    page.keyboard.press("Escape")
    expect(cancel).to_be_focused()
    assert data(run.get(page, "/appointments/" + cfg["booked"]))["status"] == "BOOKED"

    nav.get_by_role("link", name="Referti", exact=True).click()
    expect(page.get_by_role("heading", name="Referti", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Apri", exact=True).first).to_be_visible()
    nav.get_by_role("link", name="Profilo", exact=True).click()
    expect(page.get_by_role("heading", name="Dati personali")).to_be_visible()
    expect(page.get_by_label("E-mail")).to_be_visible()
    page.get_by_role("link", name="Vai alla Privacy").click()
    expect(page.get_by_role("heading", name="Privacy", exact=True)).to_be_visible()
    expect(nav.locator('[aria-current="page"]')).to_have_text("Profilo")
    # SPA navigation sets focus on the next animation frame.
    expect(page.locator("main")).to_be_focused()
    nav.get_by_role("link", name="Appuntamenti").press("Enter")
    expect(nav.locator('[aria-current="page"]')).to_have_text("Appuntamenti")
    page.go_back()
    expect(nav.locator('[aria-current="page"]')).to_have_text("Profilo")
    assert run.get(page, "/reports/" + cfg["foreign_report"]).status == 404
    nav.get_by_role("link", name="Home", exact=True).click()
    expect(page.locator(".patient-visit-card")).to_be_visible()
    print("Destinations verified: appointment detail, move, cancel dialog, reports, profile, privacy, back and tenant denial")


def verify_notification_layout(page):
    notifications = page.get_by_role("button", name="Apri notifiche, 1 da leggere", exact=True)
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        notifications.press("Enter")
        inbox = page.get_by_role("dialog", name="Notifiche")
        expect(inbox.get_by_text("Referto demo disponibile", exact=True)).to_be_visible()
        close = inbox.get_by_role("button", name="Chiudi notifiche")
        check_target(close)
        assert inbox.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert any(name.startswith("Manrope") for name in platform_fonts(page, ".notification-drawer h2"))
        if AXE:
            results = axe_results(page)
            print(f"DRAWER_AXE {width} {json.dumps(results)}", flush=True)
            assert not results["violations"] and not results["incomplete"], results
        if EVIDENCE:
            page.screenshot(path=Path(EVIDENCE) / f"notifiche-{width}-viewport.png", animations="disabled")
        close.press("Escape")
        expect(inbox).to_have_count(0)
        expect(notifications).to_be_focused()


def assert_refinement(run, page, empty, measured):
    for row in measured:
        assert row["overflow"] <= 1 and row["ctaAboveNav"], row
        assert any(name.startswith("Manrope") for name in row["headingFonts"]), row
        assert any(name.startswith("Geist") for name in row["actionFonts"]), row
        if AXE:
            assert not row["axe"]["violations"] and not row["axe"]["incomplete"], row
        # C11-QA D-QA-10: REGOLE_DESIGN §2 «Titoli: Manrope 700» for every page title (was 650 from 0061ebb, before REGOLE).
        assert row["headingWeight"] == 700 and row["reportWeight"] == 550, row
        # C11: one Patient navigation - the current item is the tinted pill itself (was: a pill behind the Home icon only)
        assert row["activeTab"] == "rgb(232, 244, 241)" and row["activeIcon"] == "rgba(0, 0, 0, 0)", row
        assert row["ctaContrast"] >= 4.5 and row["activeIconContrast"] >= 3 and row["ctaChevron"], row
        assert row["headerHeight"] <= 60, row
        if row["state"] == "con-appuntamento":
            assert row["kickerLines"] == 1 and row["dateWeight"] == 550, row

    for width, height in SIZES:
        for screen in (page, empty):
            screen.set_viewport_size({"width": width, "height": height})
            nav = screen.get_by_role("navigation", name="Portale Paziente")
            assert nav.get_by_role("link").all_text_contents() == list(NAV)
            expect(nav.locator('[aria-current="page"]')).to_have_text("Home")
            assert nav.evaluate("el => getComputedStyle(el).position") == "fixed"
            screen.evaluate("scrollTo(0,0)")
            for tab in nav.get_by_role("link").all():
                check_target(tab)
            check_target(screen.get_by_role("button", name="Apri notifiche"))
            check_target(screen.locator(".account-menu__button"))
            cta = screen.get_by_role("link", name=CTA, exact=True)
            expect(cta).to_have_count(1)
            check_target(cta)
            expect(screen.locator('main a[href="/app/patient/profile"], main a[href="/app/patient/reports"]')).to_have_count(0)

    verify_compact_home(page)
    verify_notification_layout(page)
    page.set_viewport_size({"width": 320, "height": 480})
    cta = page.get_by_role("link", name=CTA, exact=True)
    cta.focus()
    page.keyboard.press("Tab")
    report = page.locator('main a[href^="/app/patient/reports/"]')
    expect(report).to_be_focused()
    check_target(report)
    assert page.evaluate("scrollY > 0")
    page.keyboard.press("Shift+Tab")
    expect(cta).to_be_focused()
    check_target(cta)
    print("Scroll and focus: both actions reachable above the persistent bar at 320 × 480")

    page.set_viewport_size({"width": 390, "height": 844})
    notifications = page.get_by_role("button", name="Apri notifiche")
    notifications.press("Enter")
    inbox = page.get_by_role("dialog", name="Notifiche")
    expect(inbox.get_by_text("Referto demo disponibile", exact=True)).to_be_visible()
    expect(inbox.get_by_text("È disponibile un referto sintetico.", exact=True)).to_be_visible()
    item = run.get(page, "/notifications").json()["items"][0]
    assert item["state"] == "UNREAD"
    run.action(page, f'/notifications/{item["public_id"]}/read',
               lambda: inbox.get_by_role("button", name="Segna come letta", exact=True).click(), 200)
    assert run.get(page, "/notifications").json()["items"][0]["state"] == "READ"
    foreign = run.get(empty, "/notifications").json()["items"][0]
    assert run.post(page, f'/notifications/{foreign["public_id"]}/read',
                    etag=f'"notification:{foreign["public_id"]}:{foreign["version"]}"').status == 404
    page.keyboard.press("Escape")
    expect(inbox).to_have_count(0)
    expect(notifications).to_be_focused()
    expect(notifications).to_have_accessible_name("Apri notifiche")

    profile = page.locator(".account-menu__button")
    profile.press("Enter")
    profile_link = page.locator(".account-menu__popover").get_by_role("link", name="Il mio profilo")
    expect(profile_link).to_be_focused()
    page.keyboard.press("Escape")
    expect(profile).to_be_focused()
    profile.click()
    profile_link.click()
    expect(page.get_by_role("heading", name="Il mio profilo")).to_be_visible()
    page.go_back()
    report = page.locator('main a[href^="/app/patient/reports/"]')
    expect(report).to_have_count(1)
    report.click()
    expect(page.get_by_role("heading", name="Referto clinico", exact=True)).to_be_visible()
    page.go_back()
    expect(page.locator("main")).to_be_focused()
    booking = page.get_by_role("link", name=CTA, exact=True)
    booking.press("Enter")
    expect(page.get_by_role("searchbox", name="Cerca una prestazione")).to_be_focused()
    page.go_back()
    expect(booking).to_be_visible()
    empty.get_by_role("link", name=CTA, exact=True).click()
    expect(empty.get_by_role("searchbox", name="Cerca una prestazione")).to_be_visible()
    empty.go_back()
    def reports_request(url):
        return urlsplit(url).path == "/api/v2/reports"

    empty.route(reports_request, lambda route: route.abort())
    with empty.expect_event("requestfailed", lambda request: reports_request(request.url)):
        empty.reload()
    expect(empty.get_by_role("heading", name="Nessun prossimo appuntamento")).to_be_visible()
    expect(empty.get_by_role("link", name=CTA, exact=True)).to_be_visible()
    expect(empty.locator('main a[href^="/app/patient/reports/"]')).to_have_count(0)
    empty.unroute(reports_request)
    empty.get_by_role("navigation", name="Portale Paziente").get_by_role("link", name="Referti").click()
    expect(empty.get_by_role("link", name="Apri", exact=True)).to_be_visible()


def main(cfg):
    instant = datetime.fromisoformat(cfg["home_reference"])
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        run = Rehearsal(browser, cfg)
        page = run.open("PATIENT", 390, fixed_time=instant)
        empty = run.open("OTHER_PATIENT", 390, fixed_time=instant)
        other_upcoming = next(row for row in run.get(empty, "/appointments").json()["items"]
                              if row["status"] == "BOOKED")
        suffix = "/appointments/" + other_upcoming["public_id"]
        current = run.get(empty, suffix)
        assert data(run.post(empty, suffix + "/cancel", {"reason_code": "PATIENT_REQUEST"},
                             current.headers["etag"]))["status"] == "CANCELLED"
        empty.reload()
        expect(empty.get_by_role("heading", name="Nessun prossimo appuntamento")).to_be_visible()
        assert not any(row["status"] == "BOOKED" for row in run.get(empty, "/appointments").json()["items"])
        expect(page.locator(".patient-visit-card")).to_be_visible()
        measured = []
        for width, height in SIZES:
            for state, screen in (("con-appuntamento", page), ("senza-appuntamento", empty)):
                screen.set_viewport_size({"width": width, "height": height})
                expect(screen.locator('main a[href^="/app/patient/reports/"]')).to_be_visible()
                measured.append(capture_home(screen, state, width))
        page.set_viewport_size({"width": 390, "height": 844})
        verify_previous_destinations(run, page, cfg)
        expect(page.get_by_role("link", name=CTA, exact=True)).to_be_visible(timeout=1800)
        assert_refinement(run, page, empty, measured)


if __name__ == "__main__":
    main(json.load(sys.stdin))
