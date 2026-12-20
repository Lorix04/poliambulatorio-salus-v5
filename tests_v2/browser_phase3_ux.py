"""Chromium against the guarded FastAPI and PostgreSQL fixture."""

import json
import os
from pathlib import Path
import re
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import LANDING, Rehearsal, button, data


VIEWPORTS = [(320, 720), (390, 844), (768, 1024), (1440, 900)]
FINDING = sys.argv[1]
EVIDENCE = os.environ.get("SALUS_PHASE3_EVIDENCE")
FAILURES = []
A11Y = os.environ.get("SALUS_MOBILE_AXE")


def check(condition, message):
    if not condition:
        FAILURES.append(message)


def shot(page, name):
    if EVIDENCE:
        root = Path(EVIDENCE)
        root.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=root / f"{FINDING}-{name}.png", animations="disabled")


def viewport(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.evaluate("document.fonts.ready")


def account(test):
    for role in LANDING:
        page = test.open(role, 390)
        trigger = page.locator(".account-menu__button")
        if not trigger.count() and role in ("PATIENT", "SYSADMIN"):
            print(f"{role}: distinct account surface")
            page.context.close()
            continue
        expect(trigger).to_be_visible()
        for width, height in VIEWPORTS[1:]:
            viewport(page, width, height)
            parts = trigger.locator(".avatar, .profile-name, .profile-role")
            _, *visible = [part.inner_text() for part in parts.all() if part.is_visible()]
            initials = trigger.locator(".avatar").inner_text()
            full = page.locator(".account-menu__identity strong").text_content()
            snapshot = trigger.aria_snapshot().splitlines()[0]
            check(all(part in snapshot for part in [initials, full, *visible]), f"{role} {width}: accessible name mismatch {snapshot}")
            if A11Y:
                if not page.evaluate("Boolean(window.axe)"):
                    page.add_script_tag(path=A11Y)
                result = page.evaluate("""async () => {
                    const {violations, incomplete, passes} = await axe.run('.account-menu__button',
                      {runOnly:['label-content-name-mismatch']});
                    return {violations:violations.length, incomplete:incomplete.length, passes:passes.length};
                }""")
                print(role, width, json.dumps(result))
                check(result["violations"] == 0, f"{role} {width}: axe label-content-name-mismatch")
            trigger.focus()
            page.keyboard.press("Enter")
            account = page.locator(".account-menu")
            action = button(account, "Esci")
            # C10.1 B (was: Esci focused, after one Tab for PATIENT). C02 (6236d70) added "Sicurezza account" before
            # "Esci": Enter from the keyboard focuses the first action (shells.mjs:135) and Tab walks the actions in order.
            order = (["Il mio profilo"] if role == "PATIENT" else []) + ["Sicurezza account"]
            for index, name in enumerate(order):
                if index:
                    page.keyboard.press("Tab")
                expect(account.get_by_role("link", name=name, exact=True)).to_be_focused()
            page.keyboard.press("Tab")
            expect(action).to_be_focused()
            expect(trigger).to_have_attribute("aria-expanded", "true")
            if role == "NURSE":
                shot(page, f"nurse-{width}")
            page.keyboard.press("Escape")
            expect(action).to_be_hidden()
            expect(trigger).to_be_focused()
            trigger.click()
            expect(action).to_be_visible()
            trigger.click()
            expect(action).to_be_hidden()
        page.context.close()


MEASURE_FACTS = """els => els.map(row => {
  const label = row.querySelector('.reception-appointment-summary-label');
  const value = row.querySelector('strong');
  const text = node => {const r=document.createRange(); r.selectNodeContents(node);return r.getBoundingClientRect()};
  const a=text(label), b=text(value);
  const separated = b.left - a.right >= 4 || b.top - a.bottom >= 2 ||
     (getComputedStyle(row).display === 'grid' && parseFloat(getComputedStyle(row).columnGap) >= 4 && b.top >= a.bottom);
  return {separated, order: Boolean(label.compareDocumentPosition(value)&Node.DOCUMENT_POSITION_FOLLOWING),
     fits: row.scrollWidth <= row.clientWidth + 1, height: row.offsetHeight};
})"""

COMPACT = """
.reception-appointment-summary .reception-appointment-summary-row,
.reception-service-card__facts .reception-appointment-summary-row {
 display:grid; grid-template-columns:1.25rem minmax(0,.95fr) minmax(0,1.2fr);
 gap:.55rem; align-items:start; overflow-wrap:anywhere;
}
.reception-appointment-summary-row > .reception-appointment-summary-label,
.reception-appointment-summary-row > strong {grid-column:auto}
"""
VERTICAL = COMPACT + """
.reception-appointment-summary .reception-appointment-summary-row,
.reception-service-card__facts .reception-appointment-summary-row {
 grid-template-columns:1.25rem minmax(0,1fr);row-gap:.2rem;
}
.reception-appointment-summary-row > .reception-appointment-summary-label,
.reception-appointment-summary-row > strong {grid-column:2}
"""


def reception(test):
    page = test.open("RECEPTION", 390)
    test.go(page, "/app/reception/appointments/" + test.config["booked"])
    rows = page.locator(".reception-appointment-summary-row")
    service_row = page.locator(".reception-service-card__facts .reception-appointment-summary-row").first
    expect(service_row).to_contain_text("Durata prevista")
    for width, height in VIEWPORTS:
        viewport(page, width, height)
        service_row.scroll_into_view_if_needed()
        shot(page, str(width))
        measurements = rows.evaluate_all(MEASURE_FACTS)
        print(width, "actual", json.dumps(measurements))
        check(all(row["separated"] and row["order"] for row in measurements), f"{width}: labels and values touch")
        if width == 320:
            label = page.get_by_text("Note amministrative", exact=True)
            single_line = label.evaluate("""el => {
              const range = document.createRange(); range.selectNodeContents(el);
              return range.getClientRects().length === 1;
            }""")
            check(single_line, "320: the administrative notes label breaks into multiple lines")
        long_row = service_row.locator("strong")
        initial = long_row.text_content()
        long_row.evaluate("(el) => el.textContent = 'Prestazione sintetica di valutazione multidisciplinare con denominazione estesa'")
        long_measures = service_row.evaluate("(el) => (" + MEASURE_FACTS + ")([el])[0]")
        check(long_measures["fits"] and long_measures["order"], f"{width}: extended text clipped or reordered")
        if width < 1000 and os.environ.get("SALUS_PHASE3_COMPARE"):
            for name, css in [("vertical", VERTICAL), ("compact", COMPACT)]:
                # Dedicated comparison captures only. The real-page assertions ran above.
                style = page.add_style_tag(content=css)
                metrics = rows.evaluate_all(MEASURE_FACTS)
                print(width, name, json.dumps({"height": sum(x["height"] for x in metrics), "all_fit": all(x["fits"] for x in metrics)}))
                shot(page, f"{width}-{name}-long")
                style.evaluate("el => el.remove()")
        elif EVIDENCE:
            shot(page, f"{width}-long")
        long_row.evaluate("(el, original) => el.textContent = original", initial)


def password(test):
    page = test.browser.new_page()
    for route in ("reset", "activate"):
        test.go(page, "/patient/" + route)
        for width, height in VIEWPORTS:
            viewport(page, width, height)
            check(page.locator("#action-token").get_attribute("placeholder") == "Codice di sicurezza",
                  f"{route} {width}: long token placeholder")
            for name, label, expected in (
                ("password", "Nuova password", "Nuova password"),
                ("password_confirm", "Conferma password", "Ripeti la password"),
            ):
                field = page.get_by_label(label, exact=True)
                toggle = field.locator("..").locator("button")
                expect(field).to_have_attribute("autocomplete", "new-password")
                height_px = toggle.bounding_box()["height"]
                print(route, width, name, height_px)
                check(field.get_attribute("placeholder") == expected, f"{route} {width}: long placeholder")
                check(height_px >= 44, f"{route} {width}: height {height_px} <44")
                field.fill("Sintetica solo QA 123!")
                field.focus()
                page.keyboard.press("Tab")
                expect(toggle).to_be_focused()
                page.keyboard.press("Space")
                expect(field).to_have_attribute("type", "text")
                expect(toggle).to_have_attribute("aria-pressed", "true")
                expect(toggle).to_be_focused()
                page.keyboard.press("Enter")
                expect(field).to_have_attribute("type", "password")
                expect(field).to_have_value("Sintetica solo QA 123!")
                field.fill("")
            shot(page, f"{route}-{width}")
        page.locator("[name=token]").fill("synthetic")
        page.locator("[name=password]").fill("Sintetica solo QA 123!")
        page.locator("[name=password_confirm]").fill("Sintetica diversa QA!")
        page.locator("form button[type=submit]").click()
        expect(page.locator(".error-summary")).to_contain_text("Le password non coincidono")
        expect(page.locator(".error-summary")).to_be_focused()


def auditor(test):
    page = test.open("AUDITOR", 390)
    export = button(page, "Esporta JSON")
    for width, height in VIEWPORTS:
        viewport(page, width, height)
        # C10.1 B (was: "\d+ eventi trovati" only). governance-pages.mjs:320 says "1 evento trovato" for one event:
        # the status must use the right number (the API total of the same request) and the matching singular/plural.
        with page.expect_response(lambda r: "/api/v2/audit-events?" in r.url and r.request.method == "GET") as listed:
            test.go(page, "/app/auditor/audit")
        total = listed.value.json()["total"]
        status = page.get_by_role("status").filter(has_text=re.compile(r"^\d+ event[oi] trovat[oi]$"))
        expect(status).to_have_text("1 evento trovato" if total == 1 else f"{total} eventi trovati")
        shot(page, f"register-{width}")
        filter_summary = page.locator(".gov-audit-filters summary")
        check(filter_summary.count() == 1, f"{width}: missing filter disclosure")
        if filter_summary.count():
            check("Nessun filtro attivo" in filter_summary.inner_text(), f"{width}: missing filter status")
            if width <= 768:
                check(not page.locator(".gov-audit-filters").evaluate("el => el.open"), f"{width}: filters initially obscure results")
                check(export.bounding_box()["y"] < height, f"{width}: export below initial viewport")
        export.click()
        modal = page.get_by_role("dialog", name="Esporta eventi audit")
        reason = modal.locator("input[name=reason_code]")
        check(bool(modal.get_by_label(re.compile("Codice motivo")).count()), f"{width}: misleading reason label")
        shot(page, f"dialog-{width}")
        reason.fill("motivo libero")
        button(modal, "Esporta JSON").click()
        assert not reason.evaluate("el => el.validity.valid")
        page.keyboard.press("Escape")
        expect(export).to_be_focused()
    if filter_summary.count() and not page.locator(".gov-audit-filters").evaluate("el => el.open"):
        filter_summary.click()
    page.locator('select[name="outcome"]').select_option("SUCCESS")
    with page.expect_response(lambda r: "outcome=SUCCESS" in r.url and "/audit-events" in r.url) as filtered:
        button(page, "Filtra").click()
    assert filtered.value.status == 200
    if filter_summary.count():
        expect(filter_summary).to_contain_text("Esito: Successo")
    export.click()
    modal = page.get_by_role("dialog", name="Esporta eventi audit")
    modal.locator("input[name=reason_code]").fill("QA_PHASE3")
    with page.expect_download() as downloaded, page.expect_response(lambda r: r.url.endswith("/audit-exports")) as posted:
        button(modal, "Esporta JSON").click()
    result = data(posted.value)
    assert posted.value.request.post_data_json["outcome"] == "SUCCESS"
    assert json.loads(Path(downloaded.value.path()).read_bytes()) == result
    expect(export).to_be_focused()


def assignment(test):
    page = test.open("SYSADMIN", 390)
    active = test.open("MANAGED")
    cfg = test.config
    users = test.get(page, "/admin/users", params={"q": cfg["accounts"]["MANAGED"]})
    user = users.json()["items"][0]["public_id"]
    route = f"/administration/users/{user}"
    location = page.locator("#assignment-location")
    organization = page.locator("#assignment-org")
    for width, height in VIEWPORTS:
        viewport(page, width, height)
        test.go(page, route + "/assignment")
        expect(location).to_be_visible()
        shot(page, f"initial-{width}")
        check(location.is_disabled(), f"{width}: location is active with no organization")
        check("Seleziona prima l’organizzazione" in location.inner_text(), f"{width}: false loading state")
        organization.select_option(cfg["org"])
        expect(location).to_be_enabled()
        location.select_option(cfg["alternate"])
        organization.select_option("")
        check(location.is_disabled() and location.input_value() == "", f"{width}: stale location after reset")
        organization.select_option(cfg["org"])
        location.select_option(cfg["alternate"])
        shot(page, f"available-{width}")
    options = "**/api/v2/admin/provisioning-options"
    page.route(options, lambda route: route.abort())
    test.go(page, route + "/assignment")
    retry = button(page, "Riprova")
    check(retry.count() == 1 or retry.is_visible(), "provisioning-options failure cannot retry in place")
    page.unroute(options)
    if retry.count():
        retry.click()
    else:
        test.go(page, route + "/assignment")
    page.locator("#assignment-role").select_option("RECEPTION")
    organization.select_option(cfg["org"])
    location.select_option(cfg["alternate"])
    page.locator("#assignment-reason").fill("QA_PHASE3")
    test.action(page, "/roles", lambda: button(page, "Conferma riassegnazione").click(), 201)
    assert test.get(active, "/auth/session").status == 401
    updated = data(test.get(page, "/admin/users/" + user))["assignment"]
    assert (updated["role_code"], updated["location_public_id"]) == ("RECEPTION", cfg["alternate"])
    page.reload()
    # C10.1 B (was: exact text "Sede B sintetica"). Since 34352a1 the site cell reads "<name> · <code>"
    # (labelWithCode): check name, code, role and status on the same row of the assignment table.
    row = page.get_by_role("row").filter(has=page.get_by_role("cell", name="Sede B sintetica · MACRO-B", exact=True))
    expect(row).to_have_count(1)
    expect(row.get_by_role("cell", name="Reception", exact=True)).to_be_visible()
    expect(row.get_by_role("cell", name="Attivo", exact=True)).to_be_visible()


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        test = Rehearsal(browser, json.load(sys.stdin))
        globals()[FINDING](test)
    assert not FAILURES, "\n".join(FAILURES)
