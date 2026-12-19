"""Real browser assertions for the isolated audit endpoint regression."""
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_mfa import complete_mfa


def test_browser(browser, origin, zone, scenarios, password):
    context = browser.new_context(timezone_id=zone, accept_downloads=True)
    try:
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: print(f"Chromium page error: {error}", file=sys.stderr))
        page.goto(origin + "/staff/login")
        page.locator("#login-email").fill("audit-9b@example.com")
        page.locator("#login-password").fill(password)
        with page.expect_response(lambda r: r.url.endswith("/api/v2/auth/login")) as login:
            page.get_by_role("button", name="Accedi", exact=True).click()
        assert login.value.status == 200
        # C09: since C02 (ADR-042) the Auditor's password opens only a pending session; before this step the page stayed on the
        # setup of the second factor and the assertions below were never reached. They are unchanged.
        assert complete_mfa(page, origin, "audit-9b@example.com")
        errors = []
        for scenario in scenarios:
            for route in ("audit", "exports"):
                page.goto(f"{origin}/app/auditor/{route}")
                page.get_by_label("Dal", exact=True).fill(scenario["date"])
                page.get_by_label("Al", exact=True).fill(scenario["date"])
                page.get_by_label("Request ID", exact=True).fill(scenario["marker"])
                with page.expect_response(lambda r: "/api/v2/audit-events?" in r.url and scenario["marker"] in r.url) as listed:
                    page.get_by_role("button", name="Filtra", exact=True).click()
                get = listed.value
                assert get.status == 200
                got = get.json()
                expect(page.get_by_text(f'{got["total"]} eventi trovati', exact=True)).to_be_visible()
                page.get_by_role("button", name="Esporta JSON", exact=True).click()
                dialog = page.get_by_role("dialog", name="Esporta eventi audit")
                dialog.get_by_label(re.compile("Codice motivo dell")).fill("QA_TIMEZONE")
                with page.expect_download() as download:
                    with page.expect_response(lambda r: r.url.endswith("/api/v2/audit-exports")) as exported:
                        dialog.get_by_role("button", name="Esporta JSON", exact=True).click()
                post = exported.value
                assert post.status == 200
                saved = json.loads(Path(download.value.path()).read_bytes())
                assert saved == post.json()["data"]
                query = parse_qs(urlsplit(get.url).query)
                expect_bounds = scenario["bounds"]
                keys = ["occurred_from", "occurred_to"]
                get_bounds = [query[name][0] for name in keys]
                post_bounds = [post.request.post_data_json[name] for name in keys]
                registry_ids = [event["public_id"] for event in got["items"]]
                export_ids = [event["public_id"] for event in saved["items"]]
                print(json.dumps({
                    "timezone": zone, "civil_date": scenario["date"], "view": route,
                    "get_bounds": get_bounds, "post_bounds": post_bounds, "expected_bounds": expect_bounds,
                    "get_events": [scenario["labels"][i] for i in registry_ids],
                    "post_events": [scenario["labels"][i] for i in export_ids],
                    "expected_events": ["last_inside", "at_start"],
                }), flush=True)
                if get_bounds != expect_bounds or post_bounds != expect_bounds or registry_ids != scenario["ids"] or export_ids != scenario["ids"]:
                    errors.append(f'{zone} {scenario["date"]} {route}')
        return errors
    finally:
        context.close()


if __name__ == "__main__":
    settings = json.load(sys.stdin)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        mismatches = []
        for zone in ("UTC", "Europe/Rome", "America/New_York"):
            mismatches.extend(test_browser(browser, settings["origin"], zone, settings["scenarios"], settings["password"]))
    assert not mismatches, "Wrong UTC bounds or scoped records: " + ", ".join(mismatches)
