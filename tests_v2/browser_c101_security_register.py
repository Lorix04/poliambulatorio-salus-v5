"""C10.1 C10-D1: an Auditor export seen by the System Administrator, in the API and in the filtered security page.

Real Chromium against the guarded in-process application (synthetic accounts, synthetic events). Prints only stage markers,
counts and event codes: no password, token, reason text typed by people, or clinical content.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button

UNRECOGNIZED = "QA_MOTIVO_NON_PREVISTO"


def export(test, page, reason):
    test.go(page, "/app/auditor/audit")
    button(page, "Esporta JSON").first.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Codice motivo dell’esportazione", exact=False).fill(reason)
    with page.expect_response(lambda r: r.url.endswith("/api/v2/audit-exports") and r.request.method == "POST") as sent:
        button(dialog, "Esporta JSON").click()
    assert sent.value.ok, sent.value.status
    print(f"C101_D1 export-{'recognized' if reason == 'VERIFICA_ACCESSI' else 'unrecognized'} {sent.value.status}", flush=True)
    return sent.value.json()["data"]                  # {"data": {"manifest": ..., "items": [...]}} (audit/api.py export)


def keep_example(exported):
    """C10.2 C (BL-C101-11): one synthetic-only export kept with its fingerprint; the manifest is verified against the items
    with the server's canonical form (audit/service.py: sort_keys, compact separators)."""
    canonical = json.dumps(exported["items"], sort_keys=True, separators=(",", ":")).encode()
    assert sha256(canonical).hexdigest() == exported["manifest"]["sha256"], "manifest fingerprint"
    assert exported["manifest"]["row_count"] == len(exported["items"])
    out = os.environ.get("SALUS_C10_OUT")
    if out:
        folder = Path(out) / "c102" / "d1-example"
        folder.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(exported, ensure_ascii=False, indent=2).encode()
        (folder / "audit-export-synthetic.json").write_bytes(raw)
        (folder / "audit-export-synthetic.json.sha256").write_text(f"{sha256(raw).hexdigest()}  audit-export-synthetic.json\n")
    print(f"C101_D1 example rows={len(exported['items'])} manifest-sha256-verified", flush=True)


def listed(test, page, **params):
    response = test.get(page, "/audit-events", params={"page_size": 100, **params})
    body = response.json()
    # Probe A1 of C10 read body["data"]["items"]: the list is {items, total, ...} at the top level (no "data" envelope).
    assert response.status == 200 and "data" not in body, (response.status, sorted(body))
    assert isinstance(body["items"], list) and isinstance(body["total"], int), sorted(body)
    return body


def search(page, label):
    # C10.1 (R120): the wrapping <label> also holds the option texts, so get_by_label('Evento', exact) finds nothing; the
    # combobox role name is 'Evento' (same locator as browser_c08_contracts.py:116).
    page.get_by_role("combobox", name="Evento", exact=True).select_option(label=label)
    with page.expect_response(lambda r: "/api/v2/audit-events?" in r.url and r.request.method == "GET") as received:
        button(page, "Cerca").click()
    return received.value.json()


def rows(page):
    table = page.locator(".admin-security-table tbody tr")
    return [[cell.inner_text().strip() for cell in row.locator("td").all()] for row in table.all()]


def run(test):
    auditor = test.open("AUDITOR", 1440)
    admin = test.open("SYSADMIN", 1440)
    # C10.2 C (BL-C101-11): each export is bound to its own event. The two actions are isolated and the event ids are read
    # before and after each one (the export answer carries no event id and the client sends no request id), so each event
    # is compared with the reason of the export that created it, not with a set of reasons.
    ids = lambda: {row["public_id"] for row in listed(test, admin, event_code="AUDIT_EXPORT_CREATED")["items"]}
    bound = {}
    for reason, stored in (("VERIFICA_ACCESSI", "VERIFICA_ACCESSI"), (UNRECOGNIZED, "UNCODED_REASON")):
        before = ids()
        exported = export(test, auditor, reason)
        created = ids() - before
        assert len(created) == 1, len(created)
        bound[created.pop()] = stored
        if reason == "VERIFICA_ACCESSI":
            keep_example(exported)

    api = listed(test, admin, event_code="AUDIT_EXPORT_CREATED")
    assert api["total"] == 2 and [row["event_code"] for row in api["items"]] == ["AUDIT_EXPORT_CREATED"] * 2, api["total"]
    # The server masks the unrecognized code (projection.py EVENT_REASONS). C10.1 (R133): the server clock is frozen, so both
    # exports share occurred_at and the order is the server's tie-break (occurred_at desc, public_id desc, audit/service.py:93),
    # not the export order: the reasons are compared as a set and the order is checked against that rule.
    reasons = [row.get("metadata", {}).get("reason_code") for row in api["items"]]
    assert sorted(reasons) == ["UNCODED_REASON", "VERIFICA_ACCESSI"], reasons
    assert {row["public_id"]: row["metadata"]["reason_code"] for row in api["items"]} == bound, (reasons, sorted(bound.values()))
    keys = [(row["occurred_at"], row["public_id"]) for row in api["items"]]
    assert keys == sorted(keys, reverse=True), keys
    print("C101_D1 api AUDIT_EXPORT_CREATED total=2 reasons=UNCODED_REASON,VERIFICA_ACCESSI", flush=True)

    test.go(admin, "/administration/security")
    option = admin.get_by_role("combobox", name="Evento", exact=True).locator("option", has_text="Esportazione audit")
    expect(option).to_have_attribute("value", "AUDIT_EXPORT_CREATED")
    page_payload = search(admin, "Esportazione audit")
    assert [row["public_id"] for row in page_payload["items"]] == [row["public_id"] for row in api["items"]]
    expect(admin.locator(".admin-security-count")).to_have_text("2 eventi trovati")
    shown = rows(admin)
    label = {"UNCODED_REASON": "Altro motivo", "VERIFICA_ACCESSI": "Verifica accessi"}
    # C10.2 C (BL-C101-11): each row's reason is the one of the export that created that event (bound by id above)
    assert [(row[1], row[4]) for row in shown] == [("Esportazione audit", label[bound[row["public_id"]]]) for row in page_payload["items"]], shown
    assert UNRECOGNIZED not in admin.locator(".admin-security-table").inner_text()
    test.shot(admin, "c101-d1-export-filter")
    print("C101_D1 page AUDIT_EXPORT_CREATED rows=2 same public_ids as the API", flush=True)

    every = listed(test, admin)
    # Every consultation is itself audited (AUDIT_QUERY), so the page's own response is the reference for its count.
    unfiltered = search(admin, "Tutti")
    assert unfiltered["total"] > every["total"] > api["total"], (unfiltered["total"], every["total"])
    expect(admin.locator(".admin-security-count")).to_have_text(f"{unfiltered['total']} eventi trovati")
    login = listed(test, admin, event_code="LOGIN_SUCCESS")
    search(admin, "Accesso riuscito")
    expect(admin.locator(".admin-security-count")).to_have_text(
        "1 evento trovato" if login["total"] == 1 else f"{login['total']} eventi trovati")
    assert {row[1] for row in rows(admin)} == {"Accesso riuscito"}
    print(f"C101_D1 page empty-filter total={every['total']} LOGIN_SUCCESS total={login['total']}", flush=True)


if __name__ == "__main__":
    config = json.load(sys.stdin)
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        rehearsal = Rehearsal(browser, config)
        run(rehearsal)
    print("C101_D1 DONE", flush=True)
