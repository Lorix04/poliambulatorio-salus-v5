"""R01-A (DR-DRAFT-WINDOW): integrity of the Doctor report editor while requests are in flight. Production ES modules in a
real Chromium with a fake API that keeps versions and If-Match like the server (component gate; the real API + PostgreSQL
proof is tests_v2/test_r01_report_draft_journey.py). All waits are on observable states; `quiet` only lets pending
microtasks and the 100 ms announcement timer run before a negative assertion."""
from pathlib import Path
import argparse, json, re, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402
from browser_c05_doctor_contracts import FIXTURE, calls, mount  # noqa: E402

BASE = "Anamnesi\nRiga uno\nRiga due\nConclusioni\nTerapia:\n- farmaco A"
ALERT = ".doctor-report-editor > .alert"


def area(p): return p.locator("textarea[name=body]")
def save(p): return p.get_by_role("button", name=re.compile("Salva bozza|Salvataggio"))
def finalize(p): return p.get_by_role("button", name="Finalizza referto")
def state_line(p): return p.locator(".doctor-draft-status")
def alert(p): return p.locator(ALERT)
def changes(p, action=None): return [c for c in calls(p, "changeReport") if action is None or c[2] == action]
def stored(p): return p.evaluate("()=>({status:__state.report.status,version:__state.report.version??2,body:__state.report.versions.at(-1).body})")
def route_status(p, text): expect(p.locator("#route-status")).to_contain_text(text)
def no_dialog_open(p): expect(p.locator("dialog[open]")).to_have_count(0)
def readonly(p): return area(p).evaluate("e=>e.readOnly")


def wait_calls(p, name, count):
    p.wait_for_function("([n,c])=>window.__calls.filter(x=>x[0]===n).length>=c", arg=[name, count])


def held(p, name, count=1):
    p.wait_for_function("([n,c])=>(window.__held[n]||[]).length>=c", arg=[name, count])


def other_session(p, body="Testo di un’altra sessione", status=None):
    p.evaluate("""([b,s])=>{const r=structuredClone(__state.report);r.version=(r.version??2)+1;r.versions.at(-1).body=b;
      if(s){r.status=s;r.versions.at(-1).status=s}__state.report=r}""", [body, status])


def quiet(p):
    p.evaluate("()=>new Promise(r=>setTimeout(r,250))")


def confirm_finalize(p):
    finalize(p).click()
    p.locator("dialog[open]").get_by_role("button", name="Finalizza", exact=True).click()


def typing(p, key, view):
    mount(p, view, {"report": "DRAFT"})
    if key == "TYPE_DURING_SAVE":
        area(p).fill("Testo inviato")
        p.evaluate("()=>__hold('changeReport')"); save(p).click(); held(p, "changeReport")
        expect(area(p)).to_be_editable()
        area(p).focus(); p.keyboard.press("Control+End"); p.keyboard.type(" e aggiunta")
        expect(area(p)).to_have_value("Testo inviato e aggiunta")
        expect(state_line(p)).to_contain_text("Salvataggio in corso")
        expect(finalize(p)).to_be_disabled()
        save(p).evaluate("b=>b.click()")                           # a second click sends nothing
        area(p).evaluate("e=>e.setSelectionRange(3,9)")
        p.evaluate("()=>__free('changeReport')")
        expect(state_line(p)).to_contain_text("modifiche successive non sono ancora salvate")
        wait_calls(p, "getReport", 2); quiet(p)
        expect(area(p)).to_have_value("Testo inviato e aggiunta")
        assert area(p).evaluate("e=>[document.activeElement===e,e.selectionStart,e.selectionEnd]") == [True, 3, 9]
        expect(finalize(p)).to_be_disabled()
        assert [c[3]["body"] for c in changes(p)] == ["Testo inviato"] and stored(p)["body"] == "Testo inviato"
        status = p.locator("#route-status").inner_text()
        assert "Bozza salvata" in status and "non sono ancora salvate" in status, status
        save(p).click(); expect(finalize(p)).to_be_enabled()
        assert stored(p) == {"status": "DRAFT", "version": 4, "body": "Testo inviato e aggiunta"}
        assert [c[4] for c in changes(p)] == ['"report:r1:2"', '"report:r1:3"']
        return
    names = ("getReport", "getEncounter", "getDossier")
    for name in names: p.evaluate("n=>__hold(n)", name)
    area(p).fill("Testo salvato"); save(p).click()
    p.wait_for_function("()=>Object.values(__held).some(x=>x.length)")
    area(p).fill("Testo salvato, poi ancora"); area(p).evaluate("e=>e.setSelectionRange(5,5)")
    for _ in range(4):
        for name in names: p.evaluate("n=>__free(n)", name)
        quiet(p)
    expect(area(p)).to_have_value("Testo salvato, poi ancora")
    assert area(p).evaluate("e=>[document.activeElement===e,e.selectionStart]") == [True, 5]
    expect(state_line(p)).to_contain_text("non sono ancora salvate"); expect(finalize(p)).to_be_disabled()
    assert stored(p)["body"] == "Testo salvato" and len(changes(p)) == 1


def finalizing(p, key, view):
    mount(p, view, {"report": "DRAFT"})
    if key == "FINALIZE_RULES":
        area(p).fill("Modificato"); expect(finalize(p)).to_be_disabled(); expect(state_line(p)).to_contain_text("Modifiche non salvate")
        finalize(p).evaluate("b=>{b.disabled=false;b.click()}"); no_dialog_open(p); assert not changes(p)
        p.evaluate("()=>__hold('changeReport')"); save(p).click(); held(p, "changeReport")
        finalize(p).evaluate("b=>{b.disabled=false;b.click()}"); no_dialog_open(p)
        p.evaluate("()=>__free('changeReport')"); expect(state_line(p)).to_contain_text("Bozza salvata"); expect(finalize(p)).to_be_enabled()
        assert not changes(p, "finalize"), "finalized without an explicit command"
        # the content changes under the open dialog: the confirmation is refused, visibly
        finalize(p).click(); area(p).evaluate("e=>{e.value='Cambiato';e.dispatchEvent(new Event('input',{bubbles:true}))}")
        p.locator("dialog[open]").get_by_role("button", name="Finalizza", exact=True).click()
        expect(alert(p)).to_contain_text("non salvate"); assert not changes(p, "finalize")
    elif key == "FINALIZE_LOCK":
        p.evaluate("()=>__hold('changeReport')"); confirm_finalize(p); held(p, "changeReport")
        assert readonly(p), "the text is editable while the finalization is in flight"
        p.evaluate("()=>__free('changeReport')"); route_status(p, "Referto finalizzato.")
        assert stored(p) == {"status": "FINAL", "version": 3, "body": BASE}
    elif key == "FINALIZE_REFUSED":
        area(p).fill("Salvato"); save(p).click(); expect(finalize(p)).to_be_enabled(); wait_calls(p, "getReport", 2); quiet(p)
        other_session(p); confirm_finalize(p); no_dialog_open(p)
        expect(alert(p)).to_contain_text("altra sessione")
        p.wait_for_function("s=>document.activeElement.matches(s)", arg=ALERT)
        quiet(p); expect(alert(p)).to_be_visible(); expect(area(p)).to_have_value("Salvato"); expect(finalize(p)).to_be_disabled()
        assert stored(p)["status"] == "DRAFT" and len(changes(p, "finalize")) == 1
        assert "finalizzato" not in p.locator("#route-status").inner_text()
    else:  # FINALIZE_LOST
        p.evaluate("()=>__loseResponse('changeReport')"); confirm_finalize(p); no_dialog_open(p)
        expect(alert(p)).to_contain_text("Esito non confermato"); assert readonly(p); quiet(p)
        assert "Referto finalizzato" not in p.locator("#route-status").inner_text()
        p.get_by_role("button", name="Verifica l’esito").click(); route_status(p, "Referto finalizzato."); assert len(changes(p)) == 1
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','500')"); confirm_finalize(p)
        p.get_by_role("button", name="Verifica l’esito").click()
        expect(alert(p)).to_contain_text("non risulta"); expect(area(p)).to_be_editable(); expect(finalize(p)).to_be_enabled()
        assert stored(p)["status"] == "DRAFT"


def conflicts(p, key, view):
    mount(p, view, {"report": "DRAFT"})
    area(p).fill("Mio testo"); other_session(p, status="FINAL" if key == "CONFLICT_STATE" else None); save(p).click()
    expect(alert(p)).to_contain_text("altra sessione")
    expect(area(p)).to_have_value("Mio testo"); expect(finalize(p)).to_be_disabled()
    save(p).evaluate("b=>b.click()"); quiet(p); assert len(changes(p)) == 1, "a conflict was resent"
    compare = p.get_by_role("button", name="Confronta con la versione salvata")
    if key == "CONFLICT_STATE":
        compare.click(); expect(alert(p)).to_contain_text("non è più una bozza")
        expect(area(p)).to_have_value("Mio testo"); assert readonly(p)
        save(p).evaluate("b=>b.click()"); quiet(p); assert len(changes(p)) == 1 and stored(p)["status"] == "FINAL"
        return
    area(p).fill("Mio testo bis")                                  # still editable during the conflict
    compare.click()
    panel = p.locator(".doctor-draft-compare"); expect(panel).to_contain_text("Testo di un’altra sessione")
    assert len(changes(p)) == 1 and area(p).input_value() == "Mio testo bis"
    expect(panel.get_by_role("heading", level=2, name="Versione salvata sul server")).to_be_focused()     # no level is skipped under the page h1
    if key == "CONFLICT_KEEP":
        panel.get_by_role("button", name="Continua con il mio testo").click()
        expect(panel).to_have_count(0); expect(area(p)).to_have_value("Mio testo bis"); expect(finalize(p)).to_be_disabled()
        quiet(p); assert len(changes(p)) == 1 and stored(p)["body"] == "Testo di un’altra sessione", "written without an explicit save"
        save(p).click(); expect(finalize(p)).to_be_enabled(); assert stored(p) == {"status": "DRAFT", "version": 4, "body": "Mio testo bis"}
    else:
        panel.get_by_role("button", name="Usa la versione salvata").click()
        expect(area(p)).to_have_value("Testo di un’altra sessione"); expect(finalize(p)).to_be_enabled(); assert len(changes(p)) == 1


def uncertain(p, key, view):
    mount(p, view, {"report": "DRAFT"})
    area(p).fill("Inviato"); verify = p.get_by_role("button", name="Verifica l’esito")
    if key == "LOST_AFTER_COMMIT_OTHER":
        p.evaluate("()=>__failNext('changeReport','network')"); save(p).click(); other_session(p); verify.click()
        expect(p.locator(".doctor-draft-compare")).to_contain_text("Testo di un’altra sessione")
        quiet(p); assert "Bozza salvata" not in p.locator("#route-status").inner_text()
        expect(area(p)).to_have_value("Inviato"); return
    if key == "VERIFY_FAILS":
        p.evaluate("()=>__loseResponse('changeReport')"); save(p).click(); expect(verify).to_be_visible()
        p.evaluate("()=>__failNext('getReport','network')"); verify.click()
        expect(alert(p)).to_contain_text("verifica non è riuscita"); expect(area(p)).to_have_value("Inviato")
        expect(finalize(p)).to_be_disabled(); verify.click(); route_status(p, "Bozza salvata.")
        assert len(changes(p)) == 1; return
    after = key == "LOST_AFTER_COMMIT"
    p.evaluate("()=>__loseResponse('changeReport')" if after else "()=>__failNext('changeReport','network')")
    save(p).click(); expect(alert(p)).to_contain_text("Esito non confermato")
    area(p).fill("Inviato e poi"); quiet(p)
    assert "Bozza salvata" not in p.locator("#route-status").inner_text()
    expect(finalize(p)).to_be_disabled(); save(p).evaluate("b=>b.click()"); quiet(p); assert len(changes(p)) == 1, "an uncertain save was resent"
    verify.click()
    if after:
        route_status(p, "Bozza salvata."); expect(state_line(p)).to_contain_text("non sono ancora salvate")
    else:
        expect(alert(p)).to_contain_text("non risulta registrato")
    expect(area(p)).to_have_value("Inviato e poi"); assert len(changes(p)) == 1
    save(p).click(); expect(finalize(p)).to_be_enabled()
    assert stored(p) == {"status": "DRAFT", "version": 4 if after else 3, "body": "Inviato e poi"}


def review(p, key, view):
    """Corrections after the independent reviews RV-R01-01, RV-R01-04 and RV-R01-05."""
    verify = p.get_by_role("button", name="Verifica l’esito")
    main = p.locator("main")
    if key == "TYPE_DURING_FAILURE":                                                # 01-F1: a late failure never steals the caret
        for kind, words in (("500", "Esito non confermato"), ("412:PRECONDITION_FAILED", "altra sessione"),
                            ("422:VALIDATION_ERROR", "Dati non validi"), ("409:INVALID_STATE_TRANSITION", "non consente")):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Inviato")
            p.evaluate("k=>{__hold('changeReport');__failNext('changeReport',k)}", kind); save(p).click()
            p.wait_for_function("()=>(window.__held.changeReport||[]).length>0")
            area(p).focus(); p.keyboard.press("Control+End"); p.keyboard.type(" e uno"); p.evaluate("()=>__free('changeReport')")
            expect(alert(p)).to_contain_text(words); p.keyboard.type(" due")
            expect(area(p)).to_have_value("Inviato e uno due"); expect(area(p)).to_be_focused()
            route_status(p, words)                                                  # announced, since the focus did not move
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Inviato")                # with the focus on the button the alert takes it
        p.evaluate("()=>__failNext('changeReport','500')"); save(p).click(); expect(alert(p)).to_be_focused()
        return
    if key == "REFRESH_VS_VERIFY":                                                  # 01-F2
        refresh = p.get_by_role("button", name="Aggiorna i dati della pagina")
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno")
        p.evaluate("()=>__failNext('getDossier','network')"); save(p).click()
        expect(refresh).to_be_enabled()
        area(p).fill("Due"); p.evaluate("()=>__loseResponse('changeReport')"); save(p).click(); expect(verify).to_be_visible()
        expect(refresh).to_be_disabled(); verify.click()                             # not offered while an outcome is unknown
        route_status(p, "Bozza salvata."); expect(finalize(p)).to_be_enabled(); assert len(changes(p)) == 2 and stored(p)["body"] == "Due"
        check = p.get_by_role("button", name="Verifica lo stato")                   # delta F2/N3: both readings offered after a 409
        for first in ("verify", "refresh"):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno")
            p.evaluate("()=>__failNext('getDossier','network')"); save(p).click(); expect(refresh).to_be_enabled()
            area(p).fill("Due"); p.evaluate("()=>__failNext('changeReport','409:INVALID_STATE_TRANSITION')"); save(p).click()
            expect(check).to_be_visible(); expect(refresh).to_be_enabled()
            p.evaluate("()=>__hold('getReport')")
            one, two = (check, refresh) if first == "verify" else (refresh, check)
            one.click(); held(p, "getReport", 1); two.click(); held(p, "getReport", 2); p.evaluate("()=>__free('getReport')")
            if first == "verify":                                                   # the check gave way and is offered again
                expect(refresh).to_have_count(0); expect(check).to_be_enabled(); assert "non è cambiato" not in alert(p).first.inner_text()
            else:                                                                   # the re-read gave way: the page still says it is old
                expect(alert(p).first).to_contain_text("non è cambiato"); expect(refresh).to_be_enabled()
            expect(area(p)).to_have_value("Due"); assert len(changes(p)) == 2
        return
    if key == "TYPE_DURING_VERIFY":                                                 # delta N2: the answer to a check never steals the caret
        for other in (True, False):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Inviato"); p.evaluate("()=>__loseResponse('changeReport')"); save(p).click()
            expect(verify).to_be_visible()
            if other: other_session(p)
            p.evaluate("()=>__hold('getReport')"); verify.click(); held(p, "getReport")
            area(p).focus(); p.keyboard.press("Control+End"); p.keyboard.type(" e uno"); p.evaluate("()=>__free('getReport')")
            if other: expect(p.locator(".doctor-draft-compare")).to_be_visible(); route_status(p, "Confronta")
            else: route_status(p, "Bozza salvata. Le modifiche successive")
            p.keyboard.type(" due"); expect(area(p)).to_have_value("Inviato e uno due"); expect(area(p)).to_be_focused()
        return
    if key == "STATE_REFUSAL":                                                      # 05-F2: 409 is not a version conflict
        check = p.get_by_role("button", name="Verifica lo stato")
        for action in ("save", "finalize"):
            mount(p, view, {"report": "DRAFT"})
            if action == "save": area(p).fill("Mio testo")
            p.evaluate("()=>__failNext('changeReport','409:INVALID_STATE_TRANSITION')")
            save(p).click() if action == "save" else confirm_finalize(p)
            expect(alert(p)).to_contain_text("non consente"); no_dialog_open(p)
            assert "altra sessione" not in alert(p).inner_text() and "altra sessione" not in state_line(p).inner_text()
            assert "diversa da quella di partenza" not in state_line(p).inner_text()
            assert p.get_by_role("button", name="Confronta con la versione salvata").count() == 0
            expect(area(p)).to_have_value("Mio testo" if action == "save" else BASE); expect(area(p)).to_be_editable()
            quiet(p); assert len(changes(p)) == 1 and stored(p)["status"] == "DRAFT"
            p.evaluate("()=>__failNext('getReport','network')"); check.click(); expect(alert(p)).to_contain_text("verifica non è riuscita")
            check.click(); expect(alert(p)).to_contain_text("non è cambiato"); assert len(changes(p)) == 1
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Mio testo")              # closed elsewhere: found by the explicit check
        p.evaluate("()=>__failNext('changeReport','409:INVALID_STATE_TRANSITION')"); save(p).click()
        other_session(p, status="FINAL"); check.click(); expect(alert(p)).to_contain_text("non è più una bozza")
        assert readonly(p); expect(area(p)).to_have_value("Mio testo")
        return
    if key == "FINALIZE_BLANK":                                                     # 05-F2 / 01-F8, 01-F3
        mount(p, view, {"report": "DRAFT"}); area(p).fill("  \n "); save(p).click()
        expect(state_line(p)).to_contain_text("vuoto"); expect(finalize(p)).to_be_disabled()
        finalize(p).evaluate("b=>{b.disabled=false;b.click()}"); no_dialog_open(p); assert not changes(p, "finalize")
        finalize(p).focus(); expect(finalize(p)).to_be_focused()                    # the reason is reachable from the button
        assert finalize(p).get_attribute("aria-describedby") == state_line(p).get_attribute("id")
        area(p).fill("Testo"); save(p).click(); expect(finalize(p)).to_be_enabled(); expect(state_line(p)).not_to_contain_text("vuoto")
        return
    if key == "CONFLICT_UNDER_DIALOG":                                              # 05-F3
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Salvato"); p.evaluate("()=>__hold('getReport')"); save(p).click(); held(p, "getReport")
        other_session(p); finalize(p).click(); dialog = p.locator("dialog[open]"); expect(dialog).to_be_visible()
        p.evaluate("()=>__free('getReport')"); expect(state_line(p)).to_contain_text("diversa da quella di partenza")
        dialog.get_by_role("button", name="Finalizza", exact=True).click(); no_dialog_open(p)
        expect(alert(p)).to_contain_text("altra sessione"); assert not changes(p, "finalize")
        p.get_by_role("button", name="Confronta con la versione salvata").click()
        expect(p.locator(".doctor-draft-compare")).to_contain_text("Testo di un’altra sessione")
        return
    if key == "ACCESS_LOST_OUTCOME":                                                # 05-F4: what is known is said, no more
        gone = "404:RESOURCE_NOT_FOUND"; never = "non sono state registrate"
        def lost(*present, absent=()):
            expect(main.locator(".alert").first).to_contain_text("non più disponibile"); expect(area(p)).to_have_count(0)
            text = main.inner_text()
            for words in present: assert words in text, (words, text)
            for words in absent: assert words not in text, (words, text)
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno"); p.evaluate("()=>__loseResponse('changeReport')"); save(p).click()
        expect(verify).to_be_visible(); p.evaluate("k=>__failNext('getReport',k)", gone); verify.click()
        lost("esito dell’ultimo salvataggio non è verificabile", absent=(never,))
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__loseResponse('changeReport')"); confirm_finalize(p)
        expect(verify).to_be_visible(); p.evaluate("k=>__failNext('getReport',k)", gone); verify.click()
        lost("esito della finalizzazione non è verificabile", absent=(never,))
        mount(p, view, {"report": "DRAFT"}); p.evaluate("k=>__failNext('changeReport',k)", gone); confirm_finalize(p)
        lost("Il referto non è stato finalizzato", absent=(never,))
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno"); p.evaluate("k=>__failNext('changeReport',k)", gone); save(p).click()
        lost(never)
        for later in (False, True):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno"); p.evaluate("k=>{__hold('getReport');__failNext('getReport',k)}", gone)
            save(p).click(); held(p, "getReport")
            if later: area(p).fill("Uno e poi")
            p.evaluate("()=>__free('getReport')")
            if later: lost("ultimo salvataggio è stato registrato", "Le modifiche successive non sono state registrate né conservate")
            else: lost("ultimo salvataggio è stato registrato", absent=(never,))
        return
    if key == "ACTION_REASON":                                                      # 06-F1, F3, F4: the reason stands next to the buttons, said once
        note = p.locator(".doctor-sticky-actions small"); allowed = "non potrà essere modificato direttamente"
        p.set_viewport_size({"width": 320, "height": 844}); mount(p, view, {"report": "DRAFT"}); expect(note).to_contain_text(allowed)
        normal = area(p).evaluate("e=>getComputedStyle(e).backgroundColor")
        area(p).fill("Uno"); expect(note).to_contain_text("Salva la bozza prima di finalizzare")
        p.evaluate("()=>__hold('changeReport')"); save(p).click(); held(p, "changeReport"); expect(note).to_contain_text("Salvataggio in corso")
        p.evaluate("()=>__free('changeReport')"); expect(note).to_contain_text(allowed)
        area(p).fill("  "); save(p).click(); expect(note).to_contain_text("vuoto")
        area(p).fill("Due"); p.evaluate("()=>__hold('getReport')"); save(p).click(); held(p, "getReport"); other_session(p); p.evaluate("()=>__free('getReport')")
        expect(alert(p)).to_contain_text("altra sessione"); expect(note).to_contain_text("Versione salvata diversa")
        route_status(p, "altra sessione"); route_status(p, "Il tuo testo resta nell’editor"); assert alert(p).get_attribute("role") is None, "announced by the box and by #route-status"
        area(p).fill("Due e tre"); other_session(p, status="FINAL"); alert(p).get_by_role("button").click(); expect(note).to_contain_text("non più modificabile")
        assert readonly(p) and area(p).evaluate("e=>getComputedStyle(e).backgroundColor") != normal, "a read-only text looks editable"
        for leave in ("Indietro", None):                                            # DELTA-UX F2: the page is inert under a dialog, so the notice is said when it closes
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno"); p.evaluate("()=>__hold('getReport')"); save(p).click(); held(p, "getReport"); finalize(p).click()
            other_session(p); p.evaluate("()=>__free('getReport')"); expect(note).to_contain_text("Versione salvata diversa"); quiet(p)
            assert "altra sessione" not in p.locator("#route-status").inner_text(), "announced while the page is inert"
            if leave: p.locator("dialog[open]").get_by_role("button", name=leave).click()
            else: p.keyboard.press("Escape")
            no_dialog_open(p); route_status(p, "altra sessione"); route_status(p, "Il tuo testo resta nell’editor")
        return
    if key == "STICKY_FOCUS":                                                       # 06-F2: the sticky bar never covers the focused control
        for width, height, conflict in ((768, 1024, 0), (1024, 768, 0), (1440, 900, 0), (768, 1024, 1), (1024, 768, 1)):
            p.set_viewport_size({"width": width, "height": height}); mount(p, view, {"report": "DRAFT"})
            if conflict: area(p).fill("Uno"); other_session(p); save(p).click(); expect(alert(p)).to_contain_text("altra sessione")
            for key_name in ("Tab", "Shift+Tab"):
                p.evaluate("k=>{document.activeElement?.blur();scrollTo(0,k==='Tab'?0:document.body.scrollHeight)}", key_name); seen = stuck = 0
                for _ in range(40):
                    p.keyboard.press(key_name)
                    box = p.evaluate("""()=>{const e=document.activeElement,bar=document.querySelector('.doctor-sticky-actions');if(!e||!e.closest('main')||bar.contains(e))return null;
                      const a=e.getBoundingClientRect(),b=bar.getBoundingClientRect();return {what:(e.textContent||e.name||e.type).trim().slice(0,40),hidden:a.top>=b.top-1&&a.top<b.bottom&&a.right>b.left&&a.left<b.right,part:a.height<200&&a.bottom>b.top+1&&a.top<b.bottom&&a.right>b.left&&a.left<b.right,a:[a.top,a.bottom],b:[b.top,b.bottom],stuck:Math.abs(b.bottom-innerHeight)<2&&scrollY+innerHeight<document.documentElement.scrollHeight-2}}""")
                    if box: seen += 1; stuck += box["stuck"]; assert not box["hidden"] and not box["part"], (width, key_name, box)
                assert seen > 2 and stuck, (width, key_name, seen, stuck)
        return
    if key == "ORIGIN_REFUSED":                                                     # 04-F7: a request refused for its origin is not a lost access
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Non perso"); p.evaluate("()=>__failNext('changeReport','403:INVALID_ORIGIN')"); save(p).click()
        expect(alert(p)).to_contain_text("non è più abilitata"); expect(area(p)).to_have_value("Non perso"); expect(area(p)).to_be_editable()
        return
    if key == "SOURCE_INVALIDATED":                                                 # 01-F5: an attachment never discards unsaved text
        def stale_open(text=None):
            mount(p, view, {"report": "DRAFT", "fail": {"downloadDocument": "409:DOCUMENT_SOURCE_INVALIDATED"}})
            p.locator(".doctor-upload-form input[type=file]").set_input_files({"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"})
            expect(p.get_by_role("button", name="Apri", exact=True)).to_be_visible()
            if text: area(p).fill(text)
            p.evaluate("()=>{__state.report={...__state.report,status:'ENTERED_IN_ERROR',version:3}}")
            p.get_by_role("button", name="Apri", exact=True).click()
        stale_open(); expect(area(p)).to_have_count(0); expect(main).to_contain_text("Documento invalidato")   # nothing unsaved: reload
        stale_open("Non salvato")
        expect(alert(p)).to_contain_text("invalidato"); expect(area(p)).to_have_value("Non salvato"); assert readonly(p)
        p.get_by_role("button", name="Apri la versione corrente").click(); expect(area(p)).to_have_count(0)
        # delta N1: the report is closed while a save is in flight or its outcome is unknown
        never, unknown = "non sono state registrate", "Non è possibile stabilire"
        def closed_during_save(outcome, later=False):
            mount(p, view, {"report": "DRAFT", "fail": {"downloadDocument": "409:DOCUMENT_SOURCE_INVALIDATED"}})
            p.locator(".doctor-upload-form input[type=file]").set_input_files({"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"})
            opened = p.get_by_role("button", name="Apri", exact=True); expect(opened).to_be_visible(); area(p).fill("Inviato")
            if outcome == "unknown": p.evaluate("()=>__loseResponse('changeReport')"); save(p).click(); expect(verify).to_be_visible()
            else:
                p.evaluate("k=>{__hold('changeReport');if(k)__failNext('changeReport',k)}", outcome); save(p).click(); held(p, "changeReport")
                if later: area(p).fill("Inviato e poi")
            opened.click(); expect(alert(p)).to_contain_text("invalidato"); expect(alert(p)).to_contain_text(unknown)
            assert never not in alert(p).inner_text() + state_line(p).inner_text(); assert readonly(p)
            if outcome != "unknown": p.evaluate("()=>__free('changeReport')")
            return alert(p)
        for outcome in ("unknown", "500"):
            box = closed_during_save(outcome); quiet(p); expect(box).to_contain_text("invalidato"); expect(box).to_contain_text(unknown)
            expect(verify).to_have_count(0); assert never not in state_line(p).inner_text()
        expect(closed_during_save("409:INVALID_STATE_TRANSITION")).to_contain_text(never)
        box = closed_during_save(None); expect(box).to_contain_text("è stato registrato"); assert never not in box.inner_text(); assert readonly(p)
        box = closed_during_save(None, later=True); expect(box).to_contain_text("è stato registrato"); expect(box).to_contain_text("Le modifiche successive non sono state registrate")
        expect(area(p)).to_have_value("Inviato e poi"); assert len(changes(p)) == 1
        return
    if key == "VERIFY_UNDER_DIALOG":                                                # 07-F13: the answer to a check arrives under the finalize dialog
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','409:INVALID_STATE_TRANSITION')"); confirm_finalize(p)
        check = p.get_by_role("button", name="Verifica lo stato"); expect(check).to_be_visible(); no_dialog_open(p)
        p.evaluate("()=>__hold('getReport')"); check.click(); held(p, "getReport"); other_session(p)
        finalize(p).click(); expect(p.locator("dialog[open]")).to_be_visible(); p.evaluate("()=>__free('getReport')")
        expect(p.locator(".doctor-draft-compare")).to_have_count(1); p.locator("dialog[open]").get_by_role("button", name="Indietro").click(); no_dialog_open(p)
        expect(p.get_by_role("heading", name="Versione salvata sul server")).to_be_focused()
        assert len(changes(p)) == 1 and stored(p)["status"] == "DRAFT"
        # delta D2: the newer version has the same text, so there is nothing to compare: focus and message wait for the dialog too
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','409:INVALID_STATE_TRANSITION')"); confirm_finalize(p); no_dialog_open(p)
        p.evaluate("()=>__hold('getReport')"); check.click(); held(p, "getReport"); other_session(p, body=BASE)
        finalize(p).click(); expect(p.locator("dialog[open]")).to_be_visible(); p.evaluate("()=>__free('getReport')"); expect(alert(p)).to_have_count(0); quiet(p)
        assert "contiene già questo testo" not in p.locator("#route-status").inner_text(), "announced while the page is inert"
        p.locator("dialog[open]").get_by_role("button", name="Indietro").click(); no_dialog_open(p); expect(area(p)).to_be_focused(); route_status(p, "contiene già questo testo")
        return
    if key == "STALE_CONTEXT_CONFLICT":                                             # 07-F14: a conflict does not hide that the safety context is old
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Uno"); p.evaluate("()=>{__hold('getReport');__failNext('getDossier','network')}")
        save(p).click(); held(p, "getReport"); other_session(p); p.evaluate("()=>__free('getReport')")
        expect(alert(p)).to_contain_text("altra sessione"); stale = p.locator(".doctor-draft-refresh"); refresh = stale.get_by_role("button")
        expect(stale).to_contain_text("non si è aggiornato"); expect(refresh).to_be_disabled()
        route_status(p, "altra sessione"); route_status(p, "resto della pagina non si è aggiornato")   # one announcement says both
        p.get_by_role("button", name="Confronta con la versione salvata").click(); p.get_by_role("button", name="Continua con il mio testo").click()
        expect(stale).to_be_visible(); expect(refresh).to_be_enabled(); refresh.click(); expect(stale).to_have_count(0); expect(area(p)).to_have_value("Uno")
        return
    if key == "FINALIZE_OTHER_VERSION":                                             # 07-F8 (05-F11): closed, but not with the version confirmed here
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','500')"); confirm_finalize(p); expect(verify).to_be_visible()
        other_session(p, status="FINAL"); verify.click(); expect(area(p)).to_have_count(0)
        box = main.locator(".alert").first; expect(box).to_contain_text("non è confermato che la tua finalizzazione sia stata eseguita"); expect(box).to_be_visible()   # delta D1: not only announced
        expect(box).to_contain_text("controlla la versione corrente"); expect(box).to_be_focused(); expect(main).to_contain_text("Testo di un’altra sessione")
        route_status(p, "non è confermato che la tua finalizzazione sia stata eseguita"); route_status(p, "controlla la versione corrente")
        assert len(changes(p)) == 1
        mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','500')"); confirm_finalize(p); expect(verify).to_be_visible()
        other_session(p, status="FINAL"); p.evaluate("()=>__hold('getReport')"); verify.click(); held(p, "getReport")   # the page cannot be reloaded
        p.evaluate("()=>{__failNext('getEncounter','network');__free('getReport')}")
        expect(main.locator(".doctor-refresh-failed")).to_contain_text("ricaricala e controlla la versione corrente"); assert "già registrata" not in main.inner_text()
        # delta D3: the Doctor leaves while the page reloads: the warning never appears on the next page, which may be another patient's
        for outcome in ("ok", "network"):
            mount(p, view, {"report": "DRAFT"}); p.evaluate("()=>__failNext('changeReport','500')"); confirm_finalize(p); expect(verify).to_be_visible()
            other_session(p, status="FINAL"); p.evaluate("k=>{__hold('getEncounter');if(k!=='ok')__failNext('getEncounter',k)}", outcome); verify.click(); held(p, "getEncounter")
            p.evaluate("""()=>{const next=document.createElement('main');next.id='main-content';next.tabIndex=-1;
              next.innerHTML='<h1>Referto di un altro paziente</h1>';document.querySelector('#main-content').replaceWith(next);__free('getEncounter')}""")
            quiet(p); expect(main).to_have_text("Referto di un altro paziente")
            assert "finalizzazione" not in p.locator("#route-status").inner_text(), "the warning was announced on another page"
        return
    if key == "LEFT_DURING_RELOAD":                                                 # 07-D3/D4: a confirmed finalize, then the Doctor opens another page
        leave = """()=>{const next=document.createElement('main');next.id='main-content';next.tabIndex=-1;
          next.innerHTML='<h1>Referto di un altro paziente</h1>';document.querySelector('#main-content').replaceWith(next)}"""
        for when in ("network", "ok", "network under a dialog", "ok under a dialog"):
            mount(p, view, {"report": "DRAFT"}); p.evaluate("k=>{__hold('getEncounter');if(k)__failNext('getEncounter','network')}", when.startswith("network"))
            confirm_finalize(p); held(p, "getEncounter"); no_dialog_open(p)
            if when.endswith("dialog"):                                              # the page is reloaded under a dialog that the navigation then closes
                p.evaluate("()=>{const d=document.createElement('dialog');d.id='other';d.textContent='Sessione';document.body.append(d);d.showModal();__free('getEncounter')}")
                expect(area(p)).to_have_count(0); quiet(p); assert (main.get_by_role("button", name="Riprova").count() > 0) == when.startswith("network"), (when, main.inner_text()); p.evaluate(leave); p.evaluate("()=>{const d=document.querySelector('#other');d.close();d.remove()}")
            else: p.evaluate(leave); p.evaluate("()=>__free('getEncounter')")
            quiet(p); assert main.inner_text().strip() == "Referto di un altro paziente", (when, main.inner_text())
            assert "finalizzato" not in p.locator("#route-status").inner_text(), (when, "announced on another page")
            assert p.evaluate("()=>document.activeElement===document.body"), (when, "focus moved on another page")
        return
    raise ValueError(key)


REVIEW = {"TYPE_DURING_FAILURE", "TYPE_DURING_VERIFY", "REFRESH_VS_VERIFY", "STATE_REFUSAL", "FINALIZE_BLANK", "CONFLICT_UNDER_DIALOG", "ACCESS_LOST_OUTCOME",
          "ORIGIN_REFUSED", "SOURCE_INVALIDATED", "ACTION_REASON", "STICKY_FOCUS", "VERIFY_UNDER_DIALOG", "STALE_CONTEXT_CONFLICT", "FINALIZE_OTHER_VERSION", "LEFT_DURING_RELOAD"}


def case(p, key, variant=None):
    view = "report" if variant == "encounter" else "detail"
    if key in REVIEW: return review(p, key, view)
    if key in ("TYPE_DURING_SAVE", "TYPE_DURING_REREAD"): return typing(p, key, view)
    if key.startswith("FINALIZE_"): return finalizing(p, key, view)
    if key.startswith("CONFLICT_"): return conflicts(p, key, view)
    if key.startswith("LOST_") or key == "VERIFY_FAILS": return uncertain(p, key, view)
    if key == "FOCUS_AFTER_SAVE":
        mount(p, view, {"report": "DRAFT"})
        area(p).fill("Testo"); save(p).focus(); p.keyboard.press("Enter")
        route_status(p, "Bozza salvata."); wait_calls(p, "getReport", 2); quiet(p)
        assert save(p).evaluate("e=>document.activeElement===e"), "focus left the button that was used"
        return
    if key == "MULTI_SAVE_STALE_REREAD":
        mount(p, view, {"report": "DRAFT"})
        p.evaluate("()=>__holdResponse('getReport')")
        area(p).fill("Prima"); save(p).click(); held(p, "getReport")
        area(p).fill("Seconda"); save(p).click()
        p.wait_for_function("()=>window.__calls.filter(x=>x[0]==='changeReport').length===2")
        expect(finalize(p)).to_be_enabled()
        p.evaluate("()=>__free('getReport')"); quiet(p)
        expect(area(p)).to_have_value("Seconda"); expect(alert(p)).to_have_count(0)
        confirm_finalize(p); route_status(p, "Referto finalizzato.")
        assert stored(p) == {"status": "FINAL", "version": 5, "body": "Seconda"}
        assert changes(p, "finalize")[0][4] == '"report:r1:4"'
        return
    if key == "REFUSALS":
        for kind in ("400", "422:VALIDATION_ERROR", "429:RATE_LIMITED", "403:INVALID_CSRF"):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Non perso")
            p.evaluate("k=>__failNext('changeReport',k)", kind); save(p).click()
            expect(alert(p)).to_be_visible(); expect(area(p)).to_have_value("Non perso")
            expect(area(p)).to_be_editable(); expect(finalize(p)).to_be_disabled(); quiet(p); assert len(changes(p)) == 1, kind
            save(p).click(); expect(finalize(p)).to_be_enabled(); assert stored(p)["body"] == "Non perso", kind
        for kind in ("500", "502", "network"):
            mount(p, view, {"report": "DRAFT"}); area(p).fill("Non perso")
            p.evaluate("k=>__failNext('changeReport',k)", kind); save(p).click()
            expect(alert(p)).to_contain_text("Esito non confermato"); expect(area(p)).to_have_value("Non perso")
        return
    if key == "ACCESS_LOST":
        for kind in ("404:RESOURCE_NOT_FOUND", "403:FORBIDDEN"):
            for step in ("save", "reread", "finalize"):
                mount(p, view, {"report": "DRAFT"})
                if step != "finalize": area(p).fill("Testo clinico riservato")
                p.evaluate("([n,k])=>__failNext(n,k)", ["getReport" if step == "reread" else "changeReport", kind])
                confirm_finalize(p) if step == "finalize" else save(p).click()
                expect(p.locator("main .alert").first).to_contain_text("non più disponibile"); expect(area(p)).to_have_count(0)
                expect(p.locator("main h1")).to_have_text("Pagina non più accessibile")           # the page that replaces the editor keeps a heading
                expect(p.locator("main .alert").first).to_be_focused()
                text = p.locator("main").inner_text()
                for secret in ("Testo clinico riservato", "Gaia QA", "Penicillina", "farmaco A"): assert secret not in text, (kind, step, secret)
        return
    if key == "ENCOUNTER_INVALIDATED":
        mount(p, view, {"report": "DRAFT"})
        p.evaluate("()=>__hold('getEncounter')"); area(p).fill("Salvato"); save(p).click(); held(p, "getEncounter")
        area(p).fill("Salvato e oltre"); p.evaluate("()=>{__state.encounter={...__state.encounter,status:'ENTERED_IN_ERROR',version:9};__free('getEncounter')}")
        expect(alert(p)).to_contain_text("invalidato")
        expect(area(p)).to_have_value("Salvato e oltre"); assert readonly(p); expect(finalize(p)).to_be_disabled()
        save(p).evaluate("b=>b.click()"); quiet(p); assert len(changes(p)) == 1; return
    if key == "CONTEXT_REFRESH":
        mount(p, view, {"report": "DRAFT", "allergy": False})
        p.evaluate("""()=>{__state.dossier={...__state.dossier,allergies:[{public_id:'a9',display:'Lattice',assertion:'PRESENT',status:'ACTIVE',verification_required:false,source_encounter_invalidated:false,recorded_at:'2026-11-08T10:00:00Z'}]}}""")
        node = area(p).element_handle(); area(p).fill("Uno"); save(p).click(); expect(p.locator("main")).to_contain_text("Lattice")
        assert p.evaluate("e=>e.isConnected", node), "the editor was rebuilt"
        p.evaluate("()=>__failNext('getDossier','network')"); area(p).fill("Due"); save(p).click()
        expect(p.locator(".doctor-report-page")).to_contain_text("non si è aggiornat"); expect(finalize(p)).to_be_enabled()
        route_status(p, "non si è aggiornat")                                        # delta N4: announced, not only shown
        assert stored(p)["body"] == "Due"; expect(p.locator("main")).to_contain_text("Lattice"); return
    if key == "REPORT_CHANGED":
        mount(p, view, {"report": "DRAFT"}); area(p).fill("Del primo referto")
        p.evaluate("()=>__hold('changeReport')"); save(p).click(); held(p, "changeReport")
        p.evaluate("()=>{window.__late=__held.changeReport}"); mount(p, view, {"report": "DRAFT"})
        p.evaluate("()=>{document.querySelector('#route-status').textContent='';__late.forEach(f=>f())}"); quiet(p)
        expect(area(p)).to_have_value(BASE); assert p.locator("#route-status").inner_text() == ""
        expect(alert(p)).to_have_count(0); return
    if key == "NEW_DRAFT_LOCK":
        create = p.get_by_role("button", name="Crea bozza")
        mount(p, "report", {}); area(p).fill("Nuovo"); p.evaluate("()=>__hold('createReport')"); create.click(); held(p, "createReport")
        assert p.evaluate("()=>[...document.querySelectorAll('.doctor-new-report input,.doctor-new-report textarea')].every(e=>e.readOnly)")
        p.evaluate("()=>__free('createReport')"); p.wait_for_function("()=>window.__navigated==='/app/doctor/reports/r2'")
        mount(p, "report", {}); area(p).fill("Nuovo"); p.evaluate("()=>__failNext('createReport','422')"); create.click()
        expect(p.locator(".doctor-new-report > .alert")).to_be_visible(); expect(area(p)).to_be_editable(); expect(area(p)).to_have_value("Nuovo"); return
    if key == "AMEND_LOCK":
        reason = p.locator("select[name=reason_code]")
        mount(p, "amend", {"report": "FINAL"}); area(p).fill("Corretto"); reason.select_option("ADDENDUM")
        p.evaluate("()=>__hold('changeReport')"); p.get_by_role("button", name="Crea correzione").click(); held(p, "changeReport")
        assert readonly(p); expect(reason).to_be_disabled()
        other_session(p, status="AMENDED"); p.evaluate("()=>__free('changeReport')")
        expect(p.locator(".doctor-amend-form > .alert")).to_be_visible(); expect(area(p)).to_be_editable(); expect(area(p)).to_have_value("Corretto")
        expect(reason).to_have_value("ADDENDUM"); assert len(changes(p)) == 1; return
    if key == "NO_PERSISTENCE":
        marker = "TESTO-CLINICO-MARCATORE"; logs = []; p.on("console", lambda m: logs.append(m.text))
        mount(p, view, {"report": "DRAFT"}); area(p).fill(marker); save(p).click(); expect(finalize(p)).to_be_enabled(); area(p).fill(marker + "2")
        p.evaluate("()=>__failNext('changeReport','network')"); save(p).click(); expect(alert(p)).to_be_visible()
        found = p.evaluate("""async()=>({l:JSON.stringify({...localStorage}),s:JSON.stringify({...sessionStorage}),h:JSON.stringify(history.state),u:location.href,
          c:document.cookie,d:(await indexedDB.databases()).length,k:(await caches.keys()).length})""")
        assert found["d"] == found["k"] == 0 and marker not in json.dumps(found) and not any(marker in x for x in logs), found; return
    raise ValueError(key)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); args = parser.parse_args()
    key, _, variant = args.case.partition("@")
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
                case(page, key, variant or None); assert not errors, errors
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
