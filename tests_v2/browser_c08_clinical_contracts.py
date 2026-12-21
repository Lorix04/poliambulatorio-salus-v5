"""C08-F: Doctor and Nurse contracts (R01-BL-03, 11, 18, 19, 20, 21, 22). Production ES modules in a real Chromium with the
fake API of the Doctor and Nurse benches and, where a page is left, the production router (options.router): component gate.

BL-19: while a clinical write of the Doctor is being sent, reconciled or waited for, leaving the page asks first. The question
says that leaving does not cancel the request and to check the history before repeating it; nothing is asked once the outcome
is known, and a mandatory exit (expiry, revocation) is never stopped."""
from pathlib import Path
import argparse, json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c05_doctor_contracts import FIXTURE as DOCTOR, calls, mount as mount_doctor  # noqa: E402
from browser_c06_nurse_contracts import CODES, NURSE_FIXTURE, mount as mount_nurse  # noqa: E402
from browser_r01_report_draft_contracts import quiet  # noqa: E402

NURSES = [{"staff_public_id": "n1", "display_name": "Infermiere Uno"}]
OTHER = "Altra pagina"
PDF = {"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"}
# flow: (view, mount options, API call held, confirmed outcome shown or announced)
FORMS = {
    "observations": ("observations", {}, "createObservation", "Parametro registrato."),
    "allergies": ("conditions", {}, "createClinicalAssertion", "Voce registrata."),
    "problems": ("conditions", {}, "createClinicalAssertion", "Voce registrata."),
    "medications": ("conditions", {}, "createClinicalAssertion", "Voce registrata."),
    "upload": ("detail", {"report": "FINAL"}, "uploadDocument", "File caricato."),
    "participant": ("summary", {"nurseOptions": NURSES}, "assignNurse", "Attività assegnata."),
}
DIALOGS = {
    "correct": ("observations", {}, "correctObservation", "Correzione registrata."),
    "invalidate": ("observations", {}, "enterObservationInError", "Valore invalidato."),
    "encounter": ("summary", {}, "enterEncounterInError", "Accesso invalidato."),
    "complete": ("summary", {}, "completeEncounter", "Accesso completato."),
}
OPENERS = {"allergies": ("Aggiungi allergia", "c-allergy"), "problems": ("Aggiungi problema", "c-problem"), "medications": ("Aggiungi farmaco", "c-medication")}


def start(p, flow, **more):
    """Mount the page with the production router, send the write of ``flow`` and stop it before the server answers."""
    view, options, method, _ = {**FORMS, **DIALOGS}[flow]
    mount_doctor(p, view, {"router": True, "moreCodes": True, "hold": [method], **options, **more})
    if flow == "observations":
        f = p.locator("#doctor-observation-form"); f.locator("select[name=clinical_code_public_id]").select_option("c-obs"); f.locator("[name=value_numeric]").fill("120")
        f.get_by_role("button", name="Registra", exact=True).click()
    elif flow in OPENERS:
        opener, code = OPENERS[flow]; p.get_by_role("button", name=opener).click(); f = p.locator("form.doctor-inline-form:not([hidden])")
        f.locator("select[name=clinical_code_public_id]").select_option(code); f.get_by_role("button", name="Registra", exact=True).click()
    elif flow == "upload": p.locator(".doctor-upload-form input[type=file]").set_input_files(PDF)
    elif flow == "participant":
        p.locator("select[name=nurse]").select_option("n1"); p.locator("select[name=task]").select_option("VITAL_SIGNS"); p.get_by_role("button", name="Assegna attività").click()
    elif flow == "correct":
        p.get_by_role("button", name="Correggi Pressione sistolica").click(); d = p.locator("dialog[open]"); d.locator("[name=value_numeric]").fill("118"); d.locator("[name=reason_code]").select_option(index=1); d.get_by_role("button", name="Registra correzione").click()
    elif flow in ("invalidate", "encounter"):
        p.get_by_role("button", name="Invalida Pressione sistolica" if flow == "invalidate" else "Invalida accesso").click(); d = p.locator("dialog[open]")
        d.locator("select").select_option(index=1); d.get_by_role("button", name="Invalida valore" if flow == "invalidate" else "Invalida accesso").click()
    elif flow == "complete": p.get_by_role("button", name="Completa accesso").click(); p.locator("dialog[open]").get_by_role("button", name="Completa accesso").click()
    p.wait_for_function("(m)=>(window.__held[m]||[]).length===1", arg=method)
    return method


def question(p): return p.locator("dialog.state-dialog--unsaved")
def release(p, method): p.evaluate("(m)=>window.__release(m)", method)
def path(p): return p.evaluate("()=>location.pathname")
def leaves(p): return p.evaluate("()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented}")
def go(p): p.evaluate("()=>window.__router.navigate('/app/doctor/patients')")
def status(p): return p.locator("#route-status").inner_text()


def asked(p, *, unsaved=False):
    d = question(p); expect(d).to_have_count(1); expect(d.get_by_role("heading", name="Registrazione in corso")).to_be_visible()
    expect(d).to_contain_text("Uscire non annulla la richiesta"); expect(d).to_contain_text("controlla lo storico")
    (expect(d).to_contain_text if unsaved else expect(d).not_to_contain_text)("non ancora salvato andrà perso")
    expect(d.get_by_role("button", name="Resta qui")).to_be_focused()
    return d


def ended(d):
    """The question once the sending is over: neutral about what the server answered."""
    expect(d.get_by_role("heading", name="Invio terminato")).to_be_visible(); expect(d).to_contain_text("Resta qui per leggere l’esito"); expect(d).not_to_contain_text("in corso"); expect(d).not_to_contain_text("Registrazione conclusa")


def told(p, message):
    """The confirmed outcome reached the Doctor: in the page or through the live region."""
    p.wait_for_function("(m)=>document.querySelector('#main-content').innerText.includes(m)||document.querySelector('#route-status').textContent.includes(m)", arg=message)


def leave(p, flow):
    method = start(p, flow); message = {**FORMS, **DIALOGS}[flow][3]; here = path(p)
    if flow in FORMS: p.locator("a[data-route]").first.click()
    else: p.go_back()
    d = asked(p); assert path(p) == here and leaves(p) is True
    d.get_by_role("button", name="Resta qui").click(); expect(d).to_have_count(0)
    assert len(calls(p, method)) == 0, "still held"
    release(p, method); told(p, message); assert len(calls(p, method)) == 1
    expect(p.locator("dialog[open]")).to_have_count(0); quiet(p)
    assert leaves(p) is False, "a warning after the outcome"
    go(p); expect(p.get_by_role("heading", name=OTHER)).to_be_visible(); expect(question(p)).to_have_count(0)


def case(p, key):
    if key.startswith("LEAVE."): return leave(p, key.split(".")[1])
    if key == "LEAVE_BACK":
        method = start(p, "observations"); here = path(p); p.go_back(); d = asked(p); assert path(p) == here
        d.get_by_role("button", name="Lascia pagina").click(); expect(p.get_by_role("heading", name=OTHER)).to_be_visible()
        assert path(p) == "/app/doctor/today"; before = status(p); release(p, method); quiet(p)
        assert p.locator("#main-content").inner_text().strip() == OTHER and status(p) == before, "outcome shown on the page opened meanwhile"
        assert len(calls(p, method)) == 1, "nothing is sent again"
    elif key == "LEAVE_ENDS_MEANWHILE":
        method = start(p, "allergies"); go(p); d = asked(p); release(p, method)
        ended(d); d.get_by_role("button", name="Resta qui").click(); told(p, "Voce registrata."); expect(question(p)).to_have_count(0)
    elif key == "LEAVE_ENDS_UNKNOWN":
        # RV5-2: the sending ended, but not necessarily with a recording: the question never says that it was recorded
        for kind, words in (("network", "Esito non confermato"), ("412", "modificat")):
            mount_doctor(p, "detail", {"router": True, "report": "DRAFT", "hold": ["changeReport"], "fail": {"changeReport": kind}}); p.locator("[name=body]").fill("Testo QA")
            p.get_by_role("button", name="Salva bozza").click(); p.wait_for_function("()=>(window.__held.changeReport||[]).length===1"); go(p); d = asked(p, unsaved=True); release(p, "changeReport")
            ended(d); expect(d).to_contain_text("modifiche non salvate"); d.get_by_role("button", name="Resta qui").click(); expect(p.locator("form .alert")).to_contain_text(words)
        # a draft recorded meanwhile has nothing left to lose: the question does not say the opposite
        mount_doctor(p, "detail", {"router": True, "report": "DRAFT"}); p.locator("[name=body]").fill("Testo QA"); p.evaluate("()=>__hold('changeReport')"); p.get_by_role("button", name="Salva bozza").click()
        p.wait_for_function("()=>(window.__held.changeReport||[]).length===1"); go(p); d = asked(p, unsaved=True); release(p, "changeReport"); ended(d); quiet(p); expect(d).not_to_contain_text("perderai")
    elif key == "DIALOG_STAYS":
        # RV5-3: the dialog of a command cannot be closed while the command runs, so its outcome is always shown
        for flow in ("correct", "invalidate", "encounter", "complete"):
            view, options, method, _ = DIALOGS[flow]; start(p, flow, fail={method: "network"}); d = p.locator("dialog[open]").first
            for _ in range(3): p.keyboard.press("Escape")
            expect(d).to_be_visible(); expect(d.get_by_role("button", name="Indietro")).to_be_disabled(); release(p, method); quiet(p)
            assert "Esito non confermato" in p.locator("body").inner_text() or "potrebbe" in p.locator("body").inner_text(), flow
            if p.locator("dialog[open]").count(): expect(d.get_by_role("button", name="Indietro")).to_be_enabled(); p.keyboard.press("Escape"); expect(p.locator("dialog[open]")).to_have_count(0)
    elif key == "PARTICIPANT_END_UNCERTAIN":
        # RV5-4: without an answer the end of the activity may have been recorded
        row = {"public_id": "pa1", "version": 1, "display_name": "Infermiere Uno", "task_scope": "VITAL_SIGNS"}
        for kind, words, again in (("network", "potrebbe essere già terminata", False), ("500", "potrebbe essere già terminata", False), ("409:LOCK_WAIT_TIMEOUT", "Attività non terminata: un’altra operazione", True)):
            mount_doctor(p, "summary", {"nurseAssignments": [row], "fail": {"endNurseAssignment": kind}}); p.get_by_role("button", name="Termina attività").click(); d = p.locator("dialog[open]")
            d.get_by_role("button", name="Termina attività").click(); expect(d.locator(".alert")).to_contain_text(words); button = d.get_by_role("button", name="Termina attività"); (expect(button).to_be_enabled if again else expect(button).to_be_disabled)()
            d.get_by_role("button", name="Indietro").click(); expect(p.locator("dialog[open]")).to_have_count(0)
    elif key == "ASSERTION_BUSY":
        # RV5-9: a wait given up is not a state that forbids the operation, and may be repeated
        mount_doctor(p, "conditions", {"moreCodes": True, "fail": {"assessAssertion": "409:LOCK_WAIT_TIMEOUT"}}); p.locator(".doctor-assertion-actions button").first.click(); d = p.locator("dialog[open]")
        for box in d.locator("select").all(): box.select_option(index=1)
        confirm = d.locator("button[type=submit]"); confirm.click(); expect(d.locator(".alert")).to_contain_text("un’altra operazione stava usando gli stessi dati"); expect(d).not_to_contain_text("non consente"); expect(confirm).to_be_enabled()
    elif key == "LEAVE_REFUSED":
        for kind, words in (("409:LOCK_WAIT_TIMEOUT", "la voce non è stata registrata"), ("422", "Dati non validi"), ("network", "Esito non confermato")):
            mount_doctor(p, "observations", {"router": True, "fail": {"createObservation": kind}}); f = p.locator("#doctor-observation-form")
            f.locator("select[name=clinical_code_public_id]").select_option("c-obs"); f.locator("[name=value_numeric]").fill("120"); f.get_by_role("button", name="Registra", exact=True).click()
            expect(f.locator(".alert")).to_contain_text(words); assert leaves(p) is False, kind
    elif key == "LEAVE_PREPARING":
        # sending starts with the check of the earlier submissions: already part of the operation
        mount_doctor(p, "observations", {"router": True, "hold": ["pendingOperations"]}); f = p.locator("#doctor-observation-form")
        f.locator("select[name=clinical_code_public_id]").select_option("c-obs"); f.locator("[name=value_numeric]").fill("120"); f.get_by_role("button", name="Registra", exact=True).click()
        p.wait_for_function("()=>(window.__held.pendingOperations||[]).length===1"); go(p); asked(p)
    elif key == "LEAVE_LOGOUT_AFTER":
        # RV8-3: «Esci» chosen while a leave question is already open (expiry warning above it) is the answer that counts
        start(p, "observations"); go(p); d = asked(p); before = path(p)
        p.evaluate("()=>window.__router.confirmLeave(()=>{window.__out=(window.__out||0)+1},{replace:true})")
        d.get_by_role("button", name="Lascia pagina").click(); p.wait_for_timeout(50); assert p.evaluate("()=>window.__out") == 1 and path(p) == before
    elif key == "LEAVE_FORCED":
        method = start(p, "observations"); go(p); asked(p)
        p.evaluate("()=>window.__router.navigate('/staff/login',{replace:true,force:true})"); expect(p.get_by_role("heading", name=OTHER)).to_be_visible()
        assert path(p) == "/staff/login" and leaves(p) is False; release(p, method); quiet(p); assert p.locator("#main-content").inner_text().strip() == OTHER
    elif key == "LEAVE_WITH_DRAFT":
        mount_doctor(p, "detail", {"router": True, "report": "DRAFT", "hold": ["uploadDocument"]}); p.locator("[name=body]").fill("Testo QA non salvato")
        p.locator(".doctor-upload-form input[type=file]").set_input_files(PDF); p.wait_for_function("()=>(window.__held.uploadDocument||[]).length===1")
        go(p); asked(p, unsaved=True).get_by_role("button", name="Resta qui").click(); release(p, "uploadDocument"); told(p, "File caricato."); go(p)
        expect(question(p).get_by_role("heading", name="Modifiche non salvate")).to_be_visible()   # the guard of the draft is still there
        expect(question(p)).not_to_contain_text("in corso"); expect(p.locator("[name=body]")).to_have_value("Testo QA non salvato")
    elif key == "LEAVE_SAVING_DRAFT":
        mount_doctor(p, "detail", {"router": True, "report": "DRAFT"}); p.locator("[name=body]").fill("Testo QA"); p.evaluate("()=>__hold('changeReport')")
        p.get_by_role("button", name="Salva bozza").click(); p.wait_for_function("()=>(window.__held.changeReport||[]).length===1"); go(p); asked(p, unsaved=True)
    elif key == "NO_STORAGE":
        method = start(p, "observations"); go(p); asked(p); release(p, method)
        assert p.evaluate("()=>localStorage.length+sessionStorage.length") == 0
    elif key == "UPLOAD_REFRESH_FAILED":
        # R01-BL-18: the upload is stored, the re-read fails and the page (with the upload form) is replaced by the service error
        for view in ("detail", "report"):
            mount_doctor(p, view, {"report": "FINAL"}); p.evaluate("()=>__failNext('getReport','network')")
            p.locator(".doctor-upload-form input[type=file]").set_input_files(PDF)
            box = p.locator("#main-content .alert", has_text="File caricato"); expect(box).to_be_visible(); expect(box).to_contain_text("non caricarlo di nuovo"); expect(box).to_be_focused()
            expect(p.locator("#main-content .service-error")).to_be_visible(); quiet(p); assert "File caricato" in status(p), view
            p.locator(".service-error").get_by_role("button", name="Riprova").click(); expect(p.locator(".doctor-document-row")).to_contain_text("Documento PDF"); expect(p.locator(".doctor-document-row")).to_contain_text("2 KB"); assert len(calls(p, "uploadDocument")) == 1, view
        mount_doctor(p, "detail", {"report": "FINAL", "fail": {"uploadDocument": "network"}}); p.locator(".doctor-upload-form input[type=file]").set_input_files(PDF)
        expect(p.locator(".doctor-upload-form .alert")).to_contain_text("Esito non confermato"); expect(p.locator("#main-content")).not_to_contain_text("File caricato")
    elif key == "PARTICIPANT_REFUSED":
        # R01-BL-03: what did not happen comes first; an acknowledged token is only that of a recorded assignment
        for kind in ("404", "409:INVALID_STATE_TRANSITION"):
            mount_doctor(p, "summary", {"nurseOptions": NURSES, "fail": {"assignNurse": kind}}); p.locator("select[name=nurse]").select_option("n1"); p.locator("select[name=task]").select_option("VITAL_SIGNS")
            p.get_by_role("button", name="Assegna attività").click(); panel = p.locator("section", has=p.locator("#nurse-assignments-title")).last
            expect(panel.locator(".alert")).to_contain_text("Attività non assegnata"); expect(panel).not_to_contain_text("Attività assegnata."); quiet(p); assert calls(p, "acknowledgeOperation") == [], kind
        row = {"public_id": "pa1", "version": 1, "display_name": "Infermiere Uno", "task_scope": "VITAL_SIGNS"}
        mount_doctor(p, "summary", {"nurseAssignments": [row], "fail": {"endNurseAssignment": "412"}}); p.get_by_role("button", name="Termina attività").click()
        p.locator("dialog[open]").get_by_role("button", name="Termina attività").click(); expect(p.get_by_text("Attività non terminata")).to_be_visible(); expect(p.get_by_text("Attività terminata.")).to_have_count(0)
    elif key == "DRAFT_BADGE":
        # R01-BL-11: once the editor closes the title no longer says «Bozza»
        mount_doctor(p, "detail", {"report": "DRAFT"}); badge = p.locator(".doctor-report-title .badge"); expect(badge).to_have_text("Bozza"); p.locator("[name=body]").fill("Testo QA")
        p.evaluate("()=>{__state.report={...__state.report,status:'FINAL',version:3}}"); p.get_by_role("button", name="Salva bozza").click()
        p.get_by_role("button", name="Confronta con la versione salvata").click(); expect(p.locator("form .alert")).to_contain_text("non è più una bozza"); expect(badge).to_have_text("Non modificabile")
    elif key == "DRAFT_LIMIT":
        # R01-BL-13: the 422 of a draft names what the editor has, and the limit is stated
        mount_doctor(p, "detail", {"report": "DRAFT", "fail": {"changeReport": "422"}}); expect(p.locator(".doctor-report-editor__meta")).to_contain_text("100.000")
        p.locator("[name=body]").fill("Testo QA"); p.get_by_role("button", name="Salva bozza").click(); box = p.locator("form .alert"); expect(box).to_contain_text("100.000 caratteri"); expect(box).not_to_contain_text("motivo")
    elif key == "ACCESS_LOST_STATUS":
        # R01-BL-21: clearing the live region never erases the announcement of the page opened just after
        mount_doctor(p, "detail", {"report": "DRAFT"}); p.locator("[name=body]").fill("Testo QA")
        p.evaluate("""()=>{__failNext('changeReport','404');const seen=new MutationObserver(()=>{if(document.querySelector('#main-content h1')?.textContent!=='Pagina non più accessibile')return;seen.disconnect();
            const n=document.createElement('main');n.id='main-content';document.querySelector('#main-content').replaceWith(n);document.querySelector('#route-status').textContent='Pagina Altra'});seen.observe(document.body,{childList:true,subtree:true})}""")
        p.get_by_role("button", name="Salva bozza").click(); p.wait_for_function("()=>document.querySelector('#route-status').textContent==='Pagina Altra'"); quiet(p); assert status(p) == "Pagina Altra"
    elif key == "CONTENTION_TEXTS":
        # R01-BL-22 / C08-D: a lock wait given up and a refused token are certain refusals, each with its own words
        busy = "409:LOCK_WAIT_TIMEOUT"
        mount_doctor(p, "detail", {"report": "DRAFT", "fail": {"changeReport": busy}}); p.locator("[name=body]").fill("Testo QA"); p.get_by_role("button", name="Salva bozza").click()
        expect(p.locator("form .alert")).to_contain_text("Un’altra operazione stava usando gli stessi dati"); expect(p.locator("[name=body]")).to_have_value("Testo QA"); expect(p.get_by_role("button", name="Salva bozza")).to_have_attribute("aria-disabled", "false")
        mount_doctor(p, "summary", {"fail": {"completeEncounter": busy}}); p.get_by_role("button", name="Completa accesso").click(); p.locator("dialog[open]").get_by_role("button", name="Completa accesso").click()
        expect(p.locator(".doctor-encounter-action-feedback .alert")).to_contain_text("questa richiesta non ha modificato nulla"); expect(p.get_by_role("button", name="Completa accesso")).to_be_enabled()
        mount_doctor(p, "observations", {"fail": {"issueOperation": "429:RATE_LIMITED"}}); f = p.locator("#doctor-observation-form"); f.locator("select[name=clinical_code_public_id]").select_option("c-obs"); f.locator("[name=value_numeric]").fill("120")
        f.get_by_role("button", name="Registra", exact=True).click(); expect(f.locator(".alert")).to_contain_text("Troppe registrazioni"); expect(f.locator(".alert")).to_contain_text("Nessun dato è stato inviato"); expect(f.locator("[name=value_numeric]")).to_have_value("120"); assert calls(p, "createObservation") == []
    elif key.startswith("NURSE"): nurse(p, key)
    else: raise AssertionError(key)


def activities(p, **options):
    """«Oggi» with two patients: A still to start, B in progress."""
    now = p.evaluate("()=>new Date().toISOString()")
    rows = [{"id": "ea", "patient": {"public_id": "pa", "display_name": "Alba QA", "date_of_birth": "1980-01-01"}, "startsAt": now, "status": "PLANNED"},
            {"id": "eb", "patient": {"public_id": "pb", "display_name": "Bruno QA", "date_of_birth": "1981-01-01"}, "startsAt": now, "status": "IN_PROGRESS"}]
    mount_nurse(p, "today", {"codes": CODES, "encounterList": rows, **options})


def choose(p, name): p.locator(".nurse-pending").get_by_role("button", name=f"Apri attività di {name}").click()
def banner(p): return p.locator("#nurse-activity-detail .nurse-patient-banner")


HOLD_LISTS = """(fail)=>{window.__lists=[];const api=window.__api,first=api.listEncounters;api.listEncounters=(...a)=>new Promise(go=>window.__lists.push(go)).then(()=>fail?Promise.reject(new TypeError('Failed to fetch')):first(...a))}"""


def fill_two(p):
    expect(p.locator("#nurse-heart")).to_be_enabled(); p.locator("#nurse-heart").fill("70"); p.locator("#nurse-saturation").fill("98")
    p.get_by_role("button", name="Salva rilevazioni").click(); p.locator("dialog[open]").get_by_role("button", name="Conferma registrazione").click()


def nurse(p, key):
    if key == "NURSE_LATE_START":
        # R01-BL-20: the late answer about A neither brings the page back to A nor drops the values typed for B
        for fail in (None, "409:INVALID_STATE_TRANSITION"):
            activities(p, router=True, hold=["startEncounter"], **({"fail": {"startEncounter": fail}} if fail else {})); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click(); p.wait_for_function("()=>(window.__held.startEncounter||[]).length===1")
            choose(p, "Bruno QA"); asked(p).get_by_role("button", name="Lascia pagina").click()      # RV5-6: the start is a command like the others
            expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-systolic")).to_be_enabled(); p.locator("#nurse-systolic").fill("131"); lists = len(calls(p, "listEncounters"))
            p.evaluate("()=>window.__release('startEncounter')"); p.wait_for_function("(n)=>window.__calls.filter(c=>c[0]==='listEncounters').length>n", arg=lists); quiet(p)
            expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-systolic")).to_have_value("131"); expect(p.locator("#nurse-systolic")).to_be_focused()
            expect(p.locator(".nurse-pending tr", has_text="Alba QA")).to_contain_text("Da eseguire" if fail else "In corso"); assert len(calls(p, "startEncounter")) == 1
            assert "Alba" not in p.locator("#nurse-activity-detail").inner_text()
    elif key == "NURSE_LATE_LISTS":
        # RV5-1: the start of A is recorded and its lists are still being read: opening B is final, whatever that reading answers
        for fail in (None, "network"):
            activities(p, router=True); choose(p, "Alba QA"); expect(p.get_by_role("button", name="Avvia accesso")).to_be_visible(); p.evaluate(HOLD_LISTS, fail); p.get_by_role("button", name="Avvia accesso").click()
            p.wait_for_function("()=>window.__lists.length===1"); choose(p, "Bruno QA"); expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-systolic")).to_be_enabled(); p.locator("#nurse-systolic").fill("131")
            p.evaluate("()=>window.__lists.splice(0).forEach(go=>go())"); quiet(p); p.wait_for_timeout(150)
            expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-systolic")).to_have_value("131"); expect(p.locator("#nurse-systolic")).to_be_focused(); expect(p.locator(".service-error")).to_have_count(0)
    elif key == "NURSE_START_REPEATED":
        # RV5-7: an unknown outcome is not repeated from here; a state that changed is not «not started»
        activities(p, fail={"startEncounter": "network"}); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click()
        expect(p.locator("#nurse-activity-detail .nurse-message")).to_contain_text("non confermato"); expect(p.get_by_role("button", name="Avvia accesso")).to_be_disabled()
        for kind in ("412", "409:INVALID_STATE_TRANSITION"):
            activities(p, fail={"startEncounter": kind}); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click(); box = p.locator("#nurse-activity-detail .nurse-message")
            expect(box).to_contain_text("potrebbe essere già stato avviato"); expect(box).not_to_contain_text("autorizzazione")
    elif key == "NURSE_BATCH":
        # RV5-5: what was saved is never denied by the notice about the next reading
        mount_nurse(p, "encounter", {"codes": CODES, "issueErrorAt": [2, "429:RATE_LIMITED"]}); fill_two(p); box = p.locator(".nurse-message")
        expect(box).to_contain_text("Troppe registrazioni"); expect(box).to_contain_text("salvata"); expect(box).not_to_contain_text("Nessun dato è stato inviato"); assert len(calls(p, "createObservation")) == 1
        # RV5-8: whoever leaves is told that the readings not yet sent are lost, and they are not sent behind the other activity
        activities(p, router=True, hold=["createObservation"]); choose(p, "Bruno QA"); fill_two(p); p.wait_for_function("()=>(window.__held.createObservation||[]).length===1")
        choose(p, "Alba QA"); d = asked(p); expect(d).to_contain_text("I valori non ancora inviati andranno persi"); d.get_by_role("button", name="Lascia pagina").click(); expect(banner(p)).to_contain_text("Alba QA")
        p.evaluate("()=>window.__release('createObservation')"); quiet(p); p.wait_for_timeout(150); assert len(calls(p, "createObservation")) == 1, "a reading sent after leaving"; assert leaves(p) is False
    elif key == "NURSE_LEFT_PREPARING":
        # RV8-2: whoever leaves while the next reading is being prepared was told that it is lost: it is not sent afterwards
        for at in (1, 2):                  # RV9-1: also the first reading of a group
            activities(p, router=True); choose(p, "Bruno QA"); expect(p.locator("#nurse-heart")).to_be_enabled()
            p.evaluate("()=>{const AT=" + str(at) + ";let n=0;window.__late=null;const api=window.__api,first=api.issueOperation;api.issueOperation=(...a)=>++n===AT?new Promise(go=>{window.__late=go}).then(()=>first(...a)):first(...a)}")
            fill_two(p); p.wait_for_function("()=>window.__late"); assert len(calls(p, "createObservation")) == at - 1
            choose(p, "Alba QA"); d = asked(p); expect(d).to_contain_text("I valori non ancora inviati andranno persi"); d.get_by_role("button", name="Lascia pagina").click(); expect(banner(p)).to_contain_text("Alba QA")
            p.evaluate("()=>window.__late()"); quiet(p); p.wait_for_timeout(150); assert len(calls(p, "createObservation")) == at - 1, "a reading sent after leaving"; assert leaves(p) is False
    elif key == "NURSE_TWO_STARTS":
        # RV8-5: the late answer about A only refreshes the lists: it does not cancel the opening of B just started
        now = p.evaluate("()=>new Date().toISOString()")
        rows = [{"id": i, "patient": {"public_id": "p" + i, "display_name": name, "date_of_birth": "1980-01-01"}, "startsAt": now, "status": "PLANNED"} for i, name in (("ea", "Alba QA"), ("eb", "Bruno QA"))]
        activities(p, router=True, hold=["startEncounter"], encounterList=rows); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click(); p.wait_for_function("()=>(window.__held.startEncounter||[]).length===1")
        choose(p, "Bruno QA"); asked(p).get_by_role("button", name="Lascia pagina").click(); expect(banner(p)).to_contain_text("Bruno QA"); p.get_by_role("button", name="Avvia accesso").click(); p.wait_for_function("()=>window.__held.startEncounter.length===2")
        p.evaluate(HOLD_LISTS, None); p.evaluate("()=>window.__held.startEncounter[1]()"); p.wait_for_function("()=>window.__lists.length===1")
        p.evaluate("()=>window.__held.startEncounter[0]()"); p.wait_for_timeout(150)
        for _ in range(3): p.evaluate("()=>window.__lists.splice(0).forEach(go=>go())"); p.wait_for_timeout(100)
        expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-systolic")).to_be_enabled(); expect(p.locator(".nurse-pending tr", has_text="Alba QA")).to_contain_text("In corso")
    elif key == "NURSE_START":
        activities(p); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click()   # the ordinary flow: A stays open, now editable
        expect(p.locator("#nurse-systolic")).to_be_enabled(); expect(banner(p)).to_contain_text("Alba QA"); expect(p.locator("#nurse-activity-detail .nurse-detail")).to_be_focused()
    elif key == "NURSE_START_UNCERTAIN":
        activities(p, fail={"startEncounter": "network"}); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click()
        box = p.locator("#nurse-activity-detail .nurse-message"); expect(box).to_contain_text("Esito dell’avvio non confermato"); expect(box).not_to_contain_text("non avviato")
        activities(p, fail={"startEncounter": "403"}); choose(p, "Alba QA"); p.get_by_role("button", name="Avvia accesso").click(); expect(p.locator("#nurse-activity-detail .nurse-message")).to_contain_text("Accesso non avviato")
    elif key == "NURSE_LEAVE":
        # the same question for the readings being sent, also when another activity is opened in the same page
        activities(p, router=True, hold=["createObservation"]); choose(p, "Bruno QA"); expect(p.locator("#nurse-heart")).to_be_enabled(); p.locator("#nurse-heart").fill("70")
        p.get_by_role("button", name="Salva rilevazioni").click(); p.locator("dialog[open]").get_by_role("button", name="Conferma registrazione").click(); p.wait_for_function("()=>(window.__held.createObservation||[]).length===1")
        choose(p, "Alba QA"); d = asked(p); d.get_by_role("button", name="Resta qui").click(); expect(banner(p)).to_contain_text("Bruno QA"); go(p); asked(p).get_by_role("button", name="Resta qui").click()
        p.evaluate("()=>window.__release('createObservation')"); expect(p.locator(".nurse-message")).to_contain_text("salvata correttamente"); assert leaves(p) is False
        choose(p, "Alba QA"); expect(banner(p)).to_contain_text("Alba QA"); expect(question(p)).to_have_count(0)
    elif key == "NURSE_CONTENTION":
        for kind, words in (("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione stava usando gli stessi dati"), ("429:RATE_LIMITED", "Troppe registrazioni")):
            options = {"codes": CODES, **({"writes": [kind]} if kind.startswith("409") else {"issueErrorAt": [1, kind]})}
            mount_nurse(p, "encounter", options); expect(p.locator("#nurse-heart")).to_be_enabled(); p.locator("#nurse-heart").fill("70"); p.get_by_role("button", name="Salva rilevazioni").click()
            p.locator("dialog[open]").get_by_role("button", name="Conferma registrazione").click(); box = p.locator(".nurse-message"); expect(box).to_contain_text(words); expect(box).not_to_contain_text("rifiutato il valore"); expect(p.locator("#nurse-heart")).to_have_value("70")
    else: raise AssertionError(key)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); args = parser.parse_args()
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="it-IT", timezone_id="Europe/Rome")
            page = context.new_page(); page.set_default_timeout(4000); expect.set_options(timeout=4000); errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/__doctor__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=DOCTOR))
            page.route("**/__nurse__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=NURSE_FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__")
                page.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
                case(page, args.case); assert not errors, errors
                result = {"case": args.case, "status": "PASS"}
            except Exception:
                failed = traceback.format_exc()
            finally:
                context.close(); browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed: sys.stderr.write(failed)
    print(json.dumps(result, ensure_ascii=False)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
