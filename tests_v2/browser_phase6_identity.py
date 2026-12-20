"""Low-viewport patient identity and focus checks in actual Chromium."""

from datetime import datetime
import json
import os
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, button, data, prepare_encounter
from browser_patient_booking_search import apply_zoom, zoom_context


IS_VISIBLE = r"""element => {
    const box = element.getBoundingClientRect();
    const viewport = visualViewport;
    if (!box.width || !box.height || box.top < viewport.offsetTop ||
        box.bottom > viewport.offsetTop + viewport.height) return false;
    return [box.top + 2, box.bottom - 2].every(y =>
        element.contains(document.elementFromPoint(box.x + box.width / 2, y)));
}"""


def capture(page, name):
    if root := os.environ.get("SALUS_IDENTITY_EVIDENCE"):
        folder = Path(root)
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png", animations="disabled")


def inspect(run, page, role, encounter, width, zoomed=False):
    eid = encounter["public_id"]
    patient = encounter["patient"]
    section = "report" if role == "DOCTOR" else "observations"
    run.go(page, f"/app/{role.lower()}/encounters/{eid}/{section}")
    field = page.locator('textarea[name="body"]' if role == "DOCTOR" else "#nurse-diastolic")
    expect(field).to_be_enabled()
    if not zoomed:
        page.set_viewport_size({"width": width, "height": 460})
    if role == "DOCTOR" and patient["display_name"].split()[2] == "Venturi":
        expect(page.locator(".doctor-allergy-alert")).to_contain_text("Allergene sintetico QA")
    field.scroll_into_view_if_needed()
    field.evaluate("element => element.scrollIntoView({block:'center', behavior:'instant'})")
    field.focus()
    page.keyboard.insert_text("Nota sintetica QA" if role == "DOCTOR" else "80")
    expect(field).to_be_focused()
    title = page.get_by_text(patient["display_name"], exact=True)
    birth = datetime.fromisoformat(patient["date_of_birth"]).strftime("%d/%m/%Y")
    context = page.locator(".clinical-patient-context")
    allergy = role == "DOCTOR" and "Venturi " in patient["display_name"]
    visible = any(item.evaluate(IS_VISIBLE) for item in title.all())
    identity_verified = visible and context.count() == 1 and context.evaluate(IS_VISIBLE)
    birth_verified = identity_verified and birth in context.inner_text()
    warning_verified = not allergy or (
        identity_verified and "Allergia documentata" in context.inner_text()
    )
    if not allergy and context.count():
        warning_verified = warning_verified and "Allergia documentata" not in context.inner_text()
    focus_verified = field.evaluate(IS_VISIBLE)
    geometry = page.evaluate("""() => ({
        width: innerWidth, height: innerHeight, ratio: devicePixelRatio,
        documentWidth: document.documentElement.scrollWidth, touch: navigator.maxTouchPoints
    })""")
    name = f"{role.lower()}-{width}-{'zoom' if zoomed else 'ridotto'}-{birth[:2]}"
    capture(page, name)
    print("CLINICAL_IDENTITY " + json.dumps({
        "capture": name, "identity": identity_verified, "birth": birth_verified,
        "warning": warning_verified, "focus": focus_verified, **geometry,
    }), flush=True)
    expected_reflow = geometry["documentWidth"] <= geometry["width"] + 1
    return identity_verified and birth_verified and warning_verified and focus_verified and expected_reflow


def exercise(browser, chromium, config):
    run = Rehearsal(browser, config)
    reference = datetime.fromisoformat(config["reference"])
    reception, doctor = (run.open(role, fixed_time=reference) for role in ("RECEPTION", "DOCTOR"))
    records = []
    for appointment in (config["booked"], config["second_booked"]):
        config["booked"] = appointment
        eid, _, _ = prepare_encounter(run, reception, doctor)
        records.append(data(run.get(doctor, f"/encounters/{eid}")))
    assert run.post(doctor, f"/encounters/{records[0]['public_id']}/allergies", {
        "clinical_code_public_id": config["allergy"], "assertion": "PRESENT", "clinical_status": "ACTIVE",
    }).status == 201
    assert records[0]["patient"]["date_of_birth"] != records[1]["patient"]["date_of_birth"]
    checks = []
    for role in ("DOCTOR", "NURSE"):
        signed = doctor if role == "DOCTOR" else run.open(role, fixed_time=reference)
        with browser.new_context(timezone_id="Europe/Rome", has_touch=True, is_mobile=True, locale="it-IT",
                                 storage_state=signed.context.storage_state()) as touch:
            page = touch.new_page()
            page.set_default_timeout(5500)
            for encounter in records:
                for width in (320, 390):
                    checks.append(inspect(run, page, role, encounter, width))
        for width in (320, 390):
            with zoom_context(chromium, width=width * 2, height=920) as (context, worker):
                context.add_cookies(signed.context.cookies())
                page = context.pages[0]
                run.go(page, "/app/" + role.lower() + "/today")
                apply_zoom(worker, page, 2)
                checks.append(inspect(run, page, role, records[0], width, zoomed=True))
    assert all(checks), f"Clinical identity and unobscured focus proved in {sum(checks)}/{len(checks)} views"
    verify_confirmation(run, doctor, records[0], reference)


def verify_confirmation(run, doctor, encounter, reference):
    eid, patient = encounter["public_id"], encounter["patient"]
    doctor.set_viewport_size({"width": 320, "height": 460})
    run.go(doctor, f"/app/doctor/encounters/{eid}/report")
    doctor.locator('textarea[name="body"]').fill("Bozza sintetica Salus QA")
    submit = button(doctor, "Crea bozza")
    submit.scroll_into_view_if_needed()
    expect(submit).to_be_in_viewport()
    context = doctor.locator(".clinical-patient-context")
    expect(context).to_contain_text(patient["display_name"])
    expect(context).to_contain_text("Allergia documentata")
    assert context.evaluate(IS_VISIBLE) and submit.evaluate(IS_VISIBLE)
    capture(doctor, "doctor-prima-di-creare-bozza-320")
    report = run.action(doctor, "/reports", submit.click, 201)
    expect(doctor).to_have_url(run.origin + "/app/doctor/reports/" + report["public_id"])
    assert data(run.get(doctor, "/reports/" + report["public_id"]))["encounter_public_id"] == eid
    doctor.reload()
    expect(doctor.locator('textarea[name="body"]')).to_have_value("Bozza sintetica Salus QA")
    finalize = button(doctor, "Finalizza referto")
    finalize.scroll_into_view_if_needed()
    expect(context).to_contain_text("Allergia documentata")
    assert context.evaluate(IS_VISIBLE) and finalize.evaluate(IS_VISIBLE)
    capture(doctor, "doctor-prima-della-finalizzazione-320")
    # C10.1 B (was: finalize.click answered directly). R01 ac9cc39: "Finalizza referto" opens "Finalizzare il referto?",
    # which repeats patient and report; the doctor confirms there.
    finalize.click()
    confirm = doctor.get_by_role("dialog", name="Finalizzare il referto?")
    # C10.1 review F6: the dialog repeats the patient (doctor-pages.mjs contextRows "Paziente"), not just the row label.
    expect(confirm).to_contain_text(patient["display_name"])
    expect(confirm).to_contain_text("Referto")
    # C10.2 C (BL-C101-10): the line above is met by the title «Finalizzare il referto?» alone; the report kind is the value of
    # the «Referto» row (doctor-pages.mjs contextRows, reportLabel(report.report_type)), distinct from the title.
    summary = confirm.locator(".state-dialog__summary")
    rows = dict(zip(summary.locator("dt").all_inner_texts(), summary.locator("dd").all_inner_texts()))
    assert rows.get("Referto") == "Referto di visita", rows
    run.action(doctor, "/finalize", lambda: button(confirm, "Finalizza").click(), 200)
    assert data(run.get(doctor, "/reports/" + report["public_id"]))["status"] == "FINAL"

    nurse = run.open("NURSE", 390, fixed_time=reference)
    nurse.set_viewport_size({"width": 390, "height": 460})
    run.go(nurse, f"/app/nurse/encounters/{eid}/observations")
    nurse.locator("#nurse-systolic").fill("120")
    nurse.locator("#nurse-diastolic").fill("80")
    button(nurse, "Salva rilevazioni").click()
    review = nurse.get_by_role("dialog", name="Controlla le rilevazioni")
    expect(review.get_by_text(patient["display_name"], exact=True)).to_be_visible()
    confirm = button(review, "Conferma registrazione")
    expect(confirm).to_be_in_viewport()
    capture(nurse, "nurse-prima-della-conferma-390")
    created = run.action(nurse, "/observations", confirm.click, 201)
    # C10.1 B (was: reload right after the first 201). C06 ADR-049 Rev2: one operation per parameter, sent one after the
    # other, so the reload waits for the batch outcome; reloading earlier interrupted the diastolic reading.
    expect(nurse.locator(".nurse-message")).to_contain_text("2 rilevazioni salvate correttamente.")
    nurse.reload()
    expect(nurse.get_by_role("heading", name="Ultime rilevazioni visibili")).to_be_visible()
    records = data(run.get(doctor, f"/patients/{patient['public_id']}/dossier"))["observations"]
    assert records and created
    assert {"8480-6", "8462-4"} <= {row["code"] for row in records}
    print("CLINICAL_CONFIRMATION Doctor draft 201 with correct encounter and reload, finalization 200 with warning; "
          "Nurse review identity, observation 201, reload, and Doctor read-back", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        exercise(browser, playwright.chromium, json.load(sys.stdin))
