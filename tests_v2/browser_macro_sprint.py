"""Chromium demo rehearsal. Successful operations use the real FastAPI server."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from browser_manager_availability import save as save_rule
from browser_mfa import complete_mfa


LANDING = {
    "RECEPTION": "/app/reception/today", "PATIENT": "/app/patient/home", "DOCTOR": "/app/doctor/today",
    "NURSE": "/app/nurse/today", "HEALTH_MANAGER": "/app/manager/organization",
    "AUDITOR": "/app/auditor/audit", "SYSADMIN": "/administration/users",
}


class Rehearsal:
    def __init__(self, browser, config):
        self.browser = browser
        self.config = config
        self.origin = config["origin"]
        origin = urlsplit(self.origin)
        assert origin.scheme == "http" and origin.hostname == "127.0.0.1" and origin.port != 18080
        self.cases = []
        self.open_contexts = []

    def shot(self, page, name):
        root = os.environ.get("SALUS_MACRO1_EVIDENCE")
        if root:
            folder = Path(root) / "screenshots"
            folder.mkdir(exist_ok=True)
            phase = os.environ.get("SALUS_MACRO1_RUN", "local").lower()
            page.screenshot(path=folder / f"{phase}-{name}.png")

    @contextmanager
    def step(self, name, page=None):
        try:
            yield
        except Exception as exc:
            if page:
                self.shot(page, "fail-" + name)
            self.cases.append((name, "FAIL", str(exc)[:650]))
            raise
        else:
            self.cases.append((name, "PASS", ""))
            if page:
                self.shot(page, name)

    def report(self):
        print("MACRO_JOURNEYS " + json.dumps(self.cases, ensure_ascii=False))

    def open(self, actor, width=1440, role=None, timezone="Europe/Rome", fixed_time=None, clock_install=None):
        actual = role or {"SITE_B_RECEPTION": "RECEPTION", "OTHER_PATIENT": "PATIENT", "MANAGED": "NURSE"}.get(actor, actor)
        route = "/patient/login" if actual == "PATIENT" else "/administration/login" if actual == "SYSADMIN" else "/staff/login"
        context = self.browser.new_context(viewport={"width": width, "height": 900 if width > 500 else 844},
                                           timezone_id=timezone, accept_downloads=True)
        self.open_contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(5500)
        if fixed_time:
            page.clock.set_fixed_time(fixed_time)
        elif clock_install:                  # C11: fake timers the caller controls (pause_at / run_for) after the sign-in
            page.clock.install(time=clock_install)
        page.goto(self.origin + route)
        page.locator("#login-email").fill(self.config["accounts"][actor])
        page.locator("#login-password").fill(self.config["password"])
        with page.expect_response(lambda r: r.url.endswith("/api/v2/auth/login")) as login:
            button(page, "Accedi all’amministrazione" if actual == "SYSADMIN" else "Accedi").click()
        assert login.value.status == 200
        # C02 ADR-042: a staff password opens only a pending session; the second factor is completed for real, then the
        # app itself must still bring the signed-in user to the landing page of the role.
        if complete_mfa(page, self.origin, self.config["accounts"][actor], self.config.get("server_now") or self.config.get("reference")):
            page.goto(self.origin + route)
        expect(page).to_have_url(self.origin + LANDING[actual])
        expect(page.locator("main")).to_be_visible()
        session = self.get(page, "/auth/session")
        assert session.json()["data"]["active_role"]["role_code"] == actual
        return page

    def go(self, page, path):
        page.goto(self.origin + path)
        expect(page.locator("main")).to_be_visible()

    def get(self, page, path, **kwargs):
        return page.request.get(self.origin + "/api/v2" + path, **kwargs)

    def post(self, page, path, data=None, etag=None):
        session = self.get(page, "/auth/session").json()["data"]
        headers = {"Origin": self.origin, "X-CSRF-Token": session["csrf_token"]}
        if etag:
            headers["If-Match"] = etag
        return page.request.post(self.origin + "/api/v2" + path, data=data, headers=headers)

    def action(self, page, suffix, callback, status, method="POST"):
        with page.expect_response(lambda r: r.url.endswith(suffix) and r.request.method == method) as event:
            callback()
        return data(event.value, status)


def data(response, status=200):
    assert response.status == status, f"Expected {status}, received {response.status} for {urlsplit(response.url).path}"
    return response.json()["data"] if status in {200, 201, 202} else None


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def acknowledge_identity(dialog):
    """C03-F16 (C10.1 B): the check-in command stays disabled until the operator acknowledges the identity check."""
    confirm = button(dialog, "Registra check-in")
    expect(confirm).to_be_disabled()
    dialog.get_by_label("Ho verificato l’identità del paziente con un documento").check()
    expect(confirm).to_be_enabled()
    return confirm


def fill(page, values):
    for key, value in values.items():
        page.locator(key).fill(value)


def find_slots(test, page, day):
    cfg = test.config
    response = test.get(page, "/availability", params={"service_public_id": cfg["service"],
        "location_public_id": cfg["site"], "date_from": day, "date_to": day})
    assert response.ok
    return response.json()["items"]


def group_reception_patient(test):
    cfg = test.config
    reception, patient = test.open("RECEPTION"), test.open("PATIENT", 390)
    with test.step("A01-reception-patient", reception):
        test.go(reception, "/app/reception/patients/new")
        fill(reception, {"#first-name": "Demo", "#last-name": "Macrosprint", "#dob": "1990-01-01",
                         "#fiscal-code": "QAMACRO111", "#email": "new.macro@demo.example.com"})
        created = test.action(reception, "/api/v2/patients", lambda: button(reception, "Crea paziente").click(), 201)
        patient_id = created["public_id"]
        expect(reception).to_have_url(test.origin + "/app/reception/patients/" + patient_id)
        button(reception, "Modifica").click()
        reception.locator("#phone").fill("+390000000118")
        test.action(reception, "/patients/" + patient_id, lambda: button(reception, "Salva contatti").click(), 200, "PATCH")
        test.go(reception, "/app/reception/patients")
        reception.locator("input[type=search]").first.fill("Macrosprint")
        reception.locator("input[type=search]").first.press("Enter")
        expect(reception.locator("main")).to_contain_text("Macrosprint")
        assert data(test.get(reception, "/patients/" + patient_id))["phone"] == "+390000000118"
    with test.step("A02-patient-empty-to-booked", patient):
        assert not find_slots(test, patient, cfg["empty"])
        assert find_slots(test, patient, cfg["available"])
        test.go(patient, "/app/patient/book")
        patient.locator(".patient-service-choice").first.click()
        expect(patient.locator("#booking-location option")).not_to_have_count(0)
        patient.locator("#booking-location").select_option(cfg["site"])
        patient.locator("#booking-date").fill(cfg["empty"])
        button(patient, "Mostra disponibilità").click()
        expect(patient.get_by_role("heading", name="Nessuna disponibilità")).to_be_visible()
        expect(patient.locator("#booking-date")).to_be_visible()
        patient.locator("#booking-date").fill(cfg["available"])
        button(patient, "Mostra disponibilità").click()
        patient.locator(".patient-slot-row").first.click()
        booked = test.action(patient, "/api/v2/appointments", lambda: button(patient, "Conferma prenotazione").click(), 201)
        patient.get_by_role("link", name="Vedi appuntamento", exact=True).click()
        expect(patient).to_have_url(test.origin + "/app/patient/appointments/" + booked["public_id"])
        assert data(test.get(patient, "/appointments/" + booked["public_id"]))["status"] == "BOOKED"
        other = test.open("OTHER_PATIENT", 390)
        assert test.get(other, "/appointments/" + booked["public_id"]).status == 404
    with test.step("A03-reception-agenda-site", reception):
        test.go(reception, "/app/reception/agenda")
        reception.locator("#agenda-date").fill(cfg["available"])
        reception.locator("#location").select_option(cfg["site"])
        expect(reception.locator(f'a[href^="/app/reception/appointments/{booked["public_id"]}"]').first).to_be_visible()
        other_site = test.open("SITE_B_RECEPTION")
        assert test.get(other_site, "/appointments/" + booked["public_id"]).status == 404
    with test.step("A04-reception-reschedule-cancel", reception):
        identifier = booked["public_id"]
        test.go(reception, "/app/reception/appointments/" + identifier)
        button(reception, "Sposta appuntamento").click()
        later = (date.fromisoformat(cfg["available"]) + timedelta(days=7)).isoformat()
        reception.locator("#reschedule-date").fill(later)
        button(reception, "Cerca nuovi orari").click()
        reception.locator(".slot-button").first.click()
        dialog = reception.get_by_role("dialog")
        dialog.get_by_label("Motivo").fill("QA_RESCHEDULE")
        test.action(reception, "/reschedule", lambda: button(dialog, "Sposta appuntamento").click(), 200)
        assert data(test.get(patient, "/appointments/" + identifier))["starts_at"][:10] == later
        button(reception, "Annulla appuntamento").click()
        dialog.get_by_label("Motivo").fill("QA_CANCEL")
        test.action(reception, "/cancel", lambda: button(dialog, "Annulla appuntamento").click(), 200)
        assert data(test.get(patient, "/appointments/" + identifier))["status"] == "CANCELLED"


def prepare_encounter(test, reception, doctor):
    test.go(reception, "/app/reception/appointments/" + test.config["booked"])
    button(reception, "Registra check-in").click()
    dialog = reception.get_by_role("dialog")
    # C03-F16: the operator must acknowledge the identity check before the command is available.
    expect(button(dialog, "Registra check-in")).to_be_disabled()
    dialog.get_by_label("Ho verificato l’identità del paziente con un documento").check()
    checked = test.action(reception, "/check-in",
                          lambda: button(dialog, "Registra check-in").click(), 200)
    eid = checked["encounter"]["public_id"]
    test.go(doctor, "/app/doctor/encounters/" + eid)
    test.action(doctor, "/start", lambda: button(doctor, "Avvia accesso").click(), 200)
    assigned = test.post(doctor, f"/encounters/{eid}/participants",
                         {"staff_public_id": test.config["nurse"], "task_scope": "VITAL_SIGNS"})
    return eid, data(assigned, 201)["public_id"], assigned.headers["etag"]


def fill_observation(page, value):
    page.get_by_text("Altri parametri disponibili", exact=True).click()
    extra = page.locator('select[name="extra_code"]')
    expect(extra).to_be_visible()
    extra.select_option(index=1)
    page.locator('input[name="extra_value"]').fill(value)


def save_observations(page):
    button(page, "Salva rilevazioni").click()
    if page.evaluate("matchMedia('(max-width:47.99rem)').matches"):
        review = page.get_by_role("dialog", name="Controlla le rilevazioni")
        button(review, "Conferma registrazione").click()


def group_clinical(test):
    reception, doctor, nurse = test.open("RECEPTION"), test.open("DOCTOR"), test.open("NURSE", 390)
    with test.step("B01-check-in-start-assignment", doctor):
        eid, participant, participant_etag = prepare_encounter(test, reception, doctor)
        encounter = data(test.get(doctor, "/encounters/" + eid))
        pid = encounter["patient"]["public_id"]
        test.go(nurse, "/app/nurse/accesses")
        expect(nurse.locator("main")).to_be_visible()
        assert test.get(nurse, "/encounters/" + eid).status == 200
        assert test.get(reception, "/patients/" + pid + "/dossier").status == 403
    with test.step("B02-nurse-observation-doctor-readback", nurse):
        test.go(nurse, f"/app/nurse/encounters/{eid}/observations")
        fill_observation(nurse, "123")
        observation = test.action(nurse, "/observations", lambda: save_observations(nurse), 201)
        expect(nurse.locator(".nurse-message")).to_contain_text("salvata")
        test.go(doctor, "/app/doctor/encounters/" + eid)
        rows = data(test.get(doctor, "/patients/" + pid + "/dossier"))["observations"]
        assert any(row["public_id"] == observation["public_id"] for row in rows)
    with test.step("B03-draft-finalize-amend", doctor):
        test.go(doctor, f"/app/doctor/encounters/{eid}/report")
        doctor.locator('textarea[name="body"]').fill("Bozza sintetica macro sprint.")
        report = test.action(doctor, "/reports", lambda: button(doctor, "Crea bozza").click(), 201)["public_id"]
        url = "/app/doctor/reports/" + report
        expect(doctor).to_have_url(test.origin + url)
        doctor.locator('textarea[name="body"]').fill("Versione finale sintetica.")
        test.action(doctor, "/draft", lambda: button(doctor, "Salva bozza").click(), 200, "PATCH")
        # R01-A: the finalization right after the save carries the version just saved (before, it ended in a 412).
        # C05 D-C05-04: finalization and completion are confirmed explicitly; D-20: amendment reasons are a closed list.
        button(doctor, "Finalizza referto").click()
        test.action(doctor, "/finalize", lambda: button(
            doctor.get_by_role("dialog", name="Finalizzare il referto?"), "Finalizza").click(), 200)
        expect(doctor.get_by_role("link", name="Crea correzione", exact=True)).to_be_visible()
        before = data(test.get(doctor, "/reports/" + report))["versions"]
        doctor.get_by_role("link", name="Crea correzione", exact=True).click()
        doctor.locator('select[name="reason_code"]').select_option("CLINICAL_CORRECTION")
        fill(doctor, {'textarea[name="body"]': "Rettifica sintetica."})
        test.action(doctor, "/amendments", lambda: button(doctor, "Crea correzione").click(), 201)
        expect(doctor).to_have_url(test.origin + url)
        after = data(test.get(doctor, "/reports/" + report))
        assert after["status"] == "AMENDED" and after["versions"][:-1] == before
    with test.step("B04-document-patient-and-audit", doctor):
        pdf = bytes.fromhex(test.config["pdf"])
        document = test.action(doctor, "/documents", lambda: doctor.locator('input[type="file"]').set_input_files(
            {"name": "macro-sintetico.pdf", "mimeType": "application/pdf", "buffer": pdf}), 201)["public_id"]
        assert test.get(doctor, f"/documents/{document}/content").body() == pdf
        patient, other = test.open("PATIENT", 390), test.open("OTHER_PATIENT", 390)
        test.go(patient, "/app/patient/reports/" + report)
        expect(patient.locator("main")).to_contain_text("Rettifica sintetica.")
        assert test.get(patient, f"/documents/{document}/content").body() == pdf
        assert test.get(other, f"/documents/{document}/content").status == 404
        auditor = test.open("AUDITOR")
        audit = test.get(auditor, "/audit-events", params={"target_public_id": report})
        assert audit.ok and {"REPORT_FINALIZED", "REPORT_AMENDED"} <= {x["event_code"] for x in audit.json()["items"]}
    with test.step("B05-task-end-encounter-completion", doctor):
        ended = test.post(doctor, f"/encounter-participants/{participant}/end", etag=participant_etag)
        data(ended)
        denied = test.get(nurse, "/encounters/" + eid)
        assert denied.status == 404, f"Encounter visibility after end: {denied.status}"
        test.go(doctor, "/app/doctor/encounters/" + eid)
        button(doctor, "Completa accesso").click()
        test.action(doctor, "/complete", lambda: button(
            doctor.get_by_role("dialog", name="Completare l’accesso?"), "Completa accesso").click(), 200)
        assert data(test.get(doctor, "/encounters/" + eid))["status"] == "COMPLETED"


def group_admin_governance(test):
    cfg = test.config
    admin = test.open("SYSADMIN", 390)
    with test.step("C01-admin-provision", admin):
        test.go(admin, "/administration/users/new")
        fill(admin, {"#staff-first-name": "Demo", "#staff-last-name": "Operatore",
                     "#staff-email": "operatore.macro@demo.example.com", "#staff-code": "QA-NEW"})
        admin.locator("#staff-role").select_option("RECEPTION")
        admin.locator("#staff-organization").select_option(cfg["org"])
        admin.locator("#staff-location").select_option(cfg["site"])
        invited = test.action(admin, "/admin/staff-accounts", lambda: button(admin, "Crea account").click(), 201)
        expect(admin.get_by_role("heading", name="Account creato")).to_be_visible()
        assert data(test.get(admin, "/admin/users/" + invited["public_id"]))["status"] == "INVITED"
    with test.step("C02-admin-session-lifecycle", admin):
        managed = test.open("MANAGED")
        users = test.get(admin, "/admin/users", params={"q": cfg["accounts"]["MANAGED"]})
        user = users.json()["items"][0]["public_id"]
        detail = "/administration/users/" + user
        test.go(admin, detail)
        admin.get_by_label("Motivo della modifica").select_option("ADMIN_REQUEST")
        button(admin, "Sospendi account").click()
        test.action(admin, "/status", lambda: button(admin.get_by_role("dialog"), "Conferma").click(), 200, "PATCH")
        assert test.get(managed, "/auth/session").status == 401
        admin.get_by_label("Motivo della modifica").select_option("ADMIN_REQUEST")
        button(admin, "Riattiva account").click()
        test.action(admin, "/status", lambda: button(admin.get_by_role("dialog"), "Conferma").click(), 200, "PATCH")
        active = test.open("MANAGED")
        test.go(admin, detail + "/assignment")
        admin.locator("#assignment-role").select_option("RECEPTION")
        admin.locator("#assignment-org").select_option(cfg["org"])
        admin.locator("#assignment-location").select_option(cfg["alternate"])
        admin.locator("#assignment-reason").fill("QA_REASSIGN")
        test.action(admin, "/roles", lambda: button(admin, "Conferma riassegnazione").click(), 201)
        assert test.get(active, "/auth/session").status == 401
        assignment = data(test.get(admin, "/admin/users/" + user))["assignment"]
        assert (assignment["role_code"], assignment["location_public_id"]) == ("RECEPTION", cfg["alternate"])
        moved = test.open("MANAGED", role="RECEPTION")
        test.go(admin, detail)
        button(admin, "Revoca tutte le sessioni").click()
        test.action(admin, "/sessions/revoke", lambda: button(admin.get_by_role("dialog"), "Revoca tutte").click(), 204)
        assert test.get(moved, "/auth/session").status == 401


def group_manager_catalog(test):
    cfg = test.config
    manager = test.open("HEALTH_MANAGER")
    with test.step("C03-manager-catalogs", manager):
        for path in ("organization", "locations-rooms", "staff", "services", "practitioners",
                     "availability", "care-relationships"):
            test.go(manager, "/app/manager/" + path)
            expect(manager.locator("main h1")).to_be_visible()
        test.go(manager, "/app/manager/availability")
        expect(manager.get_by_role("region", name="Regole configurate")).to_be_visible()
        assert test.get(manager, "/governance/availability-rules", params={"kind": "template"}).json()["total"] >= 1
        manager.get_by_label("Sede", exact=True).select_option(cfg["site"])
        manager.get_by_label("Professionista", exact=True).select_option(cfg["doctor"])
        manager.get_by_label("Prestazione", exact=True).select_option(cfg["service"])
        manager.get_by_label("Giorno della settimana", exact=True).select_option(str(date.fromisoformat(cfg["available"]).weekday()))
        manager.get_by_label("Ora di inizio").fill("15:00")
        manager.get_by_label("Ora di fine").fill("19:00")
        manager.get_by_label("Valido dal").fill(cfg["available"])
        manager.get_by_label("Valido fino al").fill(cfg["available"])
        saved = save_rule(manager, "availability-templates").json()["data"]
        expect(manager.locator(f'[data-rule-id="{saved["public_id"]}"]')).to_be_visible()
    # C07 DEC-C07-15/03: the C04 characterization recorded duplicates and overlaps accepted (201) with a free reason code.
    # The approved contract refuses them (409 CARE_RELATIONSHIP_CONFLICT) and accepts only the closed create reasons;
    # the other-site 404, the revoke and the listing assertions are kept, and a revoked relationship no longer blocks.
    # C07 final closure (user approvals 2026-12-14): explicit activation (NOW: the server clock sets the start; a past
    # start is refused) and a closed list of revocation reasons (the former free "QA_END" is now refused with 422).
    with test.step("C07-longitudinal-duplicate-refused", manager):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        end = now + timedelta(days=30)
        path = "/care-relationships/longitudinal"
        command = {"activation": "NOW", "patient_public_id": cfg["linked_patient"], "practitioner_public_id": cfg["doctor"],
                   "location_public_id": cfg["site"], "valid_until": end.isoformat(), "reason_code": "CONTINUITY_OF_CARE"}
        assert test.post(manager, path, {**command, "location_public_id": cfg["alternate"]}).status == 404
        assert test.post(manager, path, {**command, "reason_code": "QA_CONTINUITY"}).status == 422
        assert test.post(manager, path, {**command, "activation": "SCHEDULED", "valid_from": (now - timedelta(hours=1)).isoformat()}).status == 422
        first = data(test.post(manager, path, command), 201)
        refused = [test.post(manager, path, payload) for payload in (
            command, {**command, "activation": "SCHEDULED", "valid_from": (now + timedelta(days=1)).isoformat()},
        )]
        assert [(r.status, r.json()["code"]) for r in refused] == [(409, "CARE_RELATIONSHIP_CONFLICT")] * 2
        etag = f'"care-relationship:{first["public_id"]}:{first["version"]}"'
        assert test.post(manager, f'/care-relationships/{first["public_id"]}/revoke', {"reason_code": "QA_END"}, etag=etag).status == 422
        revoked = test.post(manager, f'/care-relationships/{first["public_id"]}/revoke', {"reason_code": "END_OF_CARE"},
                            etag=etag)
        assert data(revoked)["status"] == "REVOKED"
        after_revoke = data(test.post(manager, path, command), 201)
        ids = {first["public_id"], after_revoke["public_id"]}
        assert len(ids) == 2
        listing = test.get(manager, "/governance/care-relationships").json()["items"]
        assert {row["status"] for row in listing if row["public_id"] in ids} == {"ACTIVE", "REVOKED"}
        print("MACRO_LONGITUDINAL", json.dumps({"exact_duplicate": "409", "overlap": "409", "free_reason": "422",
                                               "after_revoke": "201", "distinct_ids": len(ids), "other_site": "404"}))


def group_auditor(test):
    auditor = test.open("AUDITOR", 390)
    with test.step("D01-auditor-filter-export", auditor):
        test.go(auditor, "/app/auditor/audit")
        expect(auditor.locator("main h1")).to_be_visible()
        auditor.locator(".gov-audit-filters summary").click()
        button(auditor, "Filtra").click()
        test.go(auditor, "/app/auditor/exports")
        button(auditor, "Esporta JSON").click()
        dialog = auditor.get_by_role("dialog")
        dialog.locator("textarea, input[name=reason], input[name=reason_code]").first.fill("QA_MACRO_EXPORT")
        with auditor.expect_download() as downloaded:
            button(dialog, "Esporta JSON").click()
        payload = json.loads(downloaded.value.path().read_text(encoding="utf-8"))
        assert isinstance(payload, dict)
        assert not re.search(r'"(?:password_hash|medical_body|csrf_token)"', json.dumps(payload))
    with test.step("D02-direct-url-and-logout", auditor):
        assert test.get(auditor, "/reports/" + test.config["foreign_report"]).status in {403, 404}
        test.go(auditor, "/administration/users")
        expect(auditor).to_have_url(test.origin + LANDING["AUDITOR"])
        assert test.post(auditor, "/auth/logout").status == 204
        assert test.get(auditor, "/auth/session").status == 401


def nurse_lost_acknowledgement(test):
    reception, doctor, nurse = test.open("RECEPTION"), test.open("DOCTOR"), test.open("NURSE", 390)
    eid, _participant, _etag = prepare_encounter(test, reception, doctor)
    patient = data(test.get(doctor, "/encounters/" + eid))["patient"]["public_id"]
    test.go(nurse, f"/app/nurse/encounters/{eid}/observations")
    fill_observation(nurse, "127")
    actual = []

    def lose_response(route):
        response = route.fetch()
        actual.append(response.status)
        route.abort("internetdisconnected")

    nurse.route("**/api/v2/encounters/*/observations", lose_response, times=1)
    save_observations(nurse)
    notice = nurse.locator(".nurse-message")
    expect(notice).to_be_visible()
    assert actual == [201]
    dossier = data(test.get(doctor, f"/patients/{patient}/dossier"))
    rows = [row for row in dossier["observations"] if row.get("value_numeric") is not None
            and Decimal(str(row["value_numeric"])) == Decimal("127")]
    assert len(rows) == 1
    print("NURSE_ACK_LOSS", json.dumps({"upstream_status": actual[0], "persisted": len(rows),
                                       "ui_feedback": notice.inner_text()}, ensure_ascii=False))
    test.shot(nurse, "nurse-ack-loss")
    expect(notice).to_contain_text("Esito non confermato")
    expect(button(nurse, "Salva rilevazioni")).to_be_disabled()
    nurse.route("**/api/v2/encounters/" + eid, lambda route: route.abort("internetdisconnected"), times=1)
    button(nurse, "Rileggi le rilevazioni").click()
    expect(notice).to_contain_text("Rilettura non riuscita")
    expect(nurse.locator('input[name="extra_value"]')).to_have_value("127")
    expect(button(nurse, "Salva rilevazioni")).to_be_disabled()
    button(nurse, "Rileggi le rilevazioni").click()
    expect(nurse.locator(".nurse-recent")).to_contain_text("127")
    assert actual == [201]


def reception_civil_day(test):
    now = datetime.fromisoformat(test.config["browser_now"])
    day = test.config["civil_day"]
    for browser_zone in ("Asia/Tokyo", "America/New_York"):
        reception = test.open("RECEPTION", timezone=browser_zone, fixed_time=now)
        available = find_slots(test, reception, day)
        assert available, "The Rome civil day must contain real bookable slots"
        test.go(reception, "/app/reception/book")
        picker = reception.locator("#booking-date")
        expect(picker).to_be_visible()
        print("RECEPTION_CIVIL_DAY", json.dumps({"browser_zone": browser_zone, "rome_day": day,
              "booking_min": picker.get_attribute("min"), "booking_date": picker.input_value(),
              "real_slots": len(available)}))
        test.shot(reception, "calendar-" + browser_zone.split("/")[-1])
        expect(picker).to_have_value(day)
        expect(picker).to_have_attribute("min", day)
        test.go(reception, "/app/reception/appointments/" + test.config["booked"])
        button(reception, "Sposta appuntamento").click()
        date_input = reception.locator("#reschedule-date")
        expect(date_input).to_have_attribute("min", day)
        date_input.fill(day)
        button(reception, "Cerca nuovi orari").click()
        expect(reception.locator(".slot-button").first).to_be_visible()


def patient_profile(test):
    mobile = test.open("PATIENT", 390)
    desktop = test.open("PATIENT", 1440)
    path = "/app/patient/profile"
    for page in (mobile, desktop):
        test.go(page, path)
        expect(page.get_by_role("heading", name="Contatti")).to_be_visible()
    phone = "+390000000913"
    mobile.locator("#profile-phone").fill(phone)
    test.action(mobile, "/api/v2/patients/me", lambda: button(mobile, "Salva modifiche").click(), 200, "PATCH")
    expect(mobile.get_by_text("Recapiti aggiornati.", exact=True)).to_be_visible()
    mobile.reload()
    expect(mobile.locator("#profile-phone")).to_have_value(phone)
    desktop.locator("#profile-phone").fill("+390000000914")
    test.action(desktop, "/api/v2/patients/me", lambda: button(desktop, "Salva modifiche").click(), 412, "PATCH")
    expect(desktop.get_by_text("I tuoi dati sono stati modificati in un’altra scheda o sessione.", exact=True)).to_be_visible()
    test.shot(desktop, "patient-profile-conflict")
    button(desktop, "Rivedi dati").click()
    expect(desktop.locator("#profile-phone")).to_have_value(phone)
    assert data(test.get(desktop, "/patients/me"))["phone"] == phone
    print("PROFILE persisted-after-refresh, stale-412, explicit-refresh", flush=True)


def privacy_publication(test):
    manager = test.open("ORG_MANAGER", 1440, role="HEALTH_MANAGER")   # C07 DEC-C07-01: organization-wide publication
    patient = test.open("PATIENT", 390)
    other = test.open("OTHER_PATIENT", 390)
    previous = data(test.get(patient, "/privacy/notices/current"))
    foreign = data(test.get(other, "/privacy/notices/current"))
    version = "MS1-QA-02"
    content = "Testo informativa sintetica per il collaudo."

    test.go(manager, "/app/manager/privacy")
    manager.get_by_role("button", name="Nuova versione", exact=False).click()
    dialog = manager.get_by_role("dialog")
    dialog.locator('[name="version_code"]').fill(version)
    dialog.locator('[name="title"]').fill("Informativa sintetica QA")
    dialog.locator('[name="body"]').fill(content)
    draft = test.action(manager, "/api/v2/privacy/notices", lambda: button(dialog, "Crea bozza").click(), 201)
    assert draft["status"] == "DRAFT"
    assert data(test.get(patient, "/privacy/notices/current")) == previous
    row = manager.get_by_role("row").filter(has_text=version)
    button(row, "Apri").click()
    published = test.action(
        manager, f"/api/v2/privacy/notices/{draft['public_id']}/publish",
        lambda: (button(manager, "Pubblica questa bozza").click(),
                 button(manager.get_by_role("dialog", name=f"Pubblicare la versione {version}?"), "Pubblica versione").click()), 200,
    )   # C07-T7 / DEC-C07-16: publication now asks for an explicit confirmation naming the version in force
    assert published["status"] == "PUBLISHED"
    expect(row).to_contain_text("Pubblicata")
    if previous is not None:
        expect(manager.get_by_role("row").filter(has_text=previous["version_code"])).to_contain_text("Superata")
    current = data(test.get(patient, "/privacy/notices/current"))
    assert current["version_code"] == version and current["body"] == content
    assert data(test.get(other, "/privacy/notices/current")) == foreign
    test.go(patient, "/app/patient/privacy")
    expect(patient.locator(".patient-privacy-notice__body")).to_have_text(content)
    print("PRIVACY draft-201, publish-200, historical-retirement, tenant-isolation, patient-content", flush=True)
    test.shot(patient, "patient-privacy-publication")
    expect(patient.get_by_text(f"Versione {version}", exact=True)).to_be_visible()
    link = button(patient, "Leggi informativa")
    link.focus()
    link.press("Enter")
    expect(patient.get_by_role("dialog", name="Informativa privacy")).to_contain_text(content)
    patient.keyboard.press("Escape")
    expect(link).to_be_focused()
    print("PRIVACY published-version-visible, keyboard-dialog", flush=True)


def privacy_history(test):
    incorrect = []
    for zone in ("Europe/Rome", "America/New_York"):
        patient = test.open("PATIENT", 390, timezone=zone)
        response = test.get(patient, "/patients/me/consents")
        assert response.ok
        row = next(item for item in response.json()["items"] if item["notice_version"] == "MS1-QA-HISTORY")
        assert datetime.fromisoformat(row["recorded_at"]) == datetime.fromisoformat("2019-01-07T23:30:00+00:00")
        test.go(patient, "/app/patient/privacy")
        history = patient.get_by_role("row").filter(has_text="Informativa MS1-QA-HISTORY")
        expect(history).to_be_visible()
        date = history.get_by_role("cell").first.inner_text()
        print(f"PRIVACY_HISTORY {zone}: API {row['recorded_at']}, UI {date}", flush=True)
        if date != "8 gen 2019":
            incorrect.append((zone, date))
    assert not incorrect, f"Expected the recorded civil day in Rome: {incorrect}"


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        test = Rehearsal(browser, json.load(sys.stdin))
        try:
            if sys.argv[1] == "nurse-loss":
                nurse_lost_acknowledgement(test)
            elif sys.argv[1] == "civil-day":
                reception_civil_day(test)
            elif sys.argv[1] == "profile":
                patient_profile(test)
            elif sys.argv[1] == "privacy-publication":
                privacy_publication(test)
            elif sys.argv[1] == "privacy-history":
                privacy_history(test)
            else:
                failures = []
                for group in (group_reception_patient, group_clinical, group_admin_governance,
                              group_manager_catalog, group_auditor):
                    try:
                        group(test)
                    except Exception as exc:
                        failures.append(group.__name__)
                        test.cases.append((group.__name__, "GROUP_STOPPED", str(exc)[:650]))
                test.report()
                assert not failures, failures
        finally:
            browser.close()
