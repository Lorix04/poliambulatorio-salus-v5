"""R01-BL-17: the outcome of a parameter, allergy, problem or medication recorded by the Doctor belongs to the page that
recorded it. Production ES modules in a real Chromium with the fake API of the Doctor bench (component gate; the proof with
the real router and the real API is tests_v2/test_r01_keyed_outcome_journey.py).

The defect concerns where the MESSAGE appears («Voce registrata… Non ripetere l'operazione» on the next patient): no clinical
datum was lost or written on another patient. `leave` does what app.mjs does on navigation: it replaces the whole page and
writes the name of the new one in #route-status. `quiet` covers the 100 ms announcement timer before a negative assertion."""
from pathlib import Path
import argparse, json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c05_doctor_contracts import FIXTURE, calls, mount  # noqa: E402
from browser_r01_report_draft_contracts import held, quiet  # noqa: E402

FLOWS = {  # flow: (view, API method, button that opens the form, code, confirmed message)
    "observations": ("observations", "createObservation", None, "c-obs", "Parametro registrato."),
    "allergies": ("conditions", "createClinicalAssertion", "Aggiungi allergia", "c-allergy", "Voce registrata."),
    "problems": ("conditions", "createClinicalAssertion", "Aggiungi problema", "c-problem", "Voce registrata."),
    "medications": ("conditions", "createClinicalAssertion", "Aggiungi farmaco", "c-medication", "Voce registrata."),
}
OTHER = "Accesso di un altro paziente"
LEAVE = """(title)=>{const next=document.createElement('main');next.id='main-content';next.tabIndex=-1;const h=document.createElement('h1');
  h.textContent=title;next.append(h);document.querySelector('#main-content').replaceWith(next);document.querySelector('#route-status').textContent='Pagina '+title}"""
DIALOG = "()=>{const d=document.createElement('dialog');d.id='other';d.textContent='Sessione';document.body.append(d);d.showModal()}"
CLOSE = "()=>{const d=document.querySelector('#other');d.close();d.remove()}"


def form(p, flow):
    return p.locator("#doctor-observation-form") if flow == "observations" else p.locator("form.doctor-inline-form:not([hidden])")


def ready(p, flow, options=None):
    view, _method, opener, code, _message = FLOWS[flow]
    mount(p, view, {"moreCodes": True, **(options or {})})
    if opener: p.get_by_role("button", name=opener).click()
    f = form(p, flow); f.locator("select[name=clinical_code_public_id]").select_option(code)
    if flow == "observations": f.locator("[name=value_numeric]").fill("120")
    return f


def send(f): f.get_by_role("button", name="Registra", exact=True).click()
def status(p): return p.locator("#route-status").inner_text()


def wrong(p, when):
    """What the previous page did to the page opened meanwhile (empty when nothing); every combination is reported."""
    quiet(p); found = []
    text = p.locator("#main-content").inner_text().strip()
    if text != OTHER: found.append(f"{when}: outcome SHOWN on another patient's page: {text[:60]!r}")
    if status(p) != f"Pagina {OTHER}": found.append(f"{when}: outcome ANNOUNCED on another patient's page: {status(p)[:60]!r}")
    if not p.evaluate("()=>document.activeElement===document.body"): found.append(f"{when}: FOCUS moved on another patient's page")
    return found


def shared(p, flow):
    """The other users of the same helper: an attachment, the invalidation of an access, a finalized report."""
    found = []
    if flow == "upload":
        for outcome in ("ok", "network"):
            mount(p, "detail", {"report": "FINAL"}); p.evaluate("k=>{__hold('getReport');if(k)__failNext('getReport','network')}", outcome == "network")
            p.locator(".doctor-upload-form input[type=file]").set_input_files({"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"})
            held(p, "getReport"); p.evaluate(LEAVE, OTHER); p.evaluate("()=>__free('getReport')"); found += wrong(p, (flow, outcome, "left during the re-read"))
    else:
        if flow == "invalidation":
            mount(p, "summary"); p.get_by_role("button", name="Invalida accesso").click(); dialog = p.locator("dialog[open]")
            dialog.locator("select").select_option(index=1); confirm = dialog.get_by_role("button", name="Invalida accesso")
        else:
            mount(p, "detail", {"report": "DRAFT"}); p.get_by_role("button", name="Finalizza referto").click()
            confirm = p.locator("dialog[open]").get_by_role("button", name="Finalizza", exact=True)
        p.evaluate("([src,title])=>{const leave=eval(src);const go=()=>{const a=document.activeElement;if(document.querySelector('dialog[open]')||!a?.matches('#main-content h1')||document.querySelector('[name=body]'))setTimeout(go,0);"
                   "else{window.__early=document.querySelector('#route-status').textContent;leave(title)}};window.__early=null;window.__go=go}", [LEAVE, OTHER])
        confirm.evaluate("b=>{b.click();window.__go()}"); p.wait_for_function("()=>window.__early!==null"); assert p.evaluate("()=>window.__early") == "", flow
        found += wrong(p, (flow, "left before the announcement"))
    assert not found, "\n".join(["", *found])


def case(p, key, flow):
    if key == "SHARED_HELPER": return shared(p, flow)
    _view, method, _opener, _code, message = FLOWS[flow]
    written = lambda: len(calls(p, method))  # noqa: E731
    found = []
    if key == "SAME_PAGE":                          # legitimate outcomes: confirmed, confirmed with a failed re-read, refused
        for under in (False, True):
            f = ready(p, flow); p.evaluate("()=>__hold('getEncounter')"); send(f); held(p, "getEncounter")
            if under: p.evaluate(DIALOG)
            p.evaluate("()=>__free('getEncounter')")
            if under: quiet(p); assert status(p) == "", "announced while the page was inert"; p.evaluate(CLOSE)
            p.wait_for_function("m=>document.activeElement?.matches('#main-content h1')&&document.querySelector('#route-status').textContent===m", arg=message)
            assert written() == 1
            f = ready(p, flow); p.evaluate("()=>{__hold('getEncounter');__failNext('getEncounter','network')}"); send(f); held(p, "getEncounter")
            if under: p.evaluate(DIALOG)
            p.evaluate("()=>__free('getEncounter')")
            if under: quiet(p); expect(p.locator(".doctor-refresh-failed")).to_have_count(0); p.evaluate(CLOSE)
            box = p.locator("#main-content > .doctor-refresh-failed"); expect(box).to_be_focused(); expect(box).to_contain_text(message)
            expect(p.locator("#route-status")).to_contain_text(message); assert written() == 1
        f = ready(p, flow, {"fail": {method: "409:INVALID_STATE_TRANSITION"}}); send(f)
        expect(f.locator(":scope > .alert")).to_be_focused(); assert message not in status(p)
        return
    if key == "LEFT_DURING_RELOAD":                 # the write is confirmed, the Doctor opens another patient during the re-read
        for outcome in ("ok", "network"):
            for under in (False, True):
                when = (outcome, "under a dialog" if under else "no dialog")
                f = ready(p, flow); p.evaluate("k=>{__hold('getEncounter');if(k)__failNext('getEncounter','network')}", outcome == "network")
                send(f); held(p, "getEncounter"); assert written() == 1
                if under: p.evaluate(DIALOG); p.evaluate("()=>__free('getEncounter')"); quiet(p); p.evaluate(LEAVE, OTHER); p.evaluate(CLOSE)
                else: p.evaluate(LEAVE, OTHER); p.evaluate("()=>__free('getEncounter')")
                found += wrong(p, when); assert written() == 1, when
        assert not found, "\n".join(["", *found])
        return
    if key == "LEFT_DURING_WRITE":                  # the Doctor opens another patient before the server answers
        for outcome in ("ok", "reload fails", "refused", "lost"):
            for under in (False, True):
                when = (outcome, "under a dialog" if under else "no dialog")
                f = ready(p, flow); p.evaluate("m=>__hold(m)", method)
                if outcome in ("refused", "lost"): p.evaluate("([m,k])=>__failNext(m,k)", [method, "409:INVALID_STATE_TRANSITION" if outcome == "refused" else "network"])
                if outcome == "reload fails": p.evaluate("()=>__failNext('getEncounter','network')")
                send(f); held(p, method)
                if under: p.evaluate(DIALOG)
                p.evaluate(LEAVE, OTHER); p.evaluate("m=>__free(m)", method)
                if under: quiet(p); p.evaluate(CLOSE)
                found += wrong(p, when); assert written() == 1, when
        assert not found, "\n".join(["", *found])
        return
    if key == "LEFT_BEFORE_ANNOUNCEMENT":           # the page changes inside the delay of the announcement (100 ms)
        for outcome in ("ok", "network"):
            f = ready(p, flow); p.evaluate("k=>{__hold('getEncounter');if(k)__failNext('getEncounter','network')}", outcome == "network")
            send(f); held(p, "getEncounter")
            # leave as soon as the outcome reached the page (focus moved), before its delayed announcement is written
            early = p.evaluate("""([src,title])=>new Promise(done=>{const leave=eval(src);const go=()=>{const a=document.activeElement;
                if(a?.matches('#main-content h1,.doctor-refresh-failed')){const said=document.querySelector('#route-status').textContent;leave(title);done(said)}else setTimeout(go,0)};__free('getEncounter');go()})""", [LEAVE, OTHER])
            assert early == "", (outcome, "the page was not left before the announcement", early)
            found += wrong(p, (outcome, "left before the announcement"))
        assert not found, "\n".join(["", *found])
        return
    raise ValueError(key)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); args = parser.parse_args()
    key, _, flow = args.case.partition("@")
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="it-IT", timezone_id="Europe/Rome")
            page = context.new_page(); page.set_default_timeout(4000); errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/__doctor__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__")
                page.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
                case(page, key, flow); assert not errors, errors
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
