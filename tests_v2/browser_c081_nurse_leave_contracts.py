"""C08.1 (C08-Q11): the values a Nurse has typed and not recorded are never dropped without asking. Production ES modules and the
production router in a real Chromium with the fake API of the Nurse bench: component gate.

Every exit the Nurse chooses asks first (another activity or patient, a link, back, «Esci», closing the page); a mandatory exit is
never stopped and the values are never kept or offered back (C06.1); an empty form asks nothing."""
from pathlib import Path
import argparse, json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c05_doctor_contracts import FIXTURE as DOCTOR, calls  # noqa: E402
from browser_c06_nurse_contracts import CODES, NURSE_FIXTURE, mount  # noqa: E402
from browser_c08_clinical_contracts import OTHER, asked, banner, choose, go, leaves, path, question  # noqa: E402
from browser_r01_report_draft_contracts import quiet  # noqa: E402

NOTE_CODE = [{"public_id": "c-note", "category": "OBSERVATION", "code": "NOTE", "display": "Note infermieristiche"},
             {"public_id": "c-weight", "category": "VITAL", "code": "29463-7", "display": "Peso corporeo"}]


def activities(p, **options):
    """«Oggi» with three activities in progress: two of Alba QA, one of Bruno QA."""
    now = p.evaluate("()=>new Date().toISOString()")
    people = {"Alba QA": "pa", "Bruno QA": "pb"}
    rows = [{"id": i, "patient": {"public_id": people[name], "display_name": name, "date_of_birth": "1980-01-01"}, "startsAt": now, "status": "IN_PROGRESS"}
            for i, name in (("ea", "Alba QA"), ("eb", "Bruno QA"), ("ec", "Alba QA"))]
    mount(p, "today", {"router": True, "codes": CODES + NOTE_CODE, "encounterList": rows, **options})


def encounter(p, **options): mount(p, "encounter", {"router": True, "codes": CODES + NOTE_CODE, **options}); expect(p.locator("#nurse-heart")).to_be_enabled()
def alba(p): return p.locator(".nurse-pending").get_by_role("button", name="Apri attività di Alba QA")
def opened(p, name="Bruno QA"): choose(p, name); expect(banner(p)).to_contain_text(name); expect(p.locator("#nurse-heart")).to_be_enabled()
def save(p): p.get_by_role("button", name="Salva rilevazioni").click(); p.locator("dialog[open]").get_by_role("button", name="Conferma registrazione").click()
def held(p, method="createObservation", n=1): p.wait_for_function("([m,n])=>(window.__held[m]||[]).length===n", arg=[method, n])
def reads(p): return len(calls(p, "getEncounter"))


def unsaved(p):
    """The question about values not sent: it never speaks of a request in progress."""
    d = question(p); expect(d).to_have_count(1); expect(d.get_by_role("heading", name="Modifiche non salvate")).to_be_visible()
    expect(d).to_contain_text("perderai le modifiche"); expect(d).not_to_contain_text("in corso"); expect(d.get_by_role("button", name="Resta qui")).to_be_focused()
    return d


def stay(p): d = unsaved(p); d.get_by_role("button", name="Resta qui").click(); expect(question(p)).to_have_count(0)
def out(p): unsaved(p).get_by_role("button", name="Lascia pagina").click()


def case(p, key):
    if key == "ACTIVITY":                      # another activity of the same patient, and of another patient
        activities(p); opened(p); p.locator("#nurse-heart").fill("70"); before = reads(p)
        alba(p).first.click(); stay(p); expect(banner(p)).to_contain_text("Bruno QA"); expect(p.locator("#nurse-heart")).to_have_value("70"); assert reads(p) == before, "the other dossier was read before the answer"
        alba(p).first.click(); out(p); expect(banner(p)).to_contain_text("Alba QA"); expect(p.locator("#nurse-heart")).to_have_value(""); expect(p.locator("#nurse-heart")).to_be_enabled()
        p.locator("#nurse-saturation").fill("97"); alba(p).nth(1).click(); stay(p); expect(p.locator("#nurse-saturation")).to_have_value("97")
        p.locator(".nurse-sidebar button").first.click(); stay(p)      # «Prossima attività» is the same choice
        assert len(calls(p, "createObservation")) == 0 and len(calls(p, "issueOperation")) == 0
    elif key == "NAVIGATION":                  # a link, the back button, closing or reloading the page
        for view in (encounter, lambda p: (activities(p), opened(p))):
            view(p); here = path(p); p.locator("#nurse-heart").fill("70"); assert leaves(p) is True
            p.locator("nav a[data-route], a.nurse-back").first.click(); stay(p); assert path(p) == here
            p.go_back(); stay(p); assert path(p) == here; expect(p.locator("#nurse-heart")).to_have_value("70")
            go(p); out(p); expect(p.get_by_role("heading", name=OTHER)).to_be_visible(); assert leaves(p) is False
    elif key == "FIELDS":                      # every field that can become a reading; an emptied one, a code or a unit alone does not
        encounter(p)
        for name in ("systolic", "diastolic", "heart", "saturation", "notes"):
            field = p.locator(f"#nurse-{name}"); field.fill("Nota QA" if name == "notes" else "80"); assert leaves(p) is True, name; field.fill(""); assert leaves(p) is False, name
        p.locator(".nurse-more-vitals summary").click(); p.locator("#nurse-extra-code").select_option("c-weight"); p.locator("#nurse-extra-unit").fill("kg"); assert leaves(p) is False
        p.locator("#nurse-extra-value").fill("61"); assert leaves(p) is True; p.locator("#nurse-extra-code").select_option(""); assert leaves(p) is False
        p.locator("#nurse-heart").fill("70"); p.get_by_role("button", name="Annulla").click(); assert leaves(p) is False      # the Nurse's own reset
        p.locator("#nurse-heart").press_sequentially("1e"); assert p.locator("#nurse-heart").input_value() == "" and leaves(p) is True      # typed, not yet a number
        # a field the page keeps disabled is never sent: whatever it holds is not a reading to lose (the page itself leaves it empty)
        p.locator("#nurse-heart").fill(""); assert leaves(p) is False
        p.evaluate("()=>{const field=document.querySelector('#nurse-heart');field.disabled=true;field.value='70'}"); assert leaves(p) is False
    elif key == "EMPTY":
        activities(p); opened(p); assert leaves(p) is False; alba(p).first.click(); expect(banner(p)).to_contain_text("Alba QA"); expect(question(p)).to_have_count(0)
        encounter(p); go(p); expect(p.get_by_role("heading", name=OTHER)).to_be_visible(); expect(question(p)).to_have_count(0)
    elif key == "LOGOUT":                      # «Esci» of app.mjs is router.confirmLeave(endSession, {replace: true})
        encounter(p); p.locator("#nurse-heart").fill("70"); leave = "()=>window.__router.confirmLeave(()=>{window.__out=(window.__out||0)+1},{replace:true})"
        p.evaluate(leave); stay(p); assert not p.evaluate("()=>window.__out"); p.evaluate(leave); out(p); p.wait_for_function("()=>window.__out===1")
    elif key == "EXPIRY":                      # the mandatory exit is immediate; nothing is kept and nothing comes back
        encounter(p); p.locator("#nurse-heart").fill("73"); p.locator("#nurse-notes").fill("Nota riservata QA"); go(p); unsaved(p)
        p.evaluate("()=>window.__router.navigate('/staff/login',{replace:true,force:true})"); expect(p.get_by_role("heading", name=OTHER)).to_be_visible(); assert path(p) == "/staff/login" and leaves(p) is False
        assert p.evaluate("()=>localStorage.length+sessionStorage.length") == 0 and "riservata" not in p.evaluate("()=>JSON.stringify(history.state)+document.cookie")
        encounter(p); expect(p.locator("#nurse-heart")).to_have_value(""); expect(p.locator("#nurse-notes")).to_have_value(""); assert leaves(p) is False
    elif key == "SENDING":                     # the value being sent is the matter of the other question; what is typed meanwhile is unsaved
        encounter(p, hold=["createObservation"]); p.locator("#nurse-heart").fill("70"); save(p); held(p); go(p); asked(p).get_by_role("button", name="Resta qui").click()
        p.locator("#nurse-saturation").fill("98"); go(p); d = asked(p, unsaved=True); p.evaluate("()=>window.__release('createObservation')")
        expect(d.get_by_role("heading", name="Invio terminato")).to_be_visible(); expect(d).to_contain_text("perderai le modifiche non salvate"); d.get_by_role("button", name="Resta qui").click()
        expect(p.locator("#nurse-heart")).to_have_value(""); expect(p.locator("#nurse-saturation")).to_have_value("98"); go(p); stay(p)
        # recorded, with nothing else typed: nothing is lost and nothing is asked
        encounter(p, hold=["createObservation"]); p.locator("#nurse-heart").fill("70"); save(p); held(p); go(p); d = asked(p); p.evaluate("()=>window.__release('createObservation')")
        expect(d.get_by_role("heading", name="Invio terminato")).to_be_visible(); expect(d).not_to_contain_text("perderai"); d.get_by_role("button", name="Resta qui").click(); assert leaves(p) is False
    elif key == "PARTIAL":                     # one saved and one refused, not sent or unknown: only the second one is still there to lose
        for options in ({"writes": ["ok", "422:VALIDATION_ERROR"]}, {"issueErrorAt": [2, "429:RATE_LIMITED"]}, {"writes": ["ok", "network"]}):
            encounter(p, **options); p.locator("#nurse-heart").fill("70"); p.locator("#nurse-saturation").fill("98"); save(p); expect(p.locator(".nurse-message")).to_contain_text("salvata"); quiet(p)
            expect(p.locator("#nurse-heart")).to_have_value(""); expect(p.locator("#nurse-saturation")).to_have_value("98"); assert leaves(p) is True, options
            sent = len(calls(p, "createObservation")); go(p); out(p); expect(p.get_by_role("heading", name=OTHER)).to_be_visible(); p.wait_for_timeout(150); assert len(calls(p, "createObservation")) == sent, "sent again"
    elif key == "REREAD":                      # the re-read after an uncertain outcome empties the form: other values are asked about first
        reread = lambda: p.get_by_role("button", name="Rileggi le rilevazioni").click(); ask = p.get_by_role("dialog", name="Azzerare i valori non salvati?")
        encounter(p, writes=["network"]); p.locator("#nurse-heart").fill("70"); p.locator("#nurse-saturation").fill("98"); save(p); expect(p.locator(".nurse-message")).to_contain_text("Esito non confermato"); quiet(p)
        before = reads(p); reread(); expect(ask).to_contain_text("non ancora inviati"); ask.get_by_role("button", name="Indietro").click(); expect(ask).to_have_count(0); expect(p.locator("#nurse-saturation")).to_have_value("98"); assert reads(p) == before
        reread(); ask.get_by_role("button", name="Rileggi e azzera").click(); expect(ask).to_have_count(0); expect(p.locator(".nurse-message")).to_have_count(0); expect(p.locator("#nurse-saturation")).to_have_value(""); assert reads(p) == before + 1
        encounter(p, writes=["network"]); p.locator("#nurse-heart").fill("70"); save(p); expect(p.locator(".nurse-message")).to_contain_text("Esito non confermato"); quiet(p); before = reads(p)
        reread(); expect(p.locator(".nurse-message")).to_have_count(0); expect(ask).to_have_count(0); assert reads(p) == before + 1 and len(calls(p, "createObservation")) == 1      # nothing else typed: as before
    elif key == "SAVED":
        encounter(p); p.locator("#nurse-heart").fill("70"); p.locator("#nurse-saturation").fill("98"); save(p); expect(p.locator(".nurse-message")).to_contain_text("2 rilevazioni salvate"); assert leaves(p) is False
    elif key == "REVIEW":                      # going back from the review leaves the values unsaved, and a change of route closes nothing silently
        encounter(p); p.locator("#nurse-heart").fill("70"); p.get_by_role("button", name="Salva rilevazioni").click(); p.locator("dialog[open]").get_by_role("button", name="Torna ai campi").click()
        go(p); stay(p); expect(p.locator("#nurse-heart")).to_have_value("70")
    elif key == "ROUTES":                      # the two routes of the application give the page the guard of the router
        encounter(p)
        for call in ("clinicalToday({ ...shared })", "clinicalEncounter({ ...shared, id: 'e1' })", "clinicalEncounter({ ...shared, id: 'e1', section: 'observations' })"):
            assert p.evaluate("async()=>{const {clinicalToday,clinicalEncounter}=await import('/js/clinical-pages.mjs');let guard=null;const shared={api:window.__api,session:{active_role:{role_code:'NURSE'}},"
                              "setLeaveGuard:(g)=>{guard=g},holdLeave:()=>()=>{},confirmLeave:(a)=>a()};const page=" + call + ";document.querySelector('#app').replaceChildren(page);"
                              "for(let i=0;i<100&&!page.querySelector('#nurse-heart');i++)await new Promise(r=>setTimeout(r,10));const form=page.querySelector('#nurse-heart');if(!form)return " + json.dumps("Today" in call) + "&&guard?.()===false;"
                              "form.disabled=false;const before=guard?.();form.value='70';return before===false&&guard()===true}"), call
    elif key == "KEYBOARD":                    # Escape stays, focus comes back to where the Nurse was
        activities(p); opened(p); p.locator("#nurse-heart").fill("70"); trigger = alba(p).first
        trigger.focus(); p.keyboard.press("Enter"); unsaved(p); p.keyboard.press("Escape"); expect(question(p)).to_have_count(0); expect(trigger).to_be_focused(); expect(p.locator("#nurse-heart")).to_have_value("70")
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
