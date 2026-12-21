"""Playwright checks for the real, metadata-only Auditor workspace."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data
from browser_patient_booking_search import apply_zoom, zoom_context


SIZES = ((320, 720), (390, 844), (768, 1024), (1440, 900))
AUDIT = "/app/auditor/audit"
EXPORTS = "/app/auditor/exports"
KEYS = {"public_id", "occurred_at", "event_code", "outcome", "actor_public_id", "active_role_code",
        "target_type", "target_public_id", "request_id", "metadata", "schema_version"}


def query_results(response, config, page=None):
    parsed = urlsplit(response.url)
    args = parse_qs(parsed.query)
    return (parsed.path == "/api/v2/audit-events" and args.get("request_id") == [config["marker"]]
            and (page is None or args.get("page") == [str(page)]))


def capture(run, page):
    output = os.environ.get("SALUS_PHASE54_AUDITOR_EVIDENCE")
    if not output:
        return
    folder = Path(output)
    folder.mkdir(parents=True, exist_ok=True)
    for path, name in ((AUDIT, "registro"), (EXPORTS, "esportazioni")):
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            run.go(page, path)
            expect(page.get_by_text(re.compile(r"\d+ eventi trovati"), exact=True)).to_be_visible()
            page.evaluate("document.fonts.ready")
            page.screenshot(path=folder / f"auditor-{name}-{width}.png", animations="disabled")
            assert page.evaluate("document.documentElement.scrollWidth") <= width


def verify(browser, chromium, config):
    run = Rehearsal(browser, config)
    page = run.open("AUDITOR", 320)
    try:
        capture(run, page)
        for width, height in SIZES:
            page.set_viewport_size({"width": width, "height": height})
            run.go(page, AUDIT)
            results = page.get_by_role("region", name="Risultati audit")
            expect(results.get_by_text(re.compile(r"\d+ eventi trovati"), exact=True)).to_be_in_viewport()
            expect(button(results, "Esporta JSON")).to_be_in_viewport()
            button(results, "Esporta JSON").click(trial=True)
            assert page.evaluate("(function(){let s=document.querySelector('.gov-audit');return {body:getComputedStyle(s).fontFamily,title:getComputedStyle(s.querySelector('h1')).fontFamily}})()") == {
                # C11 D-FIG-23: the Auditor uses the shared tokens (--font, --font-display), no local stack.
                "body": "Geist, ui-sans-serif, system-ui, sans-serif", "title": "Manrope, Geist, ui-sans-serif, system-ui, sans-serif",
            }
            page.evaluate("document.fonts.ready")
            assert page.evaluate("""() => ['Geist', 'Manrope'].every(family => [...document.fonts]
                .some(font => font.family === family && font.status === 'loaded'))""")
        page.set_viewport_size({"width": 320, "height": 720})
        run.go(page, AUDIT)
        filters = page.locator(".gov-audit-filters")
        disclosure = filters.locator("summary")
        disclosure.focus()
        page.keyboard.press("Enter")
        page.get_by_label("Dal", exact=True).fill(config["day"])
        page.get_by_label("Al", exact=True).fill(config["day"])
        page.get_by_label("Esito", exact=True).select_option("SUCCESS")
        page.get_by_label("Ruolo", exact=True).select_option("HEALTH_MANAGER")
        page.get_by_label("Request ID", exact=True).fill(config["marker"])
        with page.expect_response(lambda response: query_results(response, config, 1)) as first:
            button(page, "Filtra").press("Enter")
        first_data = first.value.json()
        assert first.value.status == 200 and first_data["total"] == 12
        assert [row["public_id"] for row in first_data["items"]] == config["wanted"][:10]
        expect(results.get_by_text("12 eventi trovati", exact=True)).to_be_visible()
        expect(disclosure).to_contain_text("Esito: Successo")
        expect(disclosure).to_contain_text(config["marker"])
        summary_id = disclosure.locator(".gov-audit-filter-request")
        assert summary_id.evaluate("element => element.scrollWidth > element.clientWidth && getComputedStyle(element).textOverflow === 'ellipsis'")
        assert not filters.evaluate("element => element.open")
        expect(results.get_by_role("heading", name="Risultati audit")).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth") == 320
        output = os.environ.get("SALUS_PHASE54_AUDITOR_EVIDENCE")
        if output:
            page.screenshot(path=Path(output) / "auditor-filtri-applicati-320.png", animations="disabled")
        with page.expect_response(lambda response: query_results(response, config, 2)) as second:
            button(page, "Pagina successiva").press("Enter")
        assert [row["public_id"] for row in second.value.json()["items"]] == config["wanted"][10:]
        expect(button(page, "Pagina successiva")).to_be_disabled()
        detail = button(page, "Dettagli").first
        detail.click()
        modal = page.get_by_role("dialog", name="Dettaglio evento di audit")
        expect(modal).to_contain_text(config["marker"])
        expect(modal).not_to_contain_text("QA_NON_MATCHING")
        page.keyboard.press("Escape")
        # C10.1 C10-Z04: wait for the observable close signal (the dialog is removed from the page) before the next key;
        # mountDialog then returns the focus to the trigger only if no other control has taken it (components.mjs).
        expect(modal).to_have_count(0)
        expect(detail).to_be_focused()
        export = button(results, "Esporta JSON")
        export.press("Enter")
        dialogue = page.get_by_role("dialog", name="Esporta eventi audit")
        reason = dialogue.locator("input[name=reason_code]")
        reason.fill("codice non valido")
        button(dialogue, "Esporta JSON").click()
        assert not reason.evaluate("element => element.validity.valid")
        expect(dialogue).to_be_visible()
        reason.fill("QA_F54_AUDIT")
        with page.expect_download() as download, page.expect_response("**/api/v2/audit-exports") as request:
            button(dialogue, "Esporta JSON").click()
        assert request.value.status == 200
        exported = json.loads(Path(download.value.path()).read_bytes())
        assert exported == data(request.value)
        assert request.value.request.post_data_json["reason_code"] == "QA_F54_AUDIT"
        payload = {key: values[0] for key, values in parse_qs(urlsplit(first.value.url).query).items()
                   if key not in {"page", "page_size"}}
        assert {key: val for key, val in request.value.request.post_data_json.items() if key != "reason_code"} == payload
        assert [row["public_id"] for row in exported["items"]] == config["wanted"]
        assert all(set(row) == KEYS and row["metadata"]["reason_code"] == "CREATED_IN_ERROR" for row in exported["items"])
        manifest = exported["manifest"]
        assert manifest["format"] == "SALUS_AUDIT_JSON_V1" and manifest["row_count"] == 12
        assert manifest["sha256"] == sha256(json.dumps(exported["items"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        expect(export).to_be_focused()
        page.route("**/api/v2/audit-events?*", lambda route: route.abort(), times=1)
        button(page, "Pagina precedente").click()
        expect(button(page, "Riprova")).to_be_visible()
        expect(export).to_be_disabled()
        button(page, "Riprova").click()
        expect(export).to_be_enabled()
        expect(results.get_by_text("12 eventi trovati")).to_be_visible()
        disclosure.click()
        page.get_by_label("Request ID", exact=True).fill("QA_AUDIT_EMPTY")
        button(page, "Filtra").click()
        expect(page.get_by_text("Nessun evento", exact=True)).to_be_visible()
        expect(results.get_by_text("0 eventi trovati")).to_be_visible()
        reception = run.open("RECEPTION", 320)
        assert run.get(reception, "/audit-events").status == 403
        assert run.post(reception, "/audit-exports", {"reason_code": "QA_DENIED"}).status == 403
        assert page.request.post(config["origin"] + "/api/v2/audit-exports", data={"reason_code": "QA_DENIED"}).status == 403
        with zoom_context(chromium) as (context, worker):
            context.add_cookies(page.context.cookies())
            zoomed = context.pages[0]
            run.go(zoomed, AUDIT)
            apply_zoom(worker, zoomed, 2)
            expect(zoomed.get_by_role("region", name="Risultati audit")).to_be_visible()
            assert zoomed.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        print("AUDITOR_QA 320/390/768/1440; 200% zoom; filters and focus; two pages; JSON equality/manifest/scope; network retry; empty; denied Reception")
    finally:
        for context in run.open_contexts:
            context.close()


if __name__ == "__main__":
    configuration = json.load(sys.stdin)
    with sync_playwright() as runtime, runtime.chromium.launch() as browser:
        verify(browser, runtime.chromium, configuration)
