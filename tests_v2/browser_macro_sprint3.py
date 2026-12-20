"""Browser actions use the existing Salus UI served over loopback."""

from pathlib import Path
from hashlib import sha256
import json
import os
import sys
from time import monotonic, sleep

from playwright.sync_api import expect, sync_playwright

from browser_macro_sprint import Rehearsal, acknowledge_identity, button, data, fill
from browser_mfa import complete_mfa


class SprintBrowser(Rehearsal):
    def shot(self, page, name):
        folder = Path(os.environ["SALUS_MACRO1_EVIDENCE"]) / "screenshots"
        folder.mkdir(exist_ok=True)
        phase = os.environ.get("SALUS_MACRO1_RUN", "local").lower()
        page.screenshot(path=folder / f"{phase}-{name}.png", animations="disabled")


def doctor_workflow(test):
    cfg = test.config
    reception = test.open("RECEPTION")
    doctor = test.open("DOCTOR", 390)
    nurse = test.open("NURSE")
    page_errors = []
    doctor.on("pageerror", lambda error: page_errors.append(str(error)))
    test.go(reception, "/app/reception/appointments/" + cfg["booked"])
    button(reception, "Registra check-in").click()
    confirm = acknowledge_identity(reception.get_by_role("dialog"))
    checked = test.action(reception, "/check-in", confirm.click, 200)
    eid = checked["encounter"]["public_id"]
    path = "/app/doctor/encounters/" + eid
    test.go(doctor, path)
    button(doctor, "Avvia accesso").click()
    expect(button(doctor, "Completa accesso")).to_be_visible()
    doctor.evaluate("document.fonts.ready")
    for width, height in ((320, 720), (390, 844), (768, 1024), (1440, 900)):
        doctor.set_viewport_size({"width": width, "height": height})
        test.shot(doctor, f"doctor-encounter-{width}")
        assert doctor.evaluate("document.documentElement.scrollWidth <= innerWidth")
    doctor.set_viewport_size({"width": 390, "height": 844})
    doctor.emulate_media(reduced_motion="reduce")
    panel = doctor.get_by_role("region", name="Attività infermieristiche")
    expect(panel.get_by_role("combobox", name="Infermiere")).to_be_visible(timeout=3000)
    dimensions = []
    for width, height in ((320, 720), (360, 800), (390, 844), (768, 1024),
                          (1024, 768), (1440, 900), (1920, 1080)):
        doctor.set_viewport_size({"width": width, "height": height})
        dimensions.append(panel.evaluate("""panel => ({
          viewport: innerWidth, height: innerHeight, document: document.documentElement.scrollWidth,
          width: panel.clientWidth, contents: panel.scrollWidth
        })"""))
        row = dimensions[-1]
        assert row["document"] <= row["viewport"] and row["contents"] <= row["width"] + 1
    doctor.set_viewport_size({"width": 390, "height": 844})
    panel.scroll_into_view_if_needed()
    test.shot(doctor, "d03-empty")
    candidates_path = f"/encounters/{eid}/participant-options"
    assignments_path = f"/encounters/{eid}/participants"
    result = test.get(doctor, candidates_path).json()
    assert result["total"] == 1
    assert result["items"] == [{"staff_public_id": cfg["nurse"], "display_name": "Nora Sintetica"}]
    assert test.get(nurse, candidates_path).status == 403
    assert test.get(reception, assignments_path).status == 403
    foreign = test.open("OTHER_DOCTOR", role="DOCTOR")
    assert test.get(foreign, candidates_path).status == 404
    assert test.get(foreign, assignments_path).status == 404
    assert test.get(doctor, candidates_path.replace(eid, "00000000-0000-0000-0000-000000000000")).status == 404
    assert test.get(nurse, "/encounters/" + eid).status == 404
    panel.get_by_label("Infermiere").select_option(cfg["nurse"])
    panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
    assignment = test.action(doctor, assignments_path, lambda: button(panel, "Assegna attività").click(), 201)
    expect(panel.get_by_role("listitem")).to_contain_text("Nora Sintetica")
    assert [row["public_id"] for row in test.get(doctor, assignments_path).json()["items"]] == [assignment["public_id"]]
    test.go(nurse, "/app/nurse/encounters/" + eid)
    expect(nurse.get_by_text("Indicazioni per l’attività")).to_be_visible()
    doctor.reload()
    panel.get_by_role("button", name="Termina attività").focus()
    expect(panel.get_by_role("button", name="Termina attività")).to_be_focused()
    test.shot(doctor, "d03-assigned")
    panel.get_by_role("button", name="Termina attività").press("Enter")
    dialog = doctor.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Terminare l’attività infermieristica?")).to_be_visible()
    test.shot(doctor, "d03-confirm")
    endpoint = "/encounter-participants/" + assignment["public_id"] + "/end"
    assert test.post(nurse, endpoint, etag='"encounter-participant:' + assignment["public_id"] + ':1"').status == 403
    with doctor.expect_response(lambda r: r.url.endswith(endpoint)) as ended:
        button(dialog, "Termina attività").click()
    assert ended.value.status == 200 and ended.value.request.headers.get("if-match")
    expect(panel.get_by_text("Nessuna attività infermieristica attiva.")).to_be_visible()
    expect(panel.get_by_role("heading")).to_be_focused()
    assert test.get(nurse, "/encounters/" + eid).status == 404
    test.shot(doctor, "d03-ended")
    audit = test.get(test.open("AUDITOR"), "/audit-events", params={"target_public_id": eid})
    assert {"ENCOUNTER_PARTICIPANT_ASSIGNED", "ENCOUNTER_PARTICIPANT_ENDED"} <= {
        item["event_code"] for item in audit.json()["items"]
    }
    assert not page_errors, page_errors
    evidence = Path(os.environ["SALUS_MACRO1_EVIDENCE"])
    phase = os.environ.get("SALUS_MACRO1_RUN", "local").lower()
    result = {"geometry": dimensions, "accessible_tree": panel.aria_snapshot()}
    axe = os.environ.get("SALUS_MS3_AXE")
    if axe:
        doctor.add_script_tag(path=axe)
        result["axe"] = doctor.evaluate("""async () => {
          const v = await axe.run({include:[['section[aria-labelledby="nurse-assignments-title"]']]},
              {runOnly: {type:'tag', values:['wcag2a','wcag2aa','wcag21aa']}});
          return {version:axe.version, violations:v.violations.map(({id,impact,nodes})=>({id,impact,targets:nodes.map(n=>n.target)})),
            incomplete:v.incomplete.map(({id})=>id), passes:v.passes.map(({id})=>id)};
        }""")
        result["axe"]["sha256"] = sha256(Path(axe).read_bytes()).hexdigest()
        assert not result["axe"]["violations"], result["axe"]["violations"]
    (evidence / f"{phase}-d03-accessibility.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("MS3_DOCTOR UI 201 + 200, scoped lists, refresh, keyboard, If-Match, audit, revoked 404")


def mailbox(config, kind, recipient):
    folder = Path(config["mailbox"])
    deadline = monotonic() + 5
    while monotonic() < deadline:
        for entry in folder.glob(kind + "-*.txt"):
            data = dict(line.split("=", 1) for line in entry.read_text(encoding="utf-8").splitlines() if "=" in line)
            if data.get("recipient") == recipient:
                return data["token"]
        sleep(.05)
    raise AssertionError("Private synthetic delivery missing")


def identity_workflow(test):
    cfg = test.config
    admin = test.open("SYSADMIN", 390)
    test.go(admin, "/administration/users/new")
    staff_email = "staff.macro3@demo.example.com"
    fill(admin, {"#staff-first-name": "Demo", "#staff-last-name": "Operatore",
                 "#staff-email": staff_email, "#staff-code": "QA-MS3"})
    admin.locator("#staff-role").select_option("RECEPTION")
    admin.locator("#staff-organization").select_option(cfg["org"])
    admin.locator("#staff-location").select_option(cfg["site"])
    created = test.action(admin, "/admin/staff-accounts", lambda: button(admin, "Crea account").click(), 201)
    assert created["delivery_succeeded"]
    expect(admin.get_by_role("heading", name="Account creato")).to_be_visible()
    test.shot(admin, "identity-staff-created")
    print("MS3_IDENTITY staff-invite-201", flush=True)

    staff_password = "Qa macro3 first access 2026!"
    reset_password = "Qa macro3 reset access 2026!"
    staff = test.browser.new_page(viewport={"width": 390, "height": 844})

    def code_form(context, mode, token, password, status, page=staff):
        page.goto(test.origin + f"/{context}/{mode}")
        endpoint = "/auth/invitations/activate" if mode == "activate" else "/auth/password-reset"
        page.locator("#action-token").fill(token)
        page.locator("#action-password").fill(password)
        page.locator("#action-password-confirm").fill(password)
        with page.expect_response(lambda r: r.url.endswith(endpoint)) as event:
            page.locator("main button[type=submit]").click()
        assert event.value.status == status
        if status >= 400:
            page.locator("#action-token").fill("")

    def login(context, email, password, page=staff, status=200):
        page.goto(test.origin + f"/{context}/login")
        page.locator("#login-email").fill(email)
        page.locator("#login-password").fill(password)
        with page.expect_response(lambda r: r.url.endswith("/api/v2/auth/login")) as event:
            button(page, "Accedi").click()
        assert event.value.status == status

    token = mailbox(cfg, "staff-invitation", staff_email)
    code_form("staff", "activate", token, staff_password, 204)
    print("MS3_IDENTITY activation-204", flush=True)
    replay = test.browser.new_page()
    code_form("staff", "activate", token, staff_password, 400, replay)
    print("MS3_IDENTITY token-reuse-400", flush=True)
    login("staff", staff_email, staff_password)
    # C10.1 B (was: landing right after the password). C02 ADR-042: a new staff account opens a pending session and
    # must enrol a real TOTP factor ("Proteggi il tuo account") before the role landing. Nothing is bypassed.
    assert test.get(staff, "/auth/session").json()["data"]["mfa_state"] == "ENROLLMENT"
    assert complete_mfa(staff, test.origin, staff_email, cfg.get("server_now"))
    staff.goto(test.origin + "/staff/login")
    expect(staff).to_have_url(test.origin + "/app/reception/today")
    print("MS3_IDENTITY activation-login-replay", flush=True)
    replay.goto(test.origin + "/staff/recovery")
    replay.locator("#action-email").fill(staff_email)
    with replay.expect_response(lambda r: r.url.endswith("/auth/password-recovery")) as response:
        replay.locator("main button[type=submit]").click()
    assert response.value.status == 202
    reset = mailbox(cfg, "password-reset", staff_email)
    code_form("staff", "reset", reset, reset_password, 204, replay)
    code_form("staff", "reset", reset, reset_password, 400, replay)
    assert test.get(staff, "/auth/session").status == 401
    login("staff", staff_email, staff_password, status=401)
    login("staff", staff_email, reset_password)
    # The factor survives the password reset: the second factor is asked again (one-time recovery code, see browser_mfa).
    assert complete_mfa(staff, test.origin, staff_email, cfg.get("server_now"))
    assert test.get(staff, "/auth/session").json()["data"]["mfa_state"] == "SATISFIED"
    print("MS3_IDENTITY password-reset-and-session-revoked", flush=True)
    test.go(admin, "/administration/users/" + created["public_id"])
    button(admin, "Revoca tutte le sessioni").click()
    admin_dialog = admin.get_by_role("dialog")
    test.action(admin, "/sessions/revoke", lambda: button(admin_dialog, "Revoca tutte").click(), 204)
    assert test.get(staff, "/auth/session").status == 401
    print("MS3_IDENTITY sysadmin-revoke-204", flush=True)

    reception = test.open("RECEPTION", 390)
    test.go(reception, "/app/reception/patients/new")
    patient_email = "patient.macro3@demo.example.com"
    fill(reception, {"#first-name": "Demo", "#last-name": "Portale", "#dob": "1990-01-01",
                     "#fiscal-code": "QAMACRO333", "#email": patient_email})
    patient_id = test.action(reception, "/api/v2/patients", lambda: button(reception, "Crea paziente").click(), 201)["public_id"]
    expect(reception).to_have_url(test.origin + "/app/reception/patients/" + patient_id)
    # C10.1 B (was: "Reinvia invito"). C03 8e59ee0: a patient without portal access gets "Invia invito"; after the
    # delivery the card shows "Invito inviato" and the button becomes "Reinvia invito".
    expect(reception.locator(".reception-portal-card")).to_contain_text("Nessun accesso al portale")
    expect(button(reception, "Reinvia invito")).to_have_count(0)
    invited = test.action(reception, "/portal-invitations", lambda: button(reception, "Invia invito").click(), 202)
    assert invited["delivery_succeeded"]
    expect(reception.locator(".reception-portal-card")).to_contain_text("Invito inviato")
    expect(button(reception, "Reinvia invito")).to_be_visible()
    patient = test.browser.new_page(viewport={"width": 390, "height": 844})
    code_form("patient", "activate", mailbox(cfg, "patient-invitation", patient_email), staff_password, 204, patient)
    login("patient", patient_email, staff_password, patient)
    assert data(test.get(patient, "/patients/me"))["public_id"] == patient_id
    print("MS3_IDENTITY reception-invite-patient-activation-own", flush=True)
    expect(reception.get_by_role("heading", name="Accesso portale")).to_be_visible()
    assert not reception.get_by_role("button", name="Raccogli consenso").count()
    test.go(patient, "/app/patient/privacy")
    # C10.1 B (was: name="Privacy", not exact). The page now also has the h2 "Informativa privacy", so the inexact name
    # matched two headings (strict mode); the page title is the h1 "Privacy".
    expect(patient.get_by_role("heading", name="Privacy", exact=True, level=1)).to_be_visible()
    assert test.get(patient, "/patients/me/consents").ok
    assert test.get(patient, "/patients/me/access-log").ok
    test.shot(patient, "patient-privacy")
    print("MS3_IDENTITY patient-privacy-own-read", flush=True)
    # C10.1 B (was: "Revoca accesso" on the page loaded before the activation). C03/C04: the Reception card shows the state
    # read when the page was loaded ("Invito inviato", "Ritira invito"); after the patient activated the account in another
    # session the page is reloaded and shows "Accesso attivo" with "Revoca accesso".
    reception.reload()
    expect(reception.locator(".reception-portal-card")).to_contain_text("Accesso attivo")
    button(reception, "Revoca accesso").click()
    portal = test.action(reception, "/portal-link/revoke",
                         lambda: button(reception.get_by_role("dialog"), "Revoca accesso").click(), 200)
    assert portal["status"] == "REVOKED"
    assert test.get(patient, "/auth/session").status == 401
    print("MS3_IDENTITY reception-revoke-patient-200", flush=True)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        with playwright.chromium.launch() as browser:
            {"doctor": doctor_workflow, "identity": identity_workflow}[sys.argv[1]](
                SprintBrowser(browser, json.load(sys.stdin))
            )
