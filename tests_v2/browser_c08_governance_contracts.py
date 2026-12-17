"""C08-E (FE-81, ARC-11) administrative commands of the Health Manager: production modules and CSS in a real Chromium, with
the recording fake API of the C07 manager contracts. A component gate, not a live-stack E2E claim."""
from pathlib import Path
import argparse
import json, re, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c07_manager_contracts import FIXTURE, calls, mount, open_draft, publish_dialog  # noqa: E402

CASES = {}
ORG = {"orgWide": True}
COUNTS = {"future_appointments": 0, "open_encounters": 0, "active_care_relationships": 0, "nurse_assignments": 0, "own_participations": 2}


def case(function):
    CASES[function.__name__.upper()] = function
    return function


def row(p, text):
    found = p.locator("main tbody tr").filter(has_text=text)
    expect(found).to_have_count(1)
    return found


def outcome(p, text):
    status = p.locator(".gov-command-outcome, .gov-practitioner-outcome").filter(has_text=text)
    expect(status).to_have_count(1); expect(status).to_be_focused()


def choose(p, title, submit, reason=None):
    dialog = p.get_by_role("dialog", name=title); expect(dialog).to_be_visible()
    if reason:
        dialog.get_by_label("Motivo").select_option(reason)
    dialog.get_by_role("button", name=submit, exact=True).click()
    return dialog


@case
def practitioner_reactivation(p):
    """INACTIVE -> ACTIVE with a reason of the closed list; ARCHIVED -> INACTIVE is a separate explicit step (Q02)."""
    rows = [{"public_id": "pr1", "display_name": "Daria Dimostrativa", "employee_code": "E1", "status": "INACTIVE", "staff_status": "INACTIVE", "roles": [], "services": [], "credentials": []}]
    mount(p, "practitioners", {**ORG, "practitioners": rows}); p.get_by_role("button", name="Riattiva professionista").click()
    dialog = p.get_by_role("dialog", name="Riattivare Daria Dimostrativa?"); expect(dialog).to_contain_text("Nessuna relazione di cura")
    expect(dialog).to_contain_text("anagrafica del personale è inattiva")
    values = dialog.get_by_label("Motivo").locator("option").evaluate_all("o=>o.map(x=>x.value)")
    assert values == ["", "RETURN_TO_SERVICE", "SUSPENSION_ENDED", "ADMINISTRATIVE_CORRECTION"], values
    dialog.get_by_role("button", name="Riattiva", exact=True).click(); assert not calls(p, "changeLifecycle"), "a reason is required"
    choose(p, "Riattivare Daria Dimostrativa?", "Riattiva", "RETURN_TO_SERVICE"); outcome(p, "riattivat")
    assert calls(p, "changeLifecycle") == [["changeLifecycle", "practitioners", "pr1", "activate", '"practitioner:pr1:1"', {"reason_code": "RETURN_TO_SERVICE"}]]
    expect(p.get_by_role("button", name="Disattiva professionista")).to_be_visible()


@case
def practitioner_archive(p):
    rows = [{"public_id": "pr1", "display_name": "Daria Dimostrativa", "employee_code": "E1", "status": "INACTIVE", "staff_status": "ACTIVE", "roles": [], "services": [], "credentials": []},
            {"public_id": "pr2", "display_name": "Elio Esempio", "employee_code": "E2", "status": "ARCHIVED", "staff_status": "ACTIVE", "roles": [], "services": [], "credentials": []}]
    mount(p, "practitioners", {**ORG, "practitioners": rows}); p.get_by_role("button", name="Archivia professionista").click()
    choose(p, "Archiviare Daria Dimostrativa?", "Archivia", "LEFT_ORGANIZATION"); outcome(p, "archiviat")
    assert calls(p, "changeLifecycle")[0][3] == "archive"
    mount(p, "practitioners", {**ORG, "practitioners": rows}); expect(p.locator("main tbody")).not_to_contain_text("Elio Esempio")
    p.get_by_label("Elenco").select_option("archived"); row(p, "Elio Esempio"); expect(p.locator("main tbody")).not_to_contain_text("Daria")
    assert calls(p, "governancePractitioners")[-1] == ["governancePractitioners", 1, {"archived": True}]
    row(p, "Elio Esempio").get_by_role("button", name="Apri").click(); p.get_by_role("button", name="Ripristina professionista").click()
    expect(p.get_by_role("dialog")).to_contain_text("torna inattivo")
    choose(p, "Ripristinare Elio Esempio?", "Ripristina", "ARCHIVED_IN_ERROR"); outcome(p, "ripristinat"); assert calls(p, "changeLifecycle")[0][3] == "restore"


@case
def staff_deactivation(p):
    """Every staff deactivation goes through the counts of the server; what they say is what is confirmed (Q08)."""
    staff = [{"public_id": "st1", "first_name": "Nadia", "last_name": "Infermiera", "employee_code": "N1", "status": "ACTIVE"}]
    mount(p, "staff", {**ORG, "staff": staff, "impactCounts": COUNTS}); row(p, "Nadia Infermiera").get_by_role("button", name="Disattiva Nadia Infermiera").click()
    dialog = p.get_by_role("dialog", name="Disattivare Nadia Infermiera?"); expect(dialog).to_contain_text("Assegnazioni infermieristiche proprie: 2")
    expect(dialog).to_contain_text("account di accesso non viene sospeso"); expect(dialog).to_contain_text("perde subito l’accesso")
    choose(p, "Disattivare Nadia Infermiera?", "Disattiva", "LEFT_ORGANIZATION"); outcome(p, "disattivat")
    assert calls(p, "changeLifecycle") == [["changeLifecycle", "staff", "st1", "inactivate", '"staff:st1:1"', {"reason_code": "LEFT_ORGANIZATION", "expected_counts": COUNTS}]]
    expect(row(p, "Nadia Infermiera")).to_contain_text("Inattivo"); expect(row(p, "Nadia Infermiera").get_by_role("button", name="Riattiva Nadia Infermiera")).to_be_visible()


@case
def staff_impact_changed(p):
    staff = [{"public_id": "st1", "first_name": "Nadia", "last_name": "Infermiera", "employee_code": "N1", "status": "ACTIVE"}]
    mount(p, "staff", {**ORG, "staff": staff, "impactSequence": [COUNTS, {**COUNTS, "own_participations": 3}], "failSequence": {"changeLifecycle": ["409:LIFECYCLE_IMPACT_CHANGED"]}})
    row(p, "Nadia").get_by_role("button", name="Disattiva Nadia Infermiera").click(); dialog = choose(p, "Disattivare Nadia Infermiera?", "Disattiva", "LEFT_ORGANIZATION")
    expect(dialog.get_by_role("alert")).to_contain_text("da 2 a 3"); assert len(calls(p, "changeLifecycle")) == 1
    dialog.get_by_role("button", name="Conferma con i nuovi dati").click(); expect(dialog).to_have_count(0); assert calls(p, "changeLifecycle")[1][5]["expected_counts"]["own_participations"] == 3


@case
def staff_lifecycle(p):
    staff = [{"public_id": "st1", "first_name": "Ugo", "last_name": "Uno", "employee_code": "A1", "status": "INACTIVE"}, {"public_id": "st2", "first_name": "Dina", "last_name": "Due", "employee_code": "A2", "status": "ARCHIVED"}]
    mount(p, "staff", {**ORG, "staff": staff}); row(p, "Ugo Uno").get_by_role("button", name="Riattiva Ugo Uno").click(); choose(p, "Riattivare Ugo Uno?", "Riattiva", "SUSPENSION_ENDED"); outcome(p, "riattivat")
    expect(p.locator("main tbody tr")).to_have_count(1)                     # RV1-1: the server keeps archived people out of this list
    p.get_by_role("combobox", name="Elenco").select_option("archived"); assert calls(p, "listStaff")[-1][1:] == [1, 25, {"archived": True}]
    row(p, "Dina Due").get_by_role("button", name="Ripristina Dina Due").click(); choose(p, "Ripristinare Dina Due?", "Ripristina", "RETURN_TO_ORGANIZATION"); outcome(p, "ripristinat")
    expect(p.locator("main tbody tr")).to_have_count(0)
    p.get_by_role("combobox", name="Elenco").select_option("current"); expect(row(p, "Dina Due")).to_contain_text("Inattivo")
    assert [call[1:4] for call in calls(p, "changeLifecycle")] == [["staff", "st1", "activate"], ["staff", "st2", "restore"]]


@case
def site_manager(p):
    """A site-bound Health Manager gets only the commands the server grants: the rooms of the site."""
    for view in ["staff", "practitioners", "services", "locations"]:
        mount(p, view, {})
        for name in ["Disattiva", "Riattiva", "Archivia", "Ripristina", "Nuova sede", "Nuova prestazione"]:
            scope = p.locator("main section").filter(has=p.get_by_role("heading", name="Sedi", exact=True)) if view == "locations" else p.locator("main")
            expect(scope.get_by_role("button", name=name)).to_have_count(0)
    expect(p.get_by_role("button", name="Nuova stanza")).to_be_visible(); expect(row(p, "Stanza 1").get_by_role("button", name="Disattiva Stanza 1")).to_be_visible()


@case
def no_capability(p):
    mount(p, "locations", {**ORG, "capabilities": ["organization.read", "staff.read", "catalog.manage"]}); expect(p.get_by_role("button", name="Nuova stanza")).to_have_count(0)
    expect(p.get_by_role("button", name="Disattiva Stanza 1")).to_have_count(0)
    mount(p, "staff", {**ORG, "capabilities": ["organization.read", "staff.read"]}); expect(p.get_by_role("button", name="Disattiva")).to_have_count(0); expect(p.get_by_role("combobox", name="Elenco")).to_have_count(0)


@case
def rooms(p):
    mount(p, "locations", ORG); row(p, "Stanza 1").get_by_role("button", name="Disattiva Stanza 1").click()
    dialog = p.get_by_role("dialog", name="Disattivare Stanza 1?"); expect(dialog).to_contain_text("non vengono annullati né spostati"); choose(p, "Disattivare Stanza 1?", "Disattiva", "TEMPORARY_UNAVAILABILITY"); outcome(p, "disattivat")
    assert calls(p, "changeLifecycle") == [["changeLifecycle", "rooms", "r1", "inactivate", '"room:r1:1"', {"reason_code": "TEMPORARY_UNAVAILABILITY"}]]
    row(p, "Stanza 1").get_by_role("button", name="Riattiva Stanza 1").click(); choose(p, "Riattivare Stanza 1?", "Riattiva", "BACK_IN_USE"); outcome(p, "riattivat")
    assert calls(p, "changeLifecycle")[1][4] == '"room:r1:2"'
    p.get_by_role("button", name="Nuova stanza").click(); dialog = p.get_by_role("dialog", name="Nuova stanza")
    dialog.get_by_role("button", name="Crea stanza").click(); assert not calls(p, "createRoom"); expect(dialog.get_by_role("alert")).to_be_focused()
    dialog.get_by_label("Sede").select_option("loc1"); dialog.get_by_label("Codice").fill("R9"); dialog.get_by_label("Nome").fill("Stanza nove"); dialog.get_by_label("Tipo").select_option("VISIT"); dialog.get_by_label("Capienza").fill("2")
    dialog.get_by_role("button", name="Crea stanza").click(); expect(dialog).to_have_count(0); outcome(p, "Stanza nove"); row(p, "Stanza nove")
    assert calls(p, "createRoom") == [["createRoom", {"location_public_id": "loc1", "code": "R9", "name": "Stanza nove", "room_type": "VISIT", "capacity": 2}]]


@case
def locations(p):
    mount(p, "locations", ORG); p.get_by_role("button", name="Nuova sede").click(); dialog = p.get_by_role("dialog", name="Nuova sede")
    dialog.get_by_label("Codice").fill("S9"); dialog.get_by_label("Nome").fill("Sede nove"); dialog.get_by_role("button", name="Crea sede").click(); expect(dialog).to_have_count(0); outcome(p, "Sede nove"); row(p, "Sede nove")
    assert calls(p, "createLocation") == [["createLocation", {"organization_public_id": "org1", "code": "S9", "name": "Sede nove", "address": None}]]
    expect(row(p, "Sede nove").get_by_role("button", name="Archivia")).to_have_count(0)          # archiving is a later step, never offered on an active item
    row(p, "Sede nove").get_by_role("button", name="Disattiva Sede nove").click(); choose(p, "Disattivare Sede nove?", "Disattiva", "DISCONTINUED"); outcome(p, "disattivat")
    row(p, "Sede nove").get_by_role("button", name="Archivia Sede nove").click(); choose(p, "Archiviare Sede nove?", "Archivia", "DISCONTINUED"); outcome(p, "archiviat")
    assert [call[3] for call in calls(p, "changeLifecycle")] == ["inactivate", "archive"]


@case
def services(p):
    """A new service is a draft: it becomes bookable only with a separate activation."""
    mount(p, "services", ORG); p.get_by_role("button", name="Nuova prestazione").click(); dialog = p.get_by_role("dialog", name="Nuova prestazione")
    dialog.get_by_label("Specialità").select_option("sp1"); dialog.get_by_label("Codice").fill("SV9"); dialog.get_by_label("Nome").fill("Visita nove"); dialog.get_by_label("Durata (minuti)").fill("25")
    dialog.get_by_label("Tariffa (EUR)").fill("-1"); dialog.get_by_role("button", name="Crea prestazione").click(); assert not calls(p, "createService")
    dialog.get_by_label("Tariffa (EUR)").fill("40.50"); dialog.get_by_role("button", name="Crea prestazione").click(); expect(dialog).to_have_count(0); outcome(p, "bozza")
    assert calls(p, "createService") == [["createService", {"organization_public_id": "org1", "specialty_public_id": "sp1", "code": "SV9", "name": "Visita nove", "duration_minutes": 25, "buffer_before_minutes": 0, "buffer_after_minutes": 0,
        "required_room_type": None, "price_amount": "40.50"}]]
    row(p, "Visita nove").get_by_role("button", name="Apri").click(); p.get_by_role("button", name="Attiva Visita nove").click(); choose(p, "Attivare Visita nove?", "Attiva"); outcome(p, "attivat")
    assert calls(p, "changeServiceStatus") == [["changeServiceStatus", "sv3", '"service:sv3:1"', "ACTIVE"]]
    row(p, "Visita dimostrativa").get_by_role("button", name="Apri").click(); p.get_by_role("button", name="Disattiva Visita dimostrativa").click()
    expect(p.get_by_role("dialog")).to_contain_text("Tariffe e prenotazioni già registrate non cambiano"); choose(p, "Disattivare Visita dimostrativa?", "Disattiva", "DISCONTINUED"); outcome(p, "disattivat")
    assert calls(p, "changeLifecycle")[0][1:4] == ["services", "sv1", "inactivate"]


@case
def outcomes(p):
    for kind, text, again in [("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("429:RATE_LIMITED", "Troppe richieste", True), ("422:REASON_NOT_ALLOWED", "nulla è stato modificato", True), ("409:INVALID_STATE_TRANSITION", "nulla è stato modificato", False),
                              ("412", "nulla è stato modificato", False), ("network", "Esito non confermato", False), ("401", "Sessione scaduta", False), ("403", "non autorizzata", False), ("unreadable:200", "Non ripetere", False)]:
        mount(p, "locations", {**ORG, "failOnce": {"changeLifecycle": kind}}); row(p, "Stanza 1").get_by_role("button", name="Disattiva Stanza 1").click(); dialog = choose(p, "Disattivare Stanza 1?", "Disattiva", "DISCONTINUED")
        expect(dialog.get_by_role("alert")).to_contain_text(text); expect(dialog.get_by_role("alert")).to_be_focused(); button = dialog.get_by_role("button", name="Disattiva", exact=True); assert len(calls(p, "changeLifecycle")) == 1
        reads = len(calls(p, "governanceRooms"))
        if again:
            button.click(); expect(dialog).to_have_count(0); assert len(calls(p, "changeLifecycle")) == 2
        else:
            expect(button).to_be_disabled(); dialog.get_by_role("button", name="Chiudi").click(); expect(dialog).to_have_count(0)
            p.wait_for_function("n=>window.__calls.filter(c=>c[0]==='governanceRooms').length===n", arg=reads + 1); assert len(calls(p, "changeLifecycle")) == 1


@case
def create_outcomes(p):
    for kind, text, again in [("409:RESOURCE_CONFLICT", "Codice già in uso", True), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("422", "Dati non accettati", True), ("network", "potrebbe essere stata creata", False), ("404", "Sede non disponibile", False)]:
        mount(p, "locations", {**ORG, "failOnce": {"createRoom": kind}}); p.get_by_role("button", name="Nuova stanza").click(); dialog = p.get_by_role("dialog", name="Nuova stanza")
        dialog.get_by_label("Sede").select_option("loc1"); dialog.get_by_label("Codice").fill("R9"); dialog.get_by_label("Nome").fill("Stanza nove"); dialog.get_by_label("Tipo").select_option("VISIT")
        button = dialog.get_by_role("button", name="Crea stanza"); button.click(); expect(dialog.get_by_role("alert")).to_contain_text(text); expect(dialog.get_by_label("Codice")).to_have_value("R9")
        expect(button).to_be_enabled() if again else expect(button).to_be_disabled(); assert len(calls(p, "createRoom")) == 1
        dialog.get_by_role("button", name="Indietro" if again else "Chiudi").click(); expect(dialog).to_have_count(0); assert len(calls(p, "createRoom")) == 1


@case
def dialog_reading(p):
    """RV6-2, RV6-3: a step with consequences opens on its title, before them; an error belongs to its field and says what to do."""
    mount(p, "locations", ORG); row(p, "Stanza 1").get_by_role("button", name="Disattiva Stanza 1").click(); dialog = p.get_by_role("dialog", name="Disattivare Stanza 1?")
    expect(dialog.get_by_role("heading", level=2)).to_be_focused(); dialog.get_by_role("button", name="Disattiva", exact=True).click()
    reason = dialog.get_by_label("Motivo"); expect(reason).to_have_attribute("aria-invalid", "true"); expect(reason).to_have_accessible_description(re.compile("obbligatorio"))
    expect(dialog.get_by_role("alert")).to_be_focused(); dialog.get_by_role("link", name=re.compile("Motivo")).click(); expect(reason).to_be_focused(); assert not calls(p, "changeLifecycle")
    reason.select_option("DISCONTINUED"); dialog.get_by_role("button", name="Disattiva", exact=True).click(); expect(dialog).to_have_count(0)
    p.get_by_role("button", name="Nuova sede").click(); dialog = p.get_by_role("dialog", name="Nuova sede"); expect(dialog.get_by_label("Codice")).to_be_focused()
    dialog.get_by_label("Codice").fill("   "); dialog.get_by_label("Nome").fill("Sede"); dialog.get_by_role("button", name="Crea sede").click()
    expect(dialog.get_by_label("Codice")).to_have_accessible_description(re.compile("obbligatorio")); assert not calls(p, "createLocation"), "spaces are not a code"


@case
def double_submit(p):
    """One command, whether the second request comes from the button or from another submission of the form; Esc waits."""
    for twice in (lambda d: d.get_by_role("button", name="Disattiva", exact=True).dblclick(),
                  lambda d: d.locator("form").evaluate("(form)=>{form.requestSubmit();form.requestSubmit()}")):
        mount(p, "locations", {**ORG, "delays": {"changeLifecycle": [300]}}); row(p, "Stanza 1").get_by_role("button", name="Disattiva Stanza 1").click()
        dialog = p.get_by_role("dialog", name="Disattivare Stanza 1?"); dialog.get_by_label("Motivo").select_option("DISCONTINUED")
        twice(dialog); p.keyboard.press("Escape"); expect(dialog).to_be_visible(); expect(dialog).to_have_count(0); assert len(calls(p, "changeLifecycle")) == 1


@case
def reflow(p):
    p.set_viewport_size({"width": 320, "height": 640})
    for view in ["staff", "practitioners", "services", "locations"]:
        mount(p, view, ORG); assert p.evaluate("()=>document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 0, (view, "horizontal overflow")
    p.get_by_role("button", name="Nuova stanza").click(); dialog = p.get_by_role("dialog", name="Nuova stanza")
    box = dialog.evaluate("e=>[e.scrollWidth-e.clientWidth,e.getBoundingClientRect().right<=innerWidth]"); assert box[0] <= 0 and box[1], box
    last = dialog.get_by_role("button", name="Crea stanza"); last.scroll_into_view_if_needed(); expect(last).to_be_in_viewport()
    p.keyboard.press("Escape"); expect(dialog).to_have_count(0); expect(p.get_by_role("button", name="Nuova stanza")).to_be_focused()


@case
def privacy_draft(p):
    # R02-8: a failed creation says what is certain, and an uncertain one is never offered again
    for kind, text, again in [("422", "Nulla è stato creato", True), ("409:RESOURCE_CONFLICT", "Nulla è stato creato", True), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("403", "non autorizzata", True),
                              ("429", "Troppe richieste", True), ("network", "potrebbe essere stata creata", False), ("500", "potrebbe essere stata creata", False)]:
        mount(p, "privacy", {**ORG, "fail": {"createPrivacyNotice": kind}}); p.get_by_role("button", name="Nuova versione").click(); dialog = p.get_by_role("dialog", name="Nuova bozza informativa")
        dialog.get_by_label("Codice versione").fill("V9"); dialog.get_by_label("Titolo").fill("Informativa QA"); dialog.get_by_label("Testo dell’informativa").fill("Testo QA")
        reads = len(calls(p, "governancePrivacyNotices")); button = dialog.get_by_role("button", name="Crea bozza"); button.click(); alert = dialog.get_by_role("alert"); expect(alert).to_contain_text(text); expect(alert).to_be_focused()
        expect(dialog.get_by_label("Testo dell’informativa")).to_have_value("Testo QA"); assert len(calls(p, "createPrivacyNotice")) == 1
        expect(button).to_be_enabled() if again else expect(button).to_be_disabled()
        dialog.get_by_role("button", name="Annulla").click(); expect(dialog).to_have_count(0)
        if not again: p.wait_for_function("n=>window.__calls.filter(c=>c[0]==='governancePrivacyNotices').length>n", arg=reads)
    mount(p, "privacy", ORG); p.get_by_role("button", name="Nuova versione").click(); dialog = p.get_by_role("dialog", name="Nuova bozza informativa")
    dialog.get_by_label("Codice versione").fill("V9"); dialog.get_by_label("Titolo").fill("Informativa QA"); dialog.get_by_label("Testo dell’informativa").fill("Testo QA"); dialog.get_by_role("button", name="Crea bozza").click()
    expect(dialog).to_have_count(0); status = p.locator(".gov-privacy-feedback"); expect(status).to_contain_text("Bozza V9 creata"); expect(status).to_be_focused()


@case
def privacy_draft_sending(p):
    """RV8-1: while the draft is being sent the dialog cannot be closed, so its outcome is always shown."""
    for kind, text in [(None, "Bozza V9 creata"), ("network", "potrebbe essere stata creata")]:
        mount(p, "privacy", {**ORG, "hold": ["createPrivacyNotice"], "fail": {"createPrivacyNotice": kind} if kind else {}})
        p.get_by_role("button", name="Nuova versione").click(); dialog = p.get_by_role("dialog", name="Nuova bozza informativa")
        dialog.get_by_label("Codice versione").fill("V9"); dialog.get_by_label("Titolo").fill("Informativa QA"); dialog.get_by_label("Testo dell’informativa").fill("Testo QA"); dialog.get_by_role("button", name="Crea bozza").click()
        p.wait_for_function("()=>(window.__held.createPrivacyNotice||[]).length===1"); expect(dialog.get_by_role("button", name="Chiudi finestra")).to_be_disabled(); expect(dialog.get_by_role("button", name="Annulla")).to_be_disabled()
        p.keyboard.press("Escape"); p.keyboard.press("Escape"); expect(dialog).to_be_visible(); p.evaluate("()=>window.__release('createPrivacyNotice')")
        if kind: expect(dialog.get_by_role("alert")).to_contain_text(text); p.keyboard.press("Escape"); expect(dialog).to_have_count(0)
        else: expect(dialog).to_have_count(0); expect(p.locator(".gov-privacy-feedback")).to_contain_text(text)


@case
def privacy_draft_closed_anyway(p):
    """RV9-2: a browser may close the dialog by itself: the late outcome is then said on the page and the list is read again."""
    for kind, text in [(None, "Bozza V9 creata"), ("network", "potrebbe essere stata creata")]:
        mount(p, "privacy", {**ORG, "hold": ["createPrivacyNotice"], "fail": {"createPrivacyNotice": kind} if kind else {}})
        p.get_by_role("button", name="Nuova versione").click(); dialog = p.get_by_role("dialog", name="Nuova bozza informativa")
        dialog.get_by_label("Codice versione").fill("V9"); dialog.get_by_label("Titolo").fill("Informativa QA"); dialog.get_by_label("Testo dell’informativa").fill("Testo QA"); dialog.get_by_role("button", name="Crea bozza").click()
        p.wait_for_function("()=>(window.__held.createPrivacyNotice||[]).length===1"); reads = len(calls(p, "governancePrivacyNotices")); p.evaluate("()=>document.querySelector('dialog[open]').close()")
        p.evaluate("()=>window.__release('createPrivacyNotice')"); expect(p.locator(".gov-privacy-feedback")).to_contain_text(text); p.wait_for_function("n=>window.__calls.filter(c=>c[0]==='governancePrivacyNotices').length>n", arg=reads)


@case
def care_revoke_sending(p):
    """RV9-4: the revocation being sent holds its dialog too."""
    dialog = revoking(p, hold=["revokeCareRelationship"]); p.wait_for_function("()=>(window.__held.revokeCareRelationship||[]).length===1")
    p.keyboard.press("Escape"); p.keyboard.press("Escape"); expect(dialog).to_be_visible(); expect(dialog.get_by_role("button", name="Chiudi finestra")).to_be_disabled()
    p.evaluate("()=>window.__release('revokeCareRelationship')"); expect(dialog).to_have_count(0); assert len(calls(p, "revokeCareRelationship")) == 1


@case
def privacy_publish_certain(p):
    # R02-7: any refusal of the server is certain; a given up wait may be confirmed again
    for kind, text, again in [("415", "nulla è stato pubblicato", False), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione stava usando gli stessi dati: nulla è stato pubblicato", True)]:
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": kind}}); open_draft(p); dialog = publish_dialog(p); button = dialog.get_by_role("button", name="Pubblica versione"); button.click()
        expect(dialog.locator(".alert")).to_contain_text(text); expect(dialog.locator(".alert")).not_to_contain_text("non confermato"); expect(button).to_be_enabled() if again else expect(button).to_be_disabled()
        dialog.get_by_role("button", name="Indietro").click(); expect(dialog).to_have_count(0)


def revoking(p, **options):
    mount(p, "care", options); p.get_by_role("button", name="Revoca relazione").click(); dialog = p.get_by_role("dialog", name="Revoca relazione")
    dialog.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE"); dialog.get_by_role("button", name="Conferma revoca").click(); return dialog


@case
def care_confirmed_unread(p):
    # R02-7: accepted by the server and the list not read again: the outcome is known, only the list is old
    dialog = revoking(p, failCommitted={"revokeCareRelationship": "unreadable:200"}, failAfter={"governanceCareRelationships": [1, "network"]})
    status = dialog.locator("[role=status]"); expect(status).to_contain_text("Aggiornamento dell’elenco non riuscito"); expect(status).to_contain_text("revoca è stata accettata"); expect(status).not_to_contain_text("non confermato")


@case
def close_before_reread(p):
    # R01-BL-06: the recorded outcome never waits, under an inert page, for the new list
    dialog = revoking(p, delays={"governanceCareRelationships": [0, 1500]}); expect(dialog).to_have_count(0, timeout=900); status = p.locator("main [role=status]", has_text="Relazione revocata."); expect(status).to_be_focused(timeout=500)
    p.wait_for_function("()=>!document.querySelector('main .loading-state')"); expect(status).to_be_focused()
    mount(p, "privacy", {**ORG, "delays": {"governancePrivacyNotices": [0, 1500]}}); open_draft(p); dialog = publish_dialog(p); dialog.get_by_role("button", name="Pubblica versione").click()
    expect(dialog).to_have_count(0, timeout=900); status = p.locator(".gov-privacy-feedback"); expect(status).to_contain_text("pubblicata"); expect(status).to_be_focused(timeout=500); p.wait_for_function("()=>!document.querySelector('main .loading-state')"); expect(status).to_be_focused()


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True, choices=list(CASES)); parser.add_argument("--evidence"); args = parser.parse_args()
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_context(viewport={"width": 1440, "height": 900}, locale="it-IT", timezone_id="Europe/Rome").new_page()
            page.set_default_timeout(4000); errors = []; page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/__manager__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__"); CASES[args.case](page); assert not errors, errors
                result["status"] = "PASS"
            except Exception:
                failed = traceback.format_exc()
            finally:
                if args.evidence:
                    page.screenshot(path=str(Path(args.evidence) / f"gov_{args.case}.png"), full_page=True, animations="disabled")
                browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed:
        sys.stderr.write(failed)
    print(json.dumps(result, ensure_ascii=False)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
