"""C08-G: accessibility contracts (R01-BL-05, 10, 25, 26, 27, A11Y-PLACEHOLDER). Production modules and CSS in a real Chromium:
a component gate, not a conformity claim; screen readers are not exercised here."""
from pathlib import Path
import argparse, json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c05_doctor_contracts import FIXTURE as DOCTOR, mount as mount_doctor  # noqa: E402
from browser_c06_nurse_contracts import NURSE_FIXTURE, mount as mount_nurse  # noqa: E402
from browser_c07_manager_contracts import FIXTURE as MANAGER, mount as mount_manager  # noqa: E402

CASES = {}
# WCAG relative luminance and contrast of two computed CSS colours, opaque backgrounds only.
CONTRAST = """([a,b])=>{const l=(c)=>{const v=c.match(/[0-9.]+/g).slice(0,3).map(Number).map(x=>x/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]};const [x,y]=[l(a),l(b)].sort((m,n)=>n-m);return (x+.05)/(y+.05)}"""


def case(function):
    CASES[function.__name__.upper()] = function
    return function


def css(locator, name, pseudo=None):
    return locator.evaluate("(e,[n,p])=>getComputedStyle(e,p)[n]", [name, pseudo])


def deactivation(p):
    mount_manager(p, "practitioners", {"orgWide": True}); p.locator(".gov-detail").get_by_role("button", name="Disattiva professionista").click()
    dialog = p.get_by_role("dialog", name="Disattivare Daria Dimostrativa?"); expect(dialog).to_be_visible(); return dialog


@case
def danger_hover(p):
    """BL-05: a destructive button stays a destructive colour under the pointer."""
    button = deactivation(p).get_by_role("button", name="Disattiva professionista")
    resting = css(button, "backgroundColor"); button.hover(); p.wait_for_timeout(400); hovered = css(button, "backgroundColor")
    red, green, blue = [float(v) for v in hovered[4:-1].split(",")]
    assert red > 2 * max(green, blue) and hovered != resting, (resting, hovered)
    assert p.evaluate(CONTRAST, [css(button, "color"), hovered]) >= 4.5


@case
def dialog_title_first(p):
    """BL-10: the dialog is taller than the window: it opens on its title, and both commands stay in view."""
    for width, height in ((320, 516), (390, 560), (1280, 516)):
        p.set_viewport_size({"width": width, "height": height}); dialog = deactivation(p); title = dialog.get_by_role("heading", name="Disattivare Daria Dimostrativa?")
        expect(title).to_be_focused(); expect(title).to_be_in_viewport(ratio=1)
        for name in ("Indietro", "Disattiva professionista"):
            button = dialog.get_by_role("button", name=name); expect(button).to_be_in_viewport(ratio=1)
            assert button.evaluate("(e)=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}"), (width, name)
        reason = dialog.get_by_label("Motivo"); reason.focus(); reason.evaluate("(e)=>e.scrollIntoView({block:'nearest'})")
        assert reason.evaluate("(e)=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}"), (width, "the reason is under the bar")
        p.keyboard.press("Escape"); expect(dialog).to_have_count(0); expect(p.locator(".gov-detail").get_by_role("button", name="Disattiva professionista")).to_be_focused()


@case
def reload_error_heading(p):
    """BL-25: when a later reading replaces the whole page with an error, the error is the page title."""
    p.evaluate("""async()=>{const {keepPageHeading}=await import('/js/router.mjs');const {serviceError,pageHeader}=await import('/js/components.mjs');const root=document.querySelector('#app');
      const main=document.createElement('main');main.append(pageHeader('Visita'));root.replaceChildren(main);window.__abort=new AbortController();keepPageHeading({root,signal:window.__abort.signal});window.__error=()=>main.replaceChildren(serviceError({status:503},()=>{}));
      window.__part=()=>{main.replaceChildren(pageHeader('Visita'),serviceError({status:503},()=>{}))};}""")
    p.evaluate("()=>window.__error()"); expect(p.locator("main h1")).to_have_text("Il servizio è temporaneamente non disponibile."); expect(p.locator("main h2")).to_have_count(0)
    p.evaluate("()=>window.__part()"); expect(p.locator("main h1")).to_have_text("Visita"); expect(p.locator("main .service-error h2")).to_have_count(1)
    p.evaluate("()=>{window.__abort.abort();window.__error()}"); p.wait_for_timeout(50); expect(p.locator("main h1")).to_have_count(0)


@case
def doctor_lists_ready(p):
    """Found on the real stack: the pages «Pazienti» and «Referti» were drawn inside the loading placeholder, so the whole list
    stayed a busy status region that a screen reader may skip."""
    script = """async([page,broken])=>{const m=await import('/js/doctor-pages.mjs');const row={public_id:'e1',patient:{public_id:'p1',display_name:'Prova Sintetica',date_of_birth:'1980-01-01'},appointment:{service_name:'Visita',starts_at:'2026-12-16T09:00:00Z'},status:'IN_PROGRESS',report_type:'VISIT',created_at:'2026-12-16T09:00:00Z'};
      const answer=async()=>{if(broken)throw Object.assign(new Error('x'),{status:503});return {payload:{items:[row],total:1,page:1,page_size:100,links:{next:null}}}};
      const main=document.createElement('main');document.querySelector('#app').replaceChildren(main);main.append(m[page]({api:{listEncounters:answer,listReports:answer}}))}"""
    for page in ("doctorPatientsPage", "doctorReportsPage"):
        for broken in (False, True):
            p.evaluate(script, [page, broken]); ready = p.locator("main .service-error") if broken else p.locator("main").get_by_role("link", name="Apri"); expect(ready.first).to_be_visible()
            expect(p.locator("main [aria-busy=true]")).to_have_count(0, timeout=1500); assert ready.first.evaluate("(e)=>!e.closest('[role=status]')"), (page, broken)


@case
def forced_focus(p):
    """BL-26: in forced colours a message that takes the focus by itself has an outline; the page region does not."""
    mount_doctor(p, "observations", {"fail": {"createObservation": "422:VALIDATION_ERROR"}}); p.emulate_media(forced_colors="active")
    p.evaluate("""async()=>{const {alertBox}=await import('/js/components.mjs');const a=alertBox('Prova','danger');a.tabIndex=-1;a.id='probe';document.querySelector('#main-content').prepend(a);a.focus()}""")
    assert css(p.locator("#probe"), "outlineStyle") == "solid" and float(css(p.locator("#probe"), "outlineWidth")[:-2]) >= 2
    p.locator("#main-content").evaluate("(e)=>e.focus()"); assert css(p.locator("#main-content"), "outlineStyle") == "none"


@case
def review_summary_rows(p):
    """BL-12: in the booking review of Reception the label and the value are never glued together, at any width."""
    p.evaluate("""()=>{const row=document.createElement('div');row.className='reception-review-summary-row';row.innerHTML='<span class="icon">i</span><span class="reception-review-summary-label">Paziente</span><span class="reception-review-summary-value"><strong>Alba Esempio</strong><small>1 gen 1981</small></span><button class="button reception-review-modify">Modifica</button>';
      const list=document.createElement('div');list.className='reception-review-summary-list';list.append(row);document.querySelector('#app').replaceChildren(list)}""")
    for width in (320, 390, 547, 768, 1000, 1024, 1280):
        p.set_viewport_size({"width": width, "height": 800})
        box = lambda selector: p.locator(selector).bounding_box()
        label, value, name, note = box(".reception-review-summary-label"), box(".reception-review-summary-value"), box(".reception-review-summary-value strong"), box(".reception-review-summary-value small")
        assert value["x"] - (label["x"] + label["width"]) >= 6 or value["y"] >= label["y"] + label["height"], (width, label, value)
        assert note["y"] >= name["y"] + name["height"] - 1, (width, name, note)
        assert p.evaluate("()=>document.documentElement.scrollWidth<=innerWidth"), width


REFUSED = {"422:VALIDATION_ERROR": False, "409:LOCK_WAIT_TIMEOUT": False, "network": True}


@case
def low_window_header(p):
    """BL-26: zoom 400% (320x225 CSS px): the beginning of the message that has the focus is on screen and nothing covers it;
    the identity of the patient stays in view (CS-07). At an ordinary height the header stays where it was."""
    p.evaluate("async()=>{const {revealMessage}=await import('/js/components.mjs');document.addEventListener('focusin',revealMessage)}")
    for height in (225, 256):
        p.set_viewport_size({"width": 320, "height": height})
        for kind, uncertain in REFUSED.items():
            mount_doctor(p, "observations", {"moreCodes": True, "fail": {"createObservation": kind}}); f = p.locator("#doctor-observation-form")
            f.locator("select[name=clinical_code_public_id]").select_option("c-obs"); f.locator("[name=value_numeric]").fill("120"); f.get_by_role("button", name="Registra", exact=True).click()
            alert = p.locator("main .alert--warning" if uncertain else "main .alert--danger").first; expect(alert).to_be_focused(); p.wait_for_timeout(500)
            seen = alert.evaluate("""(a)=>{const r=a.getBoundingClientRect();const t=document.elementFromPoint(r.x+r.width/2,r.y+4);return {y:r.y,height:r.height,top:t?.className||t?.tagName||null,ok:a.contains(t)}}""")
            assert seen["ok"], (height, kind, seen)
            context = p.locator(".clinical-patient-context"); expect(context).to_be_in_viewport()
            assert context.evaluate("(c)=>{const r=c.getBoundingClientRect();return c.contains(document.elementFromPoint(r.x+r.width/2,r.y+6))}"), (height, kind, "the header covers the identity of the patient")
    p.set_viewport_size({"width": 390, "height": 844}); mount_doctor(p, "observations", {}); p.evaluate("()=>window.scrollTo(0,600)"); expect(p.locator(".app-header")).to_be_in_viewport()


@case
def nurse_landmarks(p):
    """BL-27: no complementary region inside another one."""
    mount_nurse(p, "today", {}); expect(p.locator(".nurse-scope-notice").first).to_be_visible(); expect(p.locator("aside aside")).to_have_count(0); expect(p.locator(".nurse-sidebar [role=note]")).to_have_count(1)


@case
def placeholder(p):
    """A11Y-PLACEHOLDER: the placeholder text has a margin over 4.5:1 (it was 4.61, the default of the browser)."""
    mount_manager(p, "staff", {}); field = p.locator("main input[placeholder]").first; expect(field).to_be_visible()
    ratio = p.evaluate(CONTRAST, [css(field, "color", "::placeholder"), css(field, "backgroundColor")]); assert ratio >= 5, ratio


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
            page.route("**/__manager__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=MANAGER))
            page.route("**/__nurse__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=NURSE_FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__")
                page.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
                CASES[args.case](page); assert not errors, errors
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
