"""C10.2 C browser lane: versioned tests for BL-C101-01 (the NURSE /app/staff redirect) and BL-C101-02 (focus return of the
Nurse review dialog, whose trigger is passed explicitly to mountDialog). Observations only; the pytest wrapper asserts.
No component is changed by this lane: it records the behaviour of the current build.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, fill_observation, prepare_encounter

EVIDENCE = Path(os.environ.get("SALUS_C102_EVIDENCE", "."))


class Lane(Rehearsal):
    def __init__(self, browser, config):
        super().__init__(browser, config)
        self.result = {"cases": [], "errors": []}
        self.instant = datetime.fromisoformat(config["now"])

    def open(self, role, *args, fixed_time=None, **kwargs):
        return super().open(role, *args, fixed_time=fixed_time or self.instant, **kwargs)

    def shot(self, page, name):
        folder = EVIDENCE / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png", animations="disabled")


def active(page):
    return page.evaluate("""() => { const n = document.activeElement;
      return n ? {tag: n.tagName, id: n.id || null, text: (n.innerText || n.textContent || '').trim().slice(0, 60)} : null; }""")


def staff_redirect(test):
    """BL-C101-01: the generic staff entry sends the Nurse to the Nurse home with history.replaceState (no extra entry)."""
    page = test.open("NURSE", 1440)
    test.go(page, "/app/nurse/today")
    before = page.evaluate("history.length")
    page.goto(test.origin + "/app/staff")
    expect(page).to_have_url(test.origin + "/app/nurse/today")
    expect(page.locator("main h1")).to_be_visible()
    after = page.evaluate("history.length")
    page.go_back()
    page.wait_for_load_state()
    test.result["cases"].append({"case": "staff-redirect", "history_before": before, "history_after": after,
                                 "url_after_back": page.url.replace(test.origin, "")})
    test.shot(page, "C-staff-redirect")
    page.context.close()


def review_focus(test):
    """BL-C101-02: «Salva rilevazioni» opens the review; the dialog starts on «Torna ai campi»; closing it (button or Escape)
    gives the focus back to the explicit trigger «Salva rilevazioni». A control chosen while closing keeps the focus."""
    reception, doctor = test.open("RECEPTION", 1440), test.open("DOCTOR", 1440)
    eid, _participant, _etag = prepare_encounter(test, reception, doctor)
    nurse = test.open("NURSE", 390)
    test.go(nurse, f"/app/nurse/encounters/{eid}/observations")
    fill_observation(nurse, "121")          # same entry path as the journeys (browser_macro_sprint.py B02)
    case = {"case": "review-focus", "encounter": eid, "posts": 0}
    nurse.on("request", lambda r: case.__setitem__("posts", case["posts"] + 1) if r.method == "POST" and "/observations" in r.url else None)
    save = button(nurse, "Salva rilevazioni")
    for way in ("button", "escape"):
        save.click()
        review = nurse.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_be_visible()
        case[f"{way}_initial"] = active(nurse)
        if way == "button":
            test.shot(nurse, "C-nurse-review-open")
            button(review, "Torna ai campi").click()
        else:
            nurse.keyboard.press("Escape")
        expect(review).to_have_count(0)
        case[f"{way}_after"] = active(nurse)
        case[f"{way}_on_trigger"] = save.evaluate("node => node === document.activeElement")
    # F7 (C10.1 review): the explicit trigger («Salva rilevazioni») differs from the control focused when the review opens if
    # the Nurse submits with Enter from the value field. Observed as it is: no component is changed without a reproducible red.
    field = nurse.locator('input[name="extra_value"]')
    field.focus()
    field.press("Enter")
    review = nurse.get_by_role("dialog", name="Controlla le rilevazioni")
    case["enter_opens_review"] = review.count() == 1 and review.is_visible()
    if case["enter_opens_review"]:
        case["enter_initial"] = active(nurse)
        nurse.keyboard.press("Escape")
        expect(review).to_have_count(0)
        case["enter_after"] = active(nurse)
        case["enter_on_trigger"] = save.evaluate("node => node === document.activeElement")
        case["enter_on_field"] = field.evaluate("node => node === document.activeElement")
    case["values_kept"] = [field.input_value()]
    test.shot(nurse, "C-nurse-review-closed")
    test.result["cases"].append(case)
    for page in (nurse, reception, doctor):
        page.context.close()


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        lane = Lane(browser, json.load(sys.stdin))
        for step in (staff_redirect, review_focus):
            try:
                step(lane)
            except Exception as error:  # noqa: BLE001 - recorded, non-zero exit below
                lane.result["errors"].append({"step": step.__name__, "error": str(error).splitlines()[0][:300]})
        print("C102_RESULT " + json.dumps(lane.result, ensure_ascii=False))
        sys.exit(1 if lane.result["errors"] else 0)
