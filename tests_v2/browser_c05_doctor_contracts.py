"""C05 Doctor behavioral contracts: production ES modules and CSS in a real Chromium, controlled synthetic data,
a recording fake API and no backend (same isolated loopback static server as browser_f44_f45_contracts.py).
This is a component gate, not a live-stack E2E claim."""
from pathlib import Path
import argparse, json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server, contained  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = (ROOT / "tests_v2/doctor_c05_contract_fixture.mjs").read_bytes()


def mount(p, view, options=None):
    p.evaluate("async([v,o])=>{const {mountDoctor}=await import('/__doctor__.mjs');await mountDoctor(v,o)}", [view, options or {}])
    expect(p.locator("main .loading-state")).to_have_count(0)


def calls(p, name=None):
    rows = p.evaluate("()=>JSON.parse(JSON.stringify(window.__calls||[]))")
    return [row for row in rows if name is None or row[0] == name]


def size(p, w, h=900):
    p.set_viewport_size({"width": w, "height": h})


def visible_box(p, selector):
    return p.evaluate("""(s)=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();const st=getComputedStyle(e);
      return {display:st.display,visibility:st.visibility,h:r.height,w:r.width,top:r.top,bottom:r.bottom,vh:innerHeight}}""", selector)


def settled(p, message, target="#main-content h1"):
    """C05 review RV-1: after a confirmed write focus lands on `target` and #route-status announces `message`."""
    p.wait_for_function("([t,m])=>document.activeElement && document.activeElement.matches(t) && document.querySelector('#route-status')?.textContent===m", arg=[target, message], timeout=3000)


WIDTHS = (1920, 1440, 1280, 1024, 768, 430, 390, 320)


def case(p, key):
    if key == "C05.W1024":
        # C031-BL-DOC-W: at 1024 px the worklist table overflowed its card (two-column grid down to 63.99rem).
        rows = p.evaluate("""()=>{const d=new Date();const iso=(h)=>{const x=new Date(d);x.setHours(h,0,0,0);return x.toISOString()};
          return ['08','10','12','16'].map((h,i)=>({public_id:'e'+i,status:i?'PLANNED':'IN_PROGRESS',patient:{public_id:'p'+i,display_name:'Paziente con un nome molto lungo '+i,date_of_birth:'1950-01-0'+(i+1)},appointment:{service_name:'Visita cardiologica di controllo con ecocardiogramma',starts_at:iso(+h)},location:{name:'Poliambulatorio sede centrale'}}))}""")
        mount(p, "today", {"encounters": rows})
        for w in WIDTHS:
            size(p, w)
            m = p.evaluate("""()=>{const wrap=document.querySelector('.doctor-today__worklist .doctor-table-wrap');const card=document.querySelector('.doctor-today__worklist');
              return {wrap:wrap.scrollWidth-wrap.clientWidth, card:card.getBoundingClientRect().right, view:document.documentElement.clientWidth}}""")
            assert m["wrap"] <= 1, (w, "the worklist table overflows its card", m)
            assert m["card"] <= m["view"] + 1, (w, "the worklist card leaves the viewport", m)
            contained(p)
        return {"widths": list(WIDTHS)}
    if key == "C051.UX02":
        # C05.1 C05-UX-02 (+ C051-UX-03 found at 75-90rem): the patient name keeps a readable column in the Accessi table.
        long = {"public_id": "e1", "status": "COMPLETED", "version": 3,
                "patient": {"public_id": "p1", "display_name": "Mariagrazia Bartolomei-Castiglioni", "date_of_birth": "1984-03-12"},
                "appointment": {"service_name": "Visita cardiologica di controllo", "starts_at": "2026-11-08T10:00:00Z"}, "location": {"name": "Sede demo"}}
        measured = {}
        for w in (1000, 1024, 1060, 1120, 1201, 1280, 1366, 1440):
            size(p, w); mount(p, "accesses", {"encounters": [long]})
            m = p.evaluate("""()=>{const c=document.querySelector('.doctor-worklist-table td[data-label="Paziente"]');const wrap=document.querySelector('.doctor-table-wrap');
              return {cell:c.getBoundingClientRect().width, overflow:wrap.scrollWidth-wrap.clientWidth, table:getComputedStyle(document.querySelector('.doctor-worklist-table')).display}}""")
            measured[w] = round(m["cell"])
            assert m["overflow"] <= 1, (w, "the accesses table overflows", m)
            if m["table"] == "table":
                assert m["cell"] >= 176 - 1, (w, "the patient column is narrower than 11rem", m)
            contained(p)
        return {"patient_cell": measured}
    if key == "C051.NEXT_FAIL":
        # C05.1 review PF-03: on Accessi, a failed request for today's accesses is an error in the «Prossimo accesso» card,
        # never the false empty state «Nessun prossimo accesso per oggi».
        size(p, 1440); mount(p, "accesses", {"failAfter": {"listEncounters": [1, "500"]}})
        card = p.locator(".doctor-next")
        expect(card.locator(".alert, [role=alert]").first).to_be_visible()
        assert "Nessun prossimo accesso per oggi" not in card.inner_text(), card.inner_text()
        expect(p.locator(".doctor-today__worklist")).to_contain_text("Gaia QA")  # the main list still renders
        return {}
    if key == "C051.DIALOG_OUTCOME":
        # C05.1 review A11Y-C051-02: in a reason dialog a write that may already be applied (2xx with an unreadable body =
        # confirmed; lost response = uncertain) is not an error: warning tone, and no Confirm button to submit it again.
        # A certain refusal (422) keeps the error tone and the Confirm button.
        size(p, 1440)
        for kind, text, settled_write in (("200", "Operazione sul valore registrata", True), ("network", "Esito non confermato", True),
                                          ("422", "Dati non validi", False)):
            mount(p, "observations", {"fail": {"enterObservationInError": kind}})
            p.get_by_role("button", name="Invalida Pressione sistolica").click()
            dialog = p.locator("dialog[open]")
            dialog.locator("select").select_option("DATA_ENTRY_ERROR")
            dialog.get_by_role("button", name="Invalida valore").click()
            alert = dialog.locator(".alert").first
            expect(alert).to_contain_text(text)
            danger = "alert--danger" in (alert.get_attribute("class") or "")
            confirm = dialog.get_by_role("button", name="Invalida valore")
            if settled_write:
                assert not danger, (kind, alert.get_attribute("class"))
                expect(confirm).to_have_count(0)
                expect(dialog.get_by_role("button", name="Indietro")).to_be_visible()
            else:
                assert danger, (kind, alert.get_attribute("class"))
                expect(confirm).to_be_enabled()
            dialog.get_by_role("button", name="Indietro").click()
        return {}
    if key == "C051.BR02":
        # C05.1 BR-02 option C: Q-F05 notice unchanged + a separate «Ultimo valore valido — Storico» block; the old value is
        # not in «Ultimi parametri».
        size(p, 1440); mount(p, "summary", {"invalidatedObservation": True, "lastValid": True})
        notice = p.locator(".doctor-missing-value").first
        expect(notice).to_contain_text("Nessun valore definitivo corrente per Pressione diastolica")
        block = notice.locator("section.doctor-last-valid")
        expect(block).to_have_attribute("aria-label", "Ultimo valore valido — Storico, Pressione diastolica")
        expect(block).to_contain_text("82 mmHg")
        expect(block).to_contain_text("non è il valore corrente")
        expect(block.locator("time")).to_have_attribute("datetime", "2026-11-01T09:30:00Z")
        assert "82" not in p.locator(".doctor-vital-list").inner_text(), "the historical value is listed as a current parameter"
        mount(p, "summary", {"invalidatedObservation": True})
        expect(p.locator(".doctor-missing-value .doctor-last-valid--none")).to_contain_text("nessun valore valido precedente nei dati disponibili per Pressione diastolica")  # TA-C051-06 (CS-C051-08 wording)
        for w in (320, 390, 768):
            size(p, w); contained(p)
        return {}
    if key == "C05.NEXT":
        # D-04: a checked-in patient whose time has passed is still the next access, flagged as late.
        rows = p.evaluate("""()=>{const d=new Date();const iso=(m)=>new Date(d.getTime()+m*60000).toISOString();
          return [{public_id:'late',status:'PLANNED',patient:{public_id:'p1',display_name:'Ritardo QA',date_of_birth:'1970-01-01'},appointment:{service_name:'Visita',starts_at:iso(-1)},location:{name:'Sede'}}]}""")
        size(p, 1440)
        mount(p, "today", {"encounters": rows})
        nxt = p.locator(".doctor-next")
        expect(nxt).to_contain_text("Ritardo QA")
        expect(nxt).to_contain_text("In ritardo")
        return {}
    if key == "C051.ACC_COMPACT":
        # C05.1 C051-UX-04 (found in real Chrome, 547 CSS px): in the compact card layout the «Data e ora» cell of «Accessi»
        # (date + time, D-03) sat in the 3.1rem time column of «Oggi» and overflowed onto the patient name.
        mount(p, "accesses", {"encounters": [{"public_id": "e1", "status": "COMPLETED", "patient": {"public_id": "p1", "display_name": "Paziente Compatto Lungo", "date_of_birth": "1970-01-01"},
                                              "appointment": {"service_name": "Visita", "starts_at": "2026-12-26T10:15:00Z"}, "location": {"name": "Sede"}}]})
        for w in (320, 390, 430, 547, 768, 1024):
            size(p, w)
            geo = p.evaluate("""() => { const row = document.querySelector('.doctor-worklist-table tbody tr');
                const d = row.querySelector('td[data-label="Data e ora"]'), n = row.querySelector('td[data-label="Paziente"]');
                const a = d.getBoundingClientRect(), b = n.getBoundingClientRect();
                const overlap = a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
                return { overflow: d.scrollWidth - d.clientWidth, overlap, page: document.documentElement.scrollWidth - innerWidth }; }""")
            assert geo["overflow"] <= 1 and not geo["overlap"] and geo["page"] <= 0, (w, geo)
        expect(p.locator('.doctor-worklist-table td[data-label="Data e ora"]')).to_contain_text("26/12/2026")
        return {}
    if key == "C05.ACC":
        # D-03: «Accessi» spans several days, so every row carries its date.
        size(p, 1440)
        mount(p, "accesses", {"encounters": [{"public_id": "e1", "status": "COMPLETED", "patient": {"public_id": "p1", "display_name": "Data QA", "date_of_birth": "1970-01-01"},
                                              "appointment": {"service_name": "Visita", "starts_at": "2026-03-29T08:30:00Z"}, "location": {"name": "Sede"}}]})
        expect(p.locator('.doctor-worklist-table td[data-label="Data e ora"]')).to_contain_text("29/03/2026")
        expect(p.locator('.doctor-worklist-table td[data-label="Data e ora"]')).to_contain_text("10:30")
        return {}
    if key == "C05.H1":
        # D-08: the encounter summary has a page heading (route announcement) and the safety banner says «Data di nascita».
        size(p, 1440)
        mount(p, "summary")
        expect(p.locator("main h1")).to_have_count(1)
        expect(p.locator(".doctor-safety")).to_contain_text("Data di nascita")
        expect(p.locator(".doctor-safety")).not_to_contain_text("Nato il")
        return {}
    if key == "C05.ALLERGY":
        # CS-08: the confirmed allergy banner is visible at every width (tablet included), with text and icon.
        mount(p, "summary")
        for w in WIDTHS:
            size(p, w)
            box = visible_box(p, ".doctor-allergy-alert")
            assert box and box["display"] != "none" and box["h"] > 0, (w, "allergy banner hidden", box)
            expect(p.locator(".doctor-allergy-alert").first).to_contain_text("Penicillina")
        return {}
    if key == "C05.IDENTITY":
        # CS-07 / RV-FE F1-F2: patient identity stays on screen, below the sticky app header, after a real scroll on desktop.
        for w in (1920, 1440, 1024):
            size(p, w, 700)
            mount(p, "report", {"report": None})
            p.evaluate("()=>{document.querySelector('.clinical-patient-context').parentElement.append(Object.assign(document.createElement('div'),{className:'c05-test-spacer'}));document.querySelector('.c05-test-spacer').setAttribute('aria-hidden','true');document.querySelector('.c05-test-spacer').style.height='3000px';window.scrollTo(0,document.documentElement.scrollHeight)}")
            assert p.evaluate("()=>scrollY") > 0, (w, "page did not scroll")
            box = visible_box(p, ".clinical-patient-context")
            header = p.evaluate("()=>document.querySelector('.app-header').getBoundingClientRect().bottom")
            assert box and box["display"] != "none" and box["h"] > 0 and box["top"] >= header - 1 and box["bottom"] <= box["vh"], (w, "identity not visible below the header after scroll", box, header)
            hit = p.evaluate("()=>{const e=document.querySelector('.clinical-patient-context');const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))}")
            assert hit, (w, "identity covered by another layer")
            expect(p.locator(".clinical-patient-context")).to_contain_text("Gaia QA")
        return {}
    if key == "C05.OBS":
        # D-07: an invalidated value is struck through and labelled; correction actions only on current rows of this encounter.
        size(p, 1440)
        mount(p, "observations", {"invalidatedObservation": True})
        row = p.locator("tr", has_text="Pressione diastolica")
        expect(row).to_have_class(__import__("re").compile("doctor-row--invalidated"))
        deco = row.locator("td").nth(2).evaluate("e=>getComputedStyle(e.querySelector('strong')).textDecorationLine")
        assert "line-through" in deco, deco
        expect(row.get_by_role("button")).to_have_count(0)
        expect(p.locator("tr", has_text="Frequenza cardiaca").get_by_role("button")).to_have_count(0)
        current = p.locator("tr", has_text="Pressione sistolica")
        expect(current.get_by_role("button", name="Correggi Pressione sistolica")).to_be_visible()
        expect(current.get_by_role("button", name="Invalida Pressione sistolica")).to_be_visible()
        return {}
    if key == "C05.OBS_ACTIONS_VISIBLE":
        # C05 browser QA CH-F5 (C05-UX-01): next to the form, the history table hid its «Azioni» column behind a horizontal
        # scroll between 1024 and ~1400 px (real Chrome: 1097 px, table 600 px in a 463 px wrapper).
        out = {}
        for w in (1100, 1280, 1440):
            size(p, w)
            mount(p, "observations")
            geo = p.evaluate("()=>{const t=document.querySelector('.doctor-table');return {t:t.scrollWidth,w:t.parentElement.clientWidth}}")
            out[w] = geo
            assert geo["t"] <= geo["w"] + 1, (w, geo)
            expect(p.get_by_role("button", name="Invalida Pressione sistolica")).to_be_in_viewport()
        return out
    if key == "C05.RECORD_FOCUS":
        # C05 browser QA CH-F6: after a recorded value the page is rebuilt; focus returns to the heading (it fell to <body>).
        size(p, 1440)
        mount(p, "observations")
        form = p.locator("#doctor-observation-form")
        form.locator("select[name=clinical_code_public_id]").select_option(index=1)
        form.locator("input[name=value_numeric]").fill("120")
        form.get_by_role("button", name="Registra", exact=True).click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='createObservation')")
        settled(p, "Parametro registrato.")
        return {}
    if key == "C05.OBS_320":
        # C05 browser QA CH-F7: at 320 px the «Da accesso invalidato» badge did not wrap and widened the page (axe lane rc3).
        size(p, 320, 844)
        mount(p, "observations", {"sourceInvalidated": True, "invalidatedObservation": True})
        expect(p.locator("main")).to_contain_text("Da accesso invalidato")
        geo = p.evaluate("()=>({s:document.documentElement.scrollWidth,c:document.documentElement.clientWidth,t:[...document.querySelectorAll('.doctor-table')].map(t=>t.scrollWidth-t.parentElement.clientWidth)})")
        assert geo["s"] <= geo["c"] + 1 and all(x <= 1 for x in geo["t"]), geo
        return geo
    if key == "C05.DRAFT_SAVE_FOCUS":
        # C05 browser QA CH-F6: focus never falls on <body> after «Salva bozza». R01-A (approved contract §6, focus and caret
        # preserved): the editor is no longer rebuilt, so focus stays on the button used instead of moving to the heading.
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT"})
        p.get_by_label("Testo del referto").fill("Testo sintetico salvato")
        p.get_by_role("button", name="Salva bozza").click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='changeReport')")
        settled(p, "Bozza salvata.", ".doctor-sticky-actions button:first-of-type")
        return {}
    if key == "C05.OBS_EIE":
        size(p, 1440)
        mount(p, "observations")
        p.get_by_role("button", name="Invalida Pressione sistolica").click()
        dialog = p.locator("dialog[open]")
        expect(dialog.locator("select option")).to_have_count(5)
        dialog.locator("select").select_option("DATA_ENTRY_ERROR")
        dialog.get_by_role("button", name="Invalida valore").click()
        expect(p.locator("dialog[open]")).to_have_count(0)
        c = calls(p, "enterObservationInError")
        assert c == [["enterObservationInError", "o1", "DATA_ENTRY_ERROR", '"observation:o1:1"']], c
        # C05 browser QA (CH-F1): the write runs while the modal is open; focus must still land on the page heading.
        settled(p, "Valore invalidato.")
        return {}
    if key == "C05.OBS_CORRECT":
        size(p, 1440)
        mount(p, "observations")
        p.get_by_role("button", name="Correggi Pressione sistolica").click()
        dialog = p.locator("dialog[open]")
        dialog.get_by_label("Valore corretto").fill("125")
        dialog.get_by_label("Motivo").select_option("TRANSCRIPTION_ERROR")
        dialog.get_by_role("button", name="Registra correzione").click()
        expect(p.locator("dialog[open]")).to_have_count(0)
        c = calls(p, "correctObservation")
        assert c and c[0][1] == "o1" and c[0][2]["reason_code"] == "TRANSCRIPTION_ERROR" and c[0][2]["value_numeric"] == 125 and c[0][3] == '"observation:o1:1"', c
        # RV-FE F7: after the page is rebuilt, focus returns to the page heading instead of falling to <body>.
        settled(p, "Correzione registrata.")
        return {}
    if key == "C05.OBS_TEXT":
        # RV-FE F6: a free-text note can be invalidated but never "corrected" through the numeric dialog.
        size(p, 1440)
        mount(p, "observations", {"textObservation": True})
        expect(p.get_by_role("button", name="Invalida Note infermieristiche")).to_have_count(1)
        expect(p.get_by_role("button", name="Correggi Note infermieristiche")).to_have_count(0)
        expect(p.get_by_role("button", name="Correggi Pressione sistolica")).to_have_count(1)
        return {}
    if key == "C05.OBS_STALE":
        # RV-FE F4: an observation failure is described as an observation failure, never as a report one.
        size(p, 1440)
        mount(p, "observations", {"fail": {"correctObservation": "412"}})
        p.get_by_role("button", name="Correggi Pressione sistolica").click()
        dialog = p.locator("dialog[open]")
        dialog.get_by_label("Valore corretto").fill("125")
        dialog.get_by_label("Motivo").select_option("TRANSCRIPTION_ERROR")
        dialog.get_by_role("button", name="Registra correzione").click()
        alert = dialog.locator(".alert")
        expect(alert).to_contain_text("valore")
        expect(alert).not_to_contain_text("referto")
        expect(p.locator("dialog[open]")).to_have_count(1)
        return {}
    if key == "C05.ALLERGYFORM":
        # D-01 / FE-45: a known absence is recorded without choosing an allergen.
        size(p, 1440)
        mount(p, "conditions", {"allergy": False})
        p.get_by_role("button", name="Aggiungi allergia").click()
        form = p.locator(".doctor-inline-form").first
        # C05 browser QA CH-F2: the «Dichiarazione» select keeps its natural height next to the «Nota» textarea.
        height = form.get_by_label("Dichiarazione").evaluate("e=>e.getBoundingClientRect().height")
        assert height < 64, height
        form.get_by_label("Dichiarazione").select_option("KNOWN_ABSENT")
        form.get_by_role("button", name="Registra").click()
        expect(p.locator(".error-summary")).to_have_count(0)
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='createClinicalAssertion')")
        c = calls(p, "createClinicalAssertion")
        assert c[0][2] == "allergies" and c[0][3]["clinical_code_public_id"] is None and c[0][3]["assertion"] == "KNOWN_ABSENT", c
        # C05 browser QA CH-F6: after the creation the page is rebuilt; focus returns to the heading.
        settled(p, "Voce registrata.")
        return {}
    if key == "C05.MB02":
        # MB-02: a duplicate active allergen (409) is explained, not reported as a generic failure.
        size(p, 1440)
        # TA-03: the duplicate is simulated as the server sends it (409 RESOURCE_CONFLICT).
        mount(p, "conditions", {"fail": {"createClinicalAssertion": "409:RESOURCE_CONFLICT"}})
        p.get_by_role("button", name="Aggiungi allergia").click()
        form = p.locator(".doctor-inline-form").first
        form.locator("select[name=clinical_code_public_id]").select_option("c-allergy")
        form.get_by_role("button", name="Registra").click()
        expect(form.locator(".alert")).to_contain_text("già registrata come attiva")
        # C05 browser QA CH-F3: the alert spans the whole two-column form instead of taking the first field's cell.
        geo = form.evaluate("f=>{const a=f.querySelector(':scope > .alert');return {a:a.getBoundingClientRect().width,f:f.clientWidth}}")
        assert geo["a"] >= geo["f"] * 0.9, geo
        return {}
    if key == "C05.REPORT_FAILURES":
        # CS-04 / FE-49: a stale save says so and keeps the text; CS-03: a lost response is an uncertain outcome.
        size(p, 1440)
        for kind, text in (("412", "modificato in un’altra sessione"), ("network", "Esito non confermato")):
            mount(p, "detail", {"report": "DRAFT", "fail": {"changeReport": kind}})
            area = p.locator("textarea[name=body]")
            area.fill("Testo da non perdere")
            p.get_by_role("button", name="Salva bozza").click()
            expect(p.locator(".doctor-report-page .alert").first).to_contain_text(text)
            expect(area).to_have_value("Testo da non perdere")
        return {}
    if key == "C05.DRAFT_UPLOAD":
        # CS-06: an upload on a draft keeps the typed text and does not reload the page.
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT"})
        before = len(calls(p, "getEncounter"))
        area = p.locator("textarea[name=body]")
        area.fill("Testo non ancora salvato")
        p.set_input_files("input[type=file]", files=[{"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 synthetic"}])
        # C11 D-FIG-54: the server stores every file as document.<ext>; the row shows type, size and upload time
        expect(p.locator(".doctor-document-list")).to_contain_text("Documento PDF")
        expect(p.locator(".doctor-document-list")).to_contain_text("2 KB · Caricato il 08/11/2026 alle 12:30")
        expect(area).to_have_value("Testo non ancora salvato")
        assert len(calls(p, "getEncounter")) == before, "the whole page was reloaded"
        return {}
    if key == "C05.UPLOAD_REFRESH":
        # RV-CS CS-C05-03: a stored file whose list could not be refreshed is never reported as a failed upload.
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT", "failAfter": {"getReport": [1, "network"]}})
        p.set_input_files("input[type=file]", files=[{"name": "esame.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 synthetic"}])
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='getReport').length>=2")
        alert = p.locator(".doctor-upload-form .alert, form .alert").first
        expect(alert).to_contain_text("caricato")
        expect(alert).not_to_contain_text("non completato")
        assert len(calls(p, "uploadDocument")) == 1
        return {}
    if key == "C05.FINALIZE_CONFIRM":
        # D-C05-04: finalization asks for an explicit confirmation.
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT"})
        p.get_by_role("button", name="Finalizza referto").click()
        dialog = p.locator("dialog[open]")
        expect(dialog).to_contain_text("Finalizza")
        assert not calls(p, "changeReport"), "finalized without confirmation"
        dialog.get_by_role("button", name="Finalizza", exact=True).click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='changeReport')")
        c = calls(p, "changeReport")
        assert c[0][1:3] == ["r1", "finalize"], c
        # C05 browser QA CH-F4 + review RV-1: focus on the rebuilt page heading and the outcome announced in #route-status.
        settled(p, "Referto finalizzato.")
        return {}
    if key == "C05.FINALIZE_FAIL":
        # C05 review RV-2: a refused finalization announces nothing and moves focus to the error alert once the dialog has closed.
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT", "fail": {"changeReport": "412"}})
        p.get_by_role("button", name="Finalizza referto").click()
        p.locator("dialog[open]").get_by_role("button", name="Finalizza", exact=True).click()
        expect(p.locator("dialog[open]")).to_have_count(0)
        p.wait_for_function("()=>document.activeElement && document.activeElement.matches('.doctor-report-page .alert')", timeout=3000)
        assert p.evaluate("()=>document.querySelector('#route-status').textContent") == "", "a failed write was announced"
        expect(p.locator(".doctor-report-page .alert").first).to_contain_text("modificato in un’altra sessione")
        return {}
    if key == "C05.COMPLETE_CONFIRM":
        # D-C05-04: completion asks for confirmation and reports open drafts without blocking.
        size(p, 1440)
        mount(p, "summary", {"report": "DRAFT"})
        p.get_by_role("button", name="Completa accesso").click()
        dialog = p.locator("dialog[open]")
        expect(dialog).to_contain_text("bozza")
        assert not calls(p, "completeEncounter")
        dialog.get_by_role("button", name="Completa accesso", exact=True).click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='completeEncounter')")
        # C05 browser QA CH-F4: after the confirmed completion, focus lands on the encounter state banner, not on <body>.
        settled(p, "Accesso completato.", ".doctor-safety")
        return {}
    if key == "C05.EIE_ENCOUNTER":
        size(p, 1440)
        mount(p, "summary")
        p.get_by_role("button", name="Invalida accesso").click()
        dialog = p.locator("dialog[open]")
        expect(dialog.locator("select option")).to_have_count(5)
        dialog.locator("select").select_option("WRONG_PATIENT")
        dialog.get_by_role("button", name="Invalida accesso", exact=True).click()
        expect(p.locator("dialog[open]")).to_have_count(0)
        c = calls(p, "enterEncounterInError")
        assert c == [["enterEncounterInError", "e1", "WRONG_PATIENT", '"encounter:e1:3"']], c
        # RV-CS CS-C05-06: the invalidation is confirmed on screen (the encounter is no longer readable afterwards).
        expect(p.locator("main")).to_contain_text("Accesso invalidato")
        expect(p.locator("main a[href='/app/doctor/today']")).to_have_count(1)
        # C05 browser QA (CH-F1): the write runs while the modal is open; focus must still land on the page heading.
        settled(p, "Accesso invalidato.")
        return {}
    if key == "C05.EIE_REPORT":
        size(p, 1440)
        mount(p, "detail", {"report": "FINAL"})
        p.get_by_role("button", name="Invalida referto").click()
        dialog = p.locator("dialog[open]")
        dialog.locator("select").select_option("WRONG_ENCOUNTER")
        dialog.get_by_role("button", name="Invalida referto", exact=True).click()
        expect(p.locator("dialog[open]")).to_have_count(0)
        c = calls(p, "changeReport")
        assert c == [["changeReport", "r1", "entered-in-error", {"reason_code": "WRONG_ENCOUNTER"}, '"report:r1:2"']], c
        # C05 browser QA (CH-F1): the write runs while the modal is open; focus must still land on the page heading.
        settled(p, "Referto invalidato.")
        return {}
    if key == "C05.LINES":
        # D-05 / FE-44: one paragraph per typed line; D-17: an amended report says «Corretto».
        size(p, 1440)
        mount(p, "detail", {"report": "AMENDED"})
        paper = p.locator(".doctor-report-paper")
        expect(paper.locator("p", has_text="- farmaco A")).to_have_count(1)
        expect(paper.locator("p", has_text="Riga uno")).to_have_count(1)
        expect(paper.locator("p", has_text="Riga due")).to_have_count(1)
        expect(p.locator(".doctor-report-title--final")).to_contain_text("Corretto")
        expect(p.locator(".doctor-report-title--final")).not_to_contain_text("Finalizzato")
        return {}
    if key == "C05.INVALID_DRAFT":
        # CS-11: a draft of an invalidated encounter is kept but not editable (state-machines.md:96).
        size(p, 1440)
        mount(p, "detail", {"report": "DRAFT", "status": "ENTERED_IN_ERROR"})
        expect(p.locator("textarea[name=body]")).to_have_count(0)
        expect(p.get_by_role("button", name="Finalizza referto")).to_have_count(0)
        expect(p.locator("main")).to_contain_text("non modificabile")
        expect(p.locator("main")).to_contain_text("Riga uno")
        return {}
    if key == "C05.AMEND_GUARD":
        # FE-48: the amendment route of a report that is not released shows no amendment form.
        size(p, 1440)
        mount(p, "amend", {"report": "DRAFT"})
        expect(p.locator(".doctor-amend-form")).to_have_count(0)
        expect(p.locator("main")).to_contain_text("Solo un referto finalizzato")
        return {}
    if key == "C05.AMEND_REASONS":
        size(p, 1440)
        mount(p, "amend", {"report": "FINAL"})
        select = p.locator(".doctor-amend-form select[name=reason_code]")
        expect(select.locator("option")).to_have_count(4)
        select.select_option("ADDENDUM")
        p.locator(".doctor-amend-form textarea").fill("Nuovo testo")
        p.get_by_role("button", name="Crea correzione").click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='changeReport')")
        c = calls(p, "changeReport")
        assert c[0][2] == "amendments" and c[0][3]["reason_code"] == "ADDENDUM", c
        return {}
    if key in ("C052.OBS_REFRESH_FAIL", "C052.ASSERT_REFRESH_FAIL"):
        # C05.2 EXT-C051-02: the write is confirmed but the page refresh (GET) fails: the outcome says «registrato, non
        # ripetere», never a write failure, and it is focused and announced. One write only.
        size(p, 1440)
        obs = key == "C052.OBS_REFRESH_FAIL"
        mount(p, "observations" if obs else "conditions", {"failAfter": {"getEncounter": [1, "500"]}, **({} if obs else {"allergy": False})})
        if obs:
            form = p.locator("#doctor-observation-form")
            form.locator("select[name=clinical_code_public_id]").select_option(index=1)
            form.locator("input[name=value_numeric]").fill("120")
            form.get_by_role("button", name="Registra", exact=True).click()
        else:
            p.get_by_role("button", name="Aggiungi allergia").click()
            form = p.locator(".doctor-inline-form").first
            form.get_by_label("Dichiarazione").select_option("KNOWN_ABSENT")
            form.get_by_role("button", name="Registra").click()
        write = "createObservation" if obs else "createClinicalAssertion"
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='getEncounter').length>=2")
        alert = p.locator(".doctor-refresh-failed")
        expect(alert).to_have_count(1)
        expect(alert).to_contain_text("registrat")
        expect(alert).to_contain_text("Non ripetere")
        p.wait_for_function("()=>document.activeElement?.closest('.doctor-refresh-failed')")
        p.wait_for_function("()=>(document.querySelector('#route-status')?.textContent||'').includes('Non ripetere')")
        assert len(calls(p, write)) == 1
        return {}
    if key == "C052.COMPLETE_REFRESH_FAIL":
        # C05.2 EXT-C051-02: a confirmed completion whose refresh failed is not announced as «Accesso completato» over an error page.
        size(p, 1440)
        mount(p, "summary", {"failAfter": {"getEncounter": [1, "500"]}})
        p.get_by_role("button", name="Completa accesso").click()
        p.locator("dialog[open]").get_by_role("button", name="Completa accesso", exact=True).click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='getEncounter').length>=2")
        expect(p.locator(".doctor-refresh-failed")).to_have_count(1)
        p.wait_for_function("()=>(document.querySelector('#route-status')?.textContent||'').includes('Non ripetere')")
        assert len(calls(p, "completeEncounter")) == 1
        return {}
    if key == "C052.REPLAY":
        # C05.2 §9: a replayed create says that nothing new was created and, when the record is now invalidated, says so.
        size(p, 1440)
        mount(p, "observations", {"replayed": "ENTERED_IN_ERROR"})
        form = p.locator("#doctor-observation-form")
        form.locator("select[name=clinical_code_public_id]").select_option(index=1)
        form.locator("input[name=value_numeric]").fill("120")
        form.get_by_role("button", name="Registra", exact=True).click()
        p.wait_for_function("()=>(document.querySelector('#route-status')?.textContent||'').includes('già stata registrata')")
        assert "invalidata" in p.evaluate("()=>document.querySelector('#route-status').textContent")
        return {}
    if key in ("C052F.OPS_COMPLETED", "C052F.OPS_IN_PROGRESS"):
        # C05.2-final EXT-C051-01 / EXT-C052-02 (ADR-049): before a create the page asks the server for this account's
        # unsettled operations of the same type on the same encounter. COMPLETED: nothing is sent, the notice gives the
        # time of the earlier submission and a new value needs the explicit «Registra come nuovo valore». IN_PROGRESS:
        # nothing is sent. Never associated by payload equality.
        size(p, 1440)
        done = key == "C052F.OPS_COMPLETED"
        prev = {"operation_id": "op-prev", "operation": "clinical.observation.create", "target_type": "Encounter",
                "target_public_id": "e1", "status": "COMPLETED" if done else "IN_PROGRESS", "created_at": "2026-11-08T09:15:00Z"}
        mount(p, "observations", {"pendingOps": [prev]})
        form = p.locator("#doctor-observation-form")
        form.locator("select[name=clinical_code_public_id]").select_option(index=1)
        form.locator("input[name=value_numeric]").fill("120")
        form.get_by_role("button", name="Registra", exact=True).click()
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='pendingOperations')")
        notice = p.get_by_text("già registrato" if done else "ancora in elaborazione")
        expect(notice).to_be_visible()
        assert calls(p, "createObservation") == [] and calls(p, "issueOperation") == []
        if not done:
            expect(p.get_by_role("button", name="Registra come nuovo valore")).to_have_count(0)
            return {}
        expect(p.get_by_text("ore 10:15")).to_be_visible()
        p.get_by_role("button", name="Registra come nuovo valore").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='createObservation').length===1")
        assert [x[1] for x in calls(p, "acknowledgeOperation")][:1] == ["op-prev"], calls(p, "acknowledgeOperation")
        assert len(calls(p, "issueOperation")) == 1
        return {}
    if key == "C052F.OPS_DOUBLE":
        # RV21 A1: a double click on «Registra come nuovo valore» never issues two tokens nor sends two writes.
        size(p, 1440)
        prev = {"operation_id": "op-prev", "operation": "clinical.observation.create", "target_type": "Encounter",
                "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:15:00Z"}
        mount(p, "observations", {"pendingOps": [prev]})
        form = p.locator("#doctor-observation-form")
        form.locator("select[name=clinical_code_public_id]").select_option(index=1)
        form.locator("input[name=value_numeric]").fill("120")
        form.get_by_role("button", name="Registra", exact=True).click()
        action = p.get_by_role("button", name="Registra come nuovo valore")
        expect(action).to_be_visible()
        action.dblclick()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='createObservation').length>=1")
        p.wait_for_timeout(300)
        assert len(calls(p, "createObservation")) == 1, calls(p, "createObservation")
        assert len(calls(p, "issueOperation")) == 1, calls(p, "issueOperation")
        return {}
    if key == "C052F.NURSE_FOCUS":
        # RV21 A2 (WCAG 2.4.3): in the nurse panel the blocked-submit notice and the error after a failed assignment take
        # focus (the activating control may have been removed by the replaced feedback), never left on <body>.
        size(p, 1440)
        prev = {"operation_id": "op-prev", "operation": "clinical.participant.assign", "target_type": "Encounter",
                "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:15:00Z"}
        mount(p, "summary", {"nurseOptions": [{"staff_public_id": "n1", "display_name": "Infermiere QA"}],
                             "pendingOps": [prev], "failOnce": {"assignNurse": "500"}})
        panel = p.locator("section[aria-labelledby=nurse-assignments-title]")
        panel.get_by_label("Infermiere").select_option("n1")
        panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
        panel.get_by_role("button", name="Assegna attività").click()
        expect(panel.get_by_text("già registrato")).to_be_visible()
        p.wait_for_function("()=>document.activeElement?.closest('section[aria-labelledby=nurse-assignments-title] .alert')", timeout=3000)
        panel.get_by_role("button", name="Registra come nuovo valore").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='assignNurse').length===1")
        p.wait_for_function("()=>document.activeElement?.closest('section[aria-labelledby=nurse-assignments-title] .alert, section[aria-labelledby=nurse-assignments-title] [role=alert]')", timeout=3000)
        return {}
    if key == "C052F.NURSE_PENDING":
        # Independent review N3 (characterization, NOT REPRODUCED): the review feared that the notice action «Registra come
        # nuovo valore» could run while an «end assignment» write is in flight. It cannot: the confirmation dialog stays open
        # and modal (the page is inert) until that write settles. This pins that guarantee and that no token call happens.
        size(p, 1440)
        prev = {"operation_id": "op-prev", "operation": "clinical.participant.assign", "target_type": "Encounter",
                "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:15:00Z"}
        mount(p, "summary", {"nurseOptions": [{"staff_public_id": "n1", "display_name": "Infermiere QA"}],
                             "nurseAssignments": [{"public_id": "pa1", "display_name": "Infermiere Due", "task_scope": "VITAL_SIGNS", "version": 1}],
                             "pendingOps": [prev], "hold": ["endNurseAssignment"]})
        panel = p.locator("section[aria-labelledby=nurse-assignments-title]")
        panel.get_by_label("Infermiere").select_option("n1")
        panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
        panel.get_by_role("button", name="Assegna attività").click()
        action = panel.get_by_role("button", name="Registra come nuovo valore")
        expect(action).to_be_visible()
        panel.get_by_role("button", name="Termina attività").click()
        p.locator("dialog[open]").get_by_role("button", name="Termina attività").click()
        p.wait_for_timeout(300)
        assert p.evaluate("()=>document.querySelector('dialog[open]')?.matches(':modal') === true"), "the dialog must stay modal while the end write is in flight"
        assert calls(p, "issueOperation") == [] and calls(p, "acknowledgeOperation") == [], (calls(p, "issueOperation"), calls(p, "acknowledgeOperation"))
        assert calls(p, "assignNurse") == []
        p.evaluate("()=>window.__release('endNurseAssignment')")
        p.wait_for_function("()=>window.__calls.some(c=>c[0]==='endNurseAssignment')")
        expect(p.locator("dialog[open]")).to_have_count(0)
        assert calls(p, "issueOperation") == [] and calls(p, "assignNurse") == []
        return {}
    if key == "C052.NURSE_IDEM":
        # C05.2 EXT-C051-02 (nurse panel): 409 IDEMPOTENCY_REQUEST_IN_PROGRESS is an uncertain outcome; the retry reuses the key.
        size(p, 1440)
        mount(p, "summary", {"nurseOptions": [{"staff_public_id": "n1", "display_name": "Infermiere QA"}],
                             "failOnce": {"assignNurse": "409:IDEMPOTENCY_REQUEST_IN_PROGRESS"}})
        panel = p.locator("section[aria-labelledby=nurse-assignments-title]")
        panel.get_by_label("Infermiere").select_option("n1")
        panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
        panel.get_by_role("button", name="Assegna attività").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='assignNurse').length===1")
        expect(panel.locator(".alert")).not_to_contain_text("Le attività sono cambiate")
        expect(panel.locator(".alert").first).to_be_visible()
        panel.get_by_label("Infermiere").select_option("n1")
        panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
        panel.get_by_role("button", name="Assegna attività").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='assignNurse').length===2")
        c = calls(p, "assignNurse")
        # C05.2-final ADR-049 (documented adaptation): the original assertion pinned the client-side key reuse
        # (c[0][3] == c[1][3]). Server tokens replace it with a stronger guarantee for the same intent (the retry can
        # never create a second assignment): before the retry the page asks the server, the first token (still
        # NOT_EXECUTED) is cancelled so a late copy can no longer write, and only then a new token is issued.
        ops = calls(p, "issueOperation"); cancelled = [x[1] for x in calls(p, "cancelOperation")]
        assert len(ops) == 2 and c[0][3] != c[1][3], ("one token per attempt", c, ops)
        assert cancelled == ["op-1"], ("the uncertain first token is cancelled before the retry", cancelled)
        order = [x[0] for x in p.evaluate("()=>window.__calls")]
        assert order.index("cancelOperation") < len(order) - 1 - order[::-1].index("issueOperation"), order
        return {}
    if key == "R01.NURSE_LOCK_TIMEOUT":
        # R01 closure Q05: the server gave up waiting for a lock: nothing was registered. Not «Le attività sono cambiate» (the
        # list is not read again), the choices stay, nothing is sent again by itself; a new click is a new operation.
        size(p, 1440)
        mount(p, "summary", {"nurseOptions": [{"staff_public_id": "n1", "display_name": "Infermiere QA"}],
                             "failOnce": {"assignNurse": "409:LOCK_WAIT_TIMEOUT"}})
        panel = p.locator("section[aria-labelledby=nurse-assignments-title]")
        panel.get_by_label("Infermiere").select_option("n1")
        panel.get_by_label("Tipo di attività").select_option("VITAL_SIGNS")
        reads = len(calls(p, "listNurseAssignments"))
        panel.get_by_role("button", name="Assegna attività").click()
        alert = panel.locator(".alert")
        expect(alert).to_contain_text("Un’altra operazione stava usando gli stessi dati")
        expect(alert).to_contain_text("questa richiesta non ha assegnato l’attività")
        expect(alert).not_to_contain_text("voce")
        expect(alert).to_be_focused()
        p.wait_for_timeout(1500)
        assert len(calls(p, "assignNurse")) == 1, "no automatic retry"
        assert len(calls(p, "listNurseAssignments")) == reads
        expect(panel.get_by_label("Infermiere")).to_have_value("n1")
        expect(panel.get_by_label("Tipo di attività")).to_have_value("VITAL_SIGNS")
        panel.get_by_role("button", name="Assegna attività").click()
        expect(panel.get_by_text("Attività assegnata.")).to_be_visible()
        sent = calls(p, "assignNurse")
        assert len(sent) == 2 and sent[0][2] == sent[1][2] and sent[0][3] != sent[1][3], sent
        assert [c[1] for c in calls(p, "cancelOperation")] == ["op-1"], "the unused token is cancelled before the new one"
        return {}
    if key == "C052.EIE_NOTICE":
        # C05.2 CS-C051-11: a whole invalidated encounter is announced by an explicit notice (text + heading, not colour
        # only), right after the page heading, at every width, reachable by keyboard/AT reading order; no role=alert.
        out = {}
        for w in (1440, 1024, 390, 320):
            size(p, w, 844); mount(p, "summary", {"status": "ENTERED_IN_ERROR"})
            notice = p.locator(".doctor-encounter-invalidated")
            expect(notice).to_have_count(1)
            expect(notice).to_be_visible()
            expect(notice.get_by_role("heading", name="Accesso invalidato")).to_have_count(1)
            expect(notice).to_contain_text("non sono validi")
            assert notice.get_attribute("role") != "alert"
            order = p.evaluate("()=>{const h=document.querySelector('#main-content h1');const n=document.querySelector('.doctor-encounter-invalidated');return !!(h.compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING)}")
            assert order, (w, "the notice must follow the page heading")
            box = visible_box(p, ".doctor-encounter-invalidated"); assert box["w"] > 0 and box["h"] > 0, (w, box)
            contained(p); out[w] = round(box["h"])
        size(p, 1440); mount(p, "summary")
        expect(p.locator(".doctor-encounter-invalidated")).to_have_count(0)
        return out
    if key == "C052.ALLERGY_TIERS":
        # C05.2 ADR-048 §4 / RV02 F1: each documented allergen says whether it was verified; a to-verify statement never
        # produces «Allergia documentata» (banner or header chip); a refuted one is not an alert.
        size(p, 1440)
        base = {"assertion": "PRESENT", "status": "ACTIVE", "verification_required": False, "source_encounter_invalidated": False, "recorded_at": "2026-11-08T10:00:00Z"}
        mount(p, "summary", {"allergies": [
            {**base, "public_id": "a1", "display": "Penicillina", "verification_status": "CONFIRMED"},
            {**base, "public_id": "a2", "display": "Lattice", "verification_status": "UNCONFIRMED"},
            {**base, "public_id": "a3", "display": "Aspirina", "verification_status": "REFUTED"}]})
        banner = p.locator(".doctor-allergy-alert")
        expect(banner).to_contain_text("Allergia documentata")
        expect(banner).to_contain_text("Penicillina (verificata)")
        expect(banner).to_contain_text("Lattice (non verificata)")
        expect(banner).not_to_contain_text("Aspirina")
        mount(p, "summary", {"allergies": [{**base, "public_id": "a4", "display": "Penicillina", "verification_required": True, "source_encounter_invalidated": True}]})
        expect(p.locator("main")).not_to_contain_text("Allergia documentata")
        expect(p.locator("main")).to_contain_text("da verificare")
        return {}
    if key in ("C052.ASSESS_VERIFY", "C052.ASSESS_412_ALREADY"):
        # C05.2 ADR-048 A: verification from the conditions page; the dialog repeats the patient identity (RV04 CS-A11),
        # sends the version read in If-Match; a lost response (412 after commit) is reconciled by re-reading, never resent.
        size(p, 1440)
        row = {"public_id": "a1", "display": "Penicillina", "assertion": "PRESENT", "status": "ACTIVE", "verification_status": "UNCONFIRMED",
               "version": 1, "verification_required": False, "source_encounter_invalidated": False, "assessment_encounter_invalidated": False,
               "recorded_at": "2026-11-08T10:00:00Z", "history": [], "recorder": {"display_name": "Dottoressa QA"}}
        mount(p, "conditions", {"allergies": [row], "assessLost": key == "C052.ASSESS_412_ALREADY"})
        p.get_by_role("button", name="Verifica: Penicillina").click()
        dialog = p.locator("dialog[open]")
        expect(dialog).to_contain_text("Paziente: Gaia QA")
        dialog.get_by_label("Metodo di verifica").select_option("DOCUMENT_REVIEW")
        dialog.get_by_label("Esito").select_option("CONFIRMED")
        dialog.get_by_role("button", name="Verifica", exact=True).click()
        sent = calls(p, "assessAssertion")
        assert len(sent) == 1, sent
        assert sent[0][1:] == ["e1", "allergies", "a1", "verification", {"method_code": "DOCUMENT_REVIEW", "outcome": "CONFIRMED"}, '"allergy:a1:1"'], sent
        if key == "C052.ASSESS_VERIFY":
            settled(p, "Verifica: operazione registrata.")
        else:
            # C05.2-final EXT-C052-01: exact reconcile wording (this request, same data); behaviour unchanged (never resent, closes).
            settled(p, "La tua richiesta risulta già registrata. Lo storico della voce riporta la tua operazione con gli stessi dati.")
            assert len(calls(p, "assessAssertion")) == 1  # never resent
            expect(p.locator("dialog[open]")).to_have_count(0)
            expect(p.locator("main")).not_to_contain_text("altra sessione")
        return {}
    if key == "C052.ASSESS_412_STALE_RELOAD":
        # C05.2 §12 (real-Chrome finding BQ-F1): after a 412 for a DIFFERENT concurrent change the dialog keeps the values
        # with a visible warning focused; «Ricarica la versione corrente» closes it, re-reads, and focus lands on the page
        # heading with an announcement (never on <body>).
        size(p, 1440)
        row = {"public_id": "a1", "display": "Penicillina", "assertion": "PRESENT", "status": "ACTIVE", "verification_status": "UNCONFIRMED",
               "version": 1, "verification_required": False, "source_encounter_invalidated": False, "assessment_encounter_invalidated": False,
               "recorded_at": "2026-11-08T10:00:00Z", "history": [], "recorder": {"display_name": "Dottoressa QA"}}
        mount(p, "conditions", {"allergies": [row], "assessStale": True})
        p.get_by_role("button", name="Verifica: Penicillina").click()
        dialog = p.locator("dialog[open]")
        dialog.get_by_label("Metodo di verifica").select_option("DOCUMENT_REVIEW")
        dialog.get_by_label("Esito").select_option("CONFIRMED")
        dialog.get_by_role("button", name="Verifica", exact=True).click()
        warning = dialog.locator(".alert--warning")
        expect(warning).to_contain_text("La voce è stata modificata da un’altra operazione prima della tua")  # C05.2-final EXT-C052-01 wording
        expect(warning).to_be_focused()
        expect(dialog.get_by_label("Esito")).to_have_value("CONFIRMED")
        # §16 a11y review A3: the stale attempt cannot be confirmed again with the old version (only reload or back)
        expect(dialog.get_by_role("button", name="Verifica", exact=True)).to_have_count(0)
        dialog.get_by_role("button", name="Ricarica la versione corrente").click()
        settled(p, "Versione corrente ricaricata.")
        expect(p.locator("dialog[open]")).to_have_count(0)
        assert len(calls(p, "assessAssertion")) == 1  # never resent
        return {}
    if key == "C052.ASSESS_412_STALE_ENTER":
        # C05.2 final a11y review F1: after a stale 412 the Confirm button is gone, but a form with one date field and no
        # submit button is still submitted implicitly by Enter; the stale attempt must not be resent with the old version.
        size(p, 1440)
        row = {"public_id": "a1", "display": "Penicillina", "assertion": "PRESENT", "status": "ACTIVE", "verification_status": "CONFIRMED",
               "version": 2, "verification_required": False, "source_encounter_invalidated": False, "assessment_encounter_invalidated": False,
               "recorded_at": "2026-11-08T10:00:00Z", "history": [], "recorder": {"display_name": "Dottoressa QA"}}
        mount(p, "conditions", {"allergies": [row], "assessStale": True})
        p.get_by_role("button", name="Risolvi: Penicillina").click()
        dialog = p.locator("dialog[open]")
        when = dialog.get_by_label("Data di risoluzione")
        when.fill("2026-11-08T09:00")
        dialog.get_by_role("button", name="Risolvi", exact=True).click()
        expect(dialog.locator(".alert--warning")).to_contain_text("La voce è stata modificata da un’altra operazione prima della tua")  # C05.2-final EXT-C052-01 wording
        expect(dialog.get_by_role("button", name="Risolvi", exact=True)).to_have_count(0)
        when.focus(); p.keyboard.press("Enter")
        p.wait_for_timeout(300)
        assert len(calls(p, "assessAssertion")) == 1  # never resent with the stale version
        expect(p.locator("dialog[open]")).to_have_count(1)
        return {}
    if key == "C052.ASSESS_HISTORY":
        # Decisions 4-5 / RV04 CS-A3, CS-A5: provenance is its own label next to the verification badge; recorder and the
        # assessment history are shown; no action outside an IN_PROGRESS encounter; flagged CS-A1 rows read «Da verificare».
        size(p, 1440)
        history = [{"operation": "VERIFY", "to_verification": "CONFIRMED", "method_code": "PATIENT_CONFIRMATION", "reason_code": None,
                    "actor": {"display_name": "Dora Seconda"}, "recorded_at": "2026-11-08T10:30:00Z", "effective_at": "2026-11-08T10:30:00Z", "acting_encounter_invalidated": False}]
        base = {"assertion": "PRESENT", "status": "ACTIVE", "version": 2, "verification_required": False, "recorded_at": "2026-11-08T10:00:00Z",
                "recorder": {"display_name": "Dottoressa QA"}}
        mount(p, "conditions", {"allergies": [
            {**base, "public_id": "a1", "display": "Penicillina", "verification_status": "CONFIRMED", "source_encounter_invalidated": True,
             "assessment_encounter_invalidated": False, "history": history},
            {**base, "public_id": "a2", "display": "Lattice", "verification_status": "REFUTED", "source_encounter_invalidated": False,
             "assessment_encounter_invalidated": True, "history": [{**history[0], "to_verification": "REFUTED", "acting_encounter_invalidated": True}]}]})
        rows = p.locator(".doctor-condition-card").first.locator("tbody tr")
        expect(rows.nth(0).locator(".doctor-assertion-status")).to_contain_text("Verificato")
        expect(rows.nth(0).locator(".doctor-assertion-status")).to_contain_text("Da accesso invalidato")
        expect(rows.nth(0)).to_contain_text("Registrata da Dottoressa QA")
        rows.nth(0).locator("summary").click()
        expect(rows.nth(0).locator(".doctor-assertion-history")).to_contain_text("Verificata · Conferma del paziente · Dora Seconda")
        expect(rows.nth(1).locator(".doctor-assertion-status")).to_contain_text("Da verificare")
        expect(rows.nth(1).locator(".doctor-assertion-status")).to_contain_text("Valutata in un accesso poi invalidato")
        mount(p, "conditions", {"status": "COMPLETED", "allergies": [{**base, "public_id": "a1", "display": "Penicillina", "verification_status": "UNCONFIRMED",
              "source_encounter_invalidated": False, "assessment_encounter_invalidated": False, "history": []}]})
        expect(p.locator(".doctor-assertion-actions")).to_have_count(0)
        return {}
    raise AssertionError(f"unknown case {key}")


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); args = parser.parse_args()
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="it-IT", timezone_id="Europe/Rome")
            page = context.new_page(); page.set_default_timeout(5000); errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # C05.1 flake diagnosis: record transport failures of static resources (URL + network error) in the failure output.
            failed_requests = []; page.on("requestfailed", lambda r: failed_requests.append(f"{r.url} {r.failure}"))
            page.route("**/__doctor__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__")
                page.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
                detail = case(page, args.case)
                assert not errors, errors
                result = {"case": args.case, "status": "PASS", **(detail or {})}
            except Exception:
                failed = traceback.format_exc() + "".join(f"requestfailed: {x}\n" for x in failed_requests)
            finally:
                context.close(); browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed: sys.stderr.write(failed)
    print(json.dumps(result, ensure_ascii=False)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
