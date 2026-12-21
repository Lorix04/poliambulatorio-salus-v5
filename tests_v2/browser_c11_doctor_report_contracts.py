"""C11 Doctor › Referto clinico (owner mockup 03, 2026-12-21): production ES modules and CSS in a real Chromium, synthetic
data, the recording fake API of the C05 contracts and no backend. This is a component gate, not a live-stack E2E claim."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_c05_doctor_contracts as c05  # noqa: E402
from browser_c05_doctor_contracts import calls, mount, size, visible_box  # noqa: E402
from browser_f44_f45_contracts import contained  # noqa: E402
from playwright.sync_api import expect  # noqa: E402

WIDTHS = (1920, 1440, 1280, 1200, 1024, 768, 430, 390, 320)
DOC = {"kind": "CLINICAL", "category": "REPORT", "status": "AVAILABLE", "version": 1, "mime_type": "application/pdf", "size_bytes": 84000}


def version(number, status, body, at, reason=None, documents=()):
    return {"public_id": f"v{number}", "version_no": number, "status": status, "body": body, "documents": list(documents),
            "provenance": {"recorded_at": at, "reason_code": reason}}


BODY = "Anamnesi\nPrima riga.\nEsame obiettivo\nSeconda riga.\nConclusioni\nTerza riga.\nIndicazioni\nQuarta riga."
FIRST = version(1, "FINAL", BODY, "2026-12-13T20:17:00Z", documents=[{**DOC, "public_id": "d1", "file_name": "referto-visita.pdf", "created_at": "2026-12-13T20:17:00Z"}])
SECOND = version(2, "AMENDED", BODY + "\nRiga aggiunta.", "2026-12-20T20:57:00Z", "ADDENDUM", [{**DOC, "public_id": "d2", "file_name": "referto-corretto.pdf", "created_at": "2026-12-20T20:57:00Z"}])


def detail(p, report, versions=None, **options):
    mount(p, "detail", {"report": report, "status": "COMPLETED", **({"reportPatch": {"versions": versions}} if versions is not None else {}), **options})


def case(p, key):
    page, paper, side = p.locator(".doctor-report-page"), p.locator(".doctor-report-paper"), p.locator(".doctor-side-stack")
    context, badge = p.locator(".doctor-sheet-context"), p.locator(".doctor-report-title--final .badge")
    size(p, 1280)
    if key == "C11R.HEADER":
        # one patient header, ordinary writing, four labelled facts; no second bar and no overlapping state pill
        detail(p, "AMENDED", [FIRST, SECOND])
        expect(context).to_have_count(1); expect(p.locator(".doctor-safety, .clinical-patient-context")).to_have_count(0)
        assert p.locator("main").inner_text().count("Gaia QA") == 1 and "GAIA" not in p.locator("main").inner_text()
        expect(context).to_contain_text("Data di nascita: 12/03/1984")
        assert context.locator("dt").all_inner_texts() == ["Prestazione", "Data e ora", "Sede", "Stato dell’accesso"]
        assert context.locator("dd").all_inner_texts() == ["Visita demo", "8 nov 2026, 11:00", "Sede demo", "Completato"]
        back, box = p.get_by_role("link", name="Riepilogo accesso", exact=True).bounding_box(), context.bounding_box()
        assert back["x"] <= box["x"] + 1 and back["y"] + back["height"] <= box["y"], (back, box)
        # an invalidated access is said in words here, never shown as completed
        detail(p, "FINAL", status="ENTERED_IN_ERROR"); expect(context.locator("dd").last).to_have_text("Invalidato")
        return {}
    if key == "C11R.STATES":
        detail(p, "FINAL", [FIRST])
        expect(badge).to_have_text("Finale"); expect(paper).to_contain_text("Finalizzato da Dottoressa QA il 13 dic 2026, 21:17")
        detail(p, "AMENDED", [FIRST, SECOND])
        expect(badge).to_have_text("Corretto"); expect(paper).to_contain_text("Corretto da Dottoressa QA il 20 dic 2026, 21:57"); expect(paper).to_contain_text("Riga aggiunta.")
        rows = side.locator(".doctor-version"); expect(rows).to_have_count(2)
        for row, texts in ((rows.nth(0), ("Versione 2", "Corrente", "Correzione", "20 dic 2026, 21:57", "Motivo: Integrazione")), (rows.nth(1), ("Versione 1", "Finale", "13 dic 2026, 21:17"))):
            for text in texts: expect(row).to_contain_text(text)
        expect(rows.nth(1)).not_to_contain_text("Corrente"); expect(rows.nth(1)).not_to_contain_text("Motivo")
        expect(rows.locator("a, button")).to_have_count(0)   # no command that does not exist
        expect(page.get_by_role("link", name="Crea correzione", exact=True)).to_have_attribute("href", "/app/doctor/reports/r1/amend")
        docs = side.locator(".doctor-document-row strong"); assert docs.all_inner_texts() == ["referto-corretto.pdf", "referto-visita.pdf"]
        # the server keeps generic file names: two «Apri» are told apart by upload date and report version too
        described = side.get_by_role("button", name="Apri", exact=True).evaluate_all("b=>b.map(e=>e.getAttribute('aria-describedby').split(' ').map(i=>document.getElementById(i).textContent).join(' '))")
        assert len(described) == 2 and all(f"Versione {n} del referto" in text for n, text in zip((2, 1), described)), described
        invalidate, column = page.get_by_role("button", name="Invalida referto", exact=True).bounding_box(), side.bounding_box()
        assert abs(invalidate["width"] - column["width"]) < 1.5 and invalidate["y"] - (docs.last.bounding_box()["y"]) > 60, (invalidate, column)
        # on a phone the author line runs under the state, over the whole sheet, and stays on one line
        size(p, 390); line, title = paper.locator(".doctor-report-title--final p").bounding_box(), paper.locator(".doctor-report-title--final").bounding_box()
        assert abs(line["width"] - title["width"]) < 1.5 and line["height"] < 30, (line, title)
        return {}
    if key == "C11R.INVALIDATED":
        detail(p, "ENTERED_IN_ERROR", [FIRST, SECOND])
        expect(badge).to_have_text("Invalidato"); expect(paper).to_contain_text("Documento invalidato. Non deve essere utilizzato per assumere decisioni cliniche."); expect(paper).to_contain_text("Prima riga.")
        for name in ("Crea correzione", "Invalida referto", "Aggiungi documento"): expect(page.get_by_text(name, exact=True)).to_have_count(0)
        expect(p.locator("input[type=file]")).to_have_count(0); expect(side).not_to_contain_text("Corrente")
        expect(side).to_contain_text("Allegati storici di un documento invalidato"); expect(side).to_contain_text("Nessuna correzione o caricamento di documenti è possibile su un referto invalidato.")
        side.get_by_role("button", name="Apri", exact=True).first.click(); p.wait_for_function("()=>window.__calls.some(c=>c[0]==='downloadDocument')")
        assert calls(p, "downloadDocument")[0] == ["downloadDocument", "d2", {"acknowledgeInvalidated": True}]
        # a draft invalidated before its release was never final nor corrected: the page does not say so
        detail(p, "ENTERED_IN_ERROR", [version(1, "DRAFT", "", "2026-12-13T20:17:00Z")])
        for word in ("Finalizzato", "Corretto", "Finale"): expect(page).not_to_contain_text(word)
        expect(paper).to_contain_text("Il referto non contiene testo.")
        return {}
    if key == "C11R.PLAIN":
        # free text without the headings Salus knows: shown line by line, with no invented heading; no documents: said in words
        detail(p, "FINAL", [version(1, "FINAL", "Testo libero.\nSeconda riga del testo.", "2026-12-13T20:17:00Z")])
        expect(paper.locator("h2")).to_have_count(0); assert paper.locator(".doctor-report-section p").all_inner_texts() == ["Testo libero.", "Seconda riga del testo."]
        expect(side).to_contain_text("Nessun documento."); expect(side.get_by_text("Aggiungi documento")).to_be_visible()
        detail(p, "FINAL", [FIRST]); assert paper.locator("h2").all_inner_texts() == ["Anamnesi", "Esame obiettivo", "Conclusioni", "Indicazioni"]; expect(paper.locator("h2 svg")).to_have_count(0)
        return {}
    if key == "C11R.AUTHOR":
        # the name comes from the existing report list: when it cannot be read the page still opens, without a name
        detail(p, "FINAL", [FIRST], fail={"listReports": "500"})
        expect(paper).to_contain_text("Finalizzato il 13 dic 2026, 21:17"); expect(p.locator(".service-error, main .alert--danger")).to_have_count(0)
        # drafts and the correction page do not need it and keep their own patient context
        for view, report in (("detail", "DRAFT"), ("amend", "FINAL")):
            mount(p, view, {"report": report}); assert not calls(p, "listReports"), view
            expect(p.locator(".doctor-safety")).to_have_count(1); expect(p.locator(".clinical-patient-context")).to_have_count(1); expect(context).to_have_count(0)
        return {}
    if key == "C11R.IDENTITY":
        # CS-07: with the second bar gone, name and birth date stay on screen below the header while a long report scrolls
        long = [version(1, "FINAL", "Anamnesi\n" + "\n".join(f"Riga {n}." for n in range(120)), "2026-12-13T20:17:00Z")]
        for w, h in ((1440, 700), (1280, 900), (1024, 768), (768, 900), (390, 844), (320, 640), (320, 225)):
            size(p, w, h); detail(p, "FINAL", long); p.evaluate("()=>window.scrollTo(0,document.querySelector('.doctor-report-paper').getBoundingClientRect().height/2)")
            seen = p.evaluate("""()=>{const e=document.querySelector('.doctor-sheet-context__patient'),r=e.getBoundingClientRect(),bar=document.querySelector('.app-header').getBoundingClientRect();
              return {y:scrollY,top:r.top,bottom:r.bottom,header:bar.bottom,hit:[.15,.85].every(k=>e.contains(document.elementFromPoint(r.left+30,r.top+r.height*k)))}}""")
            assert seen["y"] > 300 and seen["top"] >= seen["header"] - 1 and seen["bottom"] <= h * .4 and seen["hit"], (w, h, seen)
        return {}
    if key == "C11R.LAYOUT":
        wide = [FIRST, version(2, "AMENDED", BODY + "\n" + "Parolalunghissima" * 12, "2026-12-20T20:57:00Z", "TRANSCRIPTION_ERROR", [{**DOC, "public_id": "d9", "file_name": "referto_" + "x" * 90 + ".pdf", "created_at": "2026-12-20T20:57:00Z"}])]
        for w in WIDTHS:
            size(p, w)
            for status, versions in (("AMENDED", wide), ("ENTERED_IN_ERROR", wide)):
                detail(p, status, versions); contained(p)
                small = p.evaluate("()=>[...document.querySelectorAll('.doctor-report-page :is(a,button,label.button)')].filter(e=>e.getBoundingClientRect().height<43.5).map(e=>e.textContent)")
                assert not small, (w, status, small)
                cut = p.evaluate("()=>[...document.querySelectorAll('.doctor-report-page :is(h1,h2,p,dd,dt,strong,span,small)')].filter(e=>e.clientWidth&&e.scrollWidth>e.clientWidth+1&&getComputedStyle(e).display!=='inline').map(e=>e.textContent.slice(0,40))")
                assert not cut, (w, status, cut)
            icons = p.evaluate("()=>[...document.querySelectorAll('.doctor-report-page svg')].map(s=>[s.getAttribute('aria-hidden'),s.getBoundingClientRect().width]).filter(([,w])=>w>0)")   # 0 = not displayed
            assert len(icons) >= 8 and all(hidden == "true" and 15.5 <= width <= 18.5 for hidden, width in icons), (w, icons)
        return {"widths": list(WIDTHS)}
    if key == "C11R.TITLES":
        # owner 2026-12-21: «Esame obiettivo» read as one word. Every title of the report pages keeps a readable word gap.
        for w in (1280, 390):
            size(p, w)
            for view, report in (("detail", "FINAL"), ("detail", "AMENDED"), ("detail", "ENTERED_IN_ERROR"), ("detail", "DRAFT"), ("amend", "FINAL")):
                mount(p, view, {"report": report, "status": "COMPLETED", **({} if report == "DRAFT" else {"reportPatch": {"versions": [FIRST, SECOND]}})}); p.evaluate("()=>document.fonts.ready")
                gaps = p.evaluate("""()=>[...document.querySelectorAll('.doctor-report-page :is(h1,h2,h3),.doctor-sheet-context strong')].flatMap(e=>{const walk=document.createTreeWalker(e,NodeFilter.SHOW_TEXT),found=[];
                  while(walk.nextNode()){const t=walk.currentNode;for(const m of t.data.matchAll(/(?<=\\S) (?=\\S)/g)){const r=document.createRange();r.setStart(t,m.index);r.setEnd(t,m.index+1);const b=r.getBoundingClientRect();if(b.width)found.push([t.data,b.width/parseFloat(getComputedStyle(e).fontSize)])}}return found})""")
                assert gaps and all(gap >= .25 for _, gap in gaps), (w, view, report, gaps)
        return {}
    raise KeyError(key)


if __name__ == "__main__":
    c05.case = case
    raise SystemExit(c05.main())
