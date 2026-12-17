"""C07 Health Manager behavioral contracts: production ES modules and CSS in a real Chromium, controlled synthetic data,
a recording fake API and no backend (same isolated loopback static server as browser_f44_f45_contracts.py).
This is a component gate, not a live-stack E2E claim."""
from pathlib import Path
import argparse
import json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = (ROOT / "tests_v2/manager_c07_contract_fixture.mjs").read_bytes()


def mount(p, view, options=None):
    p.evaluate("async([v,o])=>{const {mountManager}=await import('/__manager__.mjs');await mountManager(v,o)}", [view, options or {}])
    expect(p.locator("main h1")).to_be_visible()
    expect(p.locator("main .loading-state")).to_have_count(0)


def calls(p, name):
    return p.evaluate("(n)=>window.__calls.filter(c=>c[0]===n)", name)


def rome_day(p):
    return p.evaluate("()=>new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome'}).format(new Date())")


# C07 final F60: publishing is offered only to an organization-wide manager (privacy.notice.manage and no site workplace),
# so every publication case mounts the page as one; C07F.PRIV_SITE_NO_PUBLISH covers the site-bound manager.
ORG = {"orgWide": True}


PRIVACY_TABLE_PROBE = """()=>{const t=document.querySelector('.gov-privacy-list table');const w=t.closest('.table-wrap');
 const b=[...t.querySelectorAll('tbody button')].at(-1);b.scrollIntoView({block:'center',inline:'nearest'});const br=b.getBoundingClientRect();
 const hit=document.elementFromPoint(br.left+br.width/2,br.top+br.height/2);
 return {wrap:{client:w.clientWidth,scroll:w.scrollWidth,role:w.getAttribute('role'),tabindex:w.getAttribute('tabindex'),label:w.getAttribute('aria-label')},
  docOverflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,buttonReachable:!!hit&&(hit===b||b.contains(hit))}}"""


def open_draft(p):
    p.locator(".gov-privacy-list tbody tr").filter(has_text="V2").get_by_role("button", name="Apri").click()
    expect(p.get_by_role("button", name="Pubblica questa bozza")).to_be_visible()


def publish_dialog(p):
    p.get_by_role("button", name="Pubblica questa bozza").click()
    d = p.get_by_role("dialog", name="Pubblicare la versione V2?")
    expect(d).to_be_visible()
    return d


def kpi(p, region, label):
    """The value shown next to a KPI label inside a named overview region."""
    item = p.get_by_role("region", name=region).locator(".gov-kpi").filter(has=p.locator(".gov-kpi__label", has_text=label))
    expect(item).to_have_count(1)
    return item.locator(".gov-kpi__value").inner_text().strip()


def revoke_with(p, fail, extra=None):
    mount(p, "care", {"fail": {"revokeCareRelationship": fail}, **(extra or {})})
    p.get_by_role("button", name="Revoca relazione").click()
    d = p.get_by_role("dialog", name="Revoca relazione")
    d.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE")   # C07 final B2: closed list, no free text
    d.get_by_role("button", name="Conferma revoca").click()
    expect(d.locator(".alert")).to_be_visible()
    return d


def readable_dialog_body(d):
    """C07 rc3 real-Chrome finding: a confirmation without an icon must not squeeze its fields into the danger dialog's
    narrow icon column, nor stack two paragraphs in the same grid cell. Every visible block spans the body and none overlap."""
    g = d.evaluate("""el=>{const b=el.querySelector('.dialog__body');const cs=getComputedStyle(b);
      const inner=b.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight);
      const boxes=[...b.children].map(k=>{const r=k.getBoundingClientRect();return {tag:k.tagName,cls:k.className,w:r.width,top:r.top,bottom:r.bottom}}).filter(x=>x.bottom>x.top);
      return {inner,boxes}}""")
    for box in g["boxes"]:
        assert box["w"] >= 0.7 * g["inner"], g
    ordered = sorted(g["boxes"], key=lambda x: x["top"])
    for a, b in zip(ordered, ordered[1:]):
        assert b["top"] >= a["bottom"] - 1, g
    # rc4 real-Chrome nit: field labels and impact items read from the start edge, not centred like a state message.
    aligns = d.evaluate("el=>[...el.querySelectorAll('.dialog__body label, .dialog__body li')].map(n=>getComputedStyle(n).textAlign)")
    assert aligns and all(a in ("left", "start") for a in aligns), aligns


def case(p, key):
    # ------------------------------------------------------------------ T7 privacy publication (explicit confirmation)
    if key == "C07.PRIV_CONFIRM":
        mount(p, "privacy", ORG); open_draft(p)
        d = publish_dialog(p)
        expect(d).to_contain_text("V1")                       # the version that will be retired is named
        assert len(calls(p, "getCurrentPrivacyNotice")) == 1   # EXT-C07-01: the version in force is asked to the server
        assert calls(p, "publishPrivacyNotice") == []          # opening the dialog sends nothing
        d.get_by_role("button", name="Indietro").click()
        expect(d).to_have_count(0)
        assert calls(p, "publishPrivacyNotice") == []          # cancelling sends nothing
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        status = p.locator(".gov-privacy-feedback[role=status]")
        expect(status).to_contain_text("Versione V2 pubblicata")
        expect(status).to_be_focused()                         # RV05-1: the trigger is gone, focus lands on the outcome
        assert calls(p, "publishPrivacyNotice") == [["publishPrivacyNotice", "pn2", '"privacy-notice:pn2:1"', "pn1"]]   # DEC-C07-16 expected current
        assert len(calls(p, "governancePrivacyNotices")) == 2  # the list shown afterwards is the server's
        expect(p.locator(".gov-privacy-list tbody tr").filter(has_text="V2")).to_contain_text("Pubblicata")
        return {"feedback": status.inner_text()}
    if key in ("C07.PRIV_412", "C07.PRIV_409", "C07.PRIV_UNCERTAIN"):
        kind, text = {"C07.PRIV_412": ("412:PRECONDITION_FAILED", "modificata nel frattempo"),
                      "C07.PRIV_409": ("409:INVALID_STATE_TRANSITION", "non è più una bozza"),
                      "C07.PRIV_UNCERTAIN": ("network", "Esito non confermato")}[key]
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": kind}}); open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text(text)
        expect(d.get_by_role("button", name="Pubblica versione")).to_be_disabled()   # RV-C07-07 F3: no blind retry
        expect(alert).to_be_focused()                          # RV-C07-08: the blocked confirm does not drop focus to <body>
        assert "pubblicata" not in p.locator(".gov-privacy-feedback").inner_text()
        d.get_by_role("button", name="Indietro").click()
        expect(d).to_have_count(0)
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governancePrivacyNotices').length===2")
        return {"alert": alert.inner_text() if alert.count() else text}
    if key == "C07.PRIV_422":
        # RV-C07-08 N4: the one correctable failure says that nothing was published (not "esito non confermato")
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": "422:VALIDATION_ERROR"}}); open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text("nulla è stato pubblicato")
        expect(alert).not_to_contain_text("Esito non confermato")
        expect(d.get_by_role("button", name="Pubblica versione")).to_be_enabled()
        return {"alert": alert.inner_text()}
    if key == "C07.CONFIRM_BLOCKED_ACK":
        # RV-C07-08 N3: a confirm blocked by retryAfter stays blocked when the acknowledgement is ticked again
        p.evaluate("""async()=>{const {confirmationDialog}=await import('/js/components.mjs');confirmationDialog({title:'Confermare la prova?',
          message:'Prova sintetica.',confirmLabel:'Conferma prova',acknowledgeLabel:'Ho verificato',
          onConfirm:async()=>{throw Object.assign(Error('conflict'),{status:409});},errorMessage:()=>'Conflitto sintetico.',retryAfter:()=>false});}""")
        d = p.get_by_role("dialog", name="Confermare la prova?")
        ack = d.get_by_role("checkbox", name="Ho verificato"); confirm = d.get_by_role("button", name="Conferma prova")
        ack.check(); confirm.click()
        expect(d.locator(".alert")).to_contain_text("Conflitto sintetico.")
        expect(confirm).to_be_disabled()
        if ack.is_enabled():
            ack.uncheck(); ack.check()
        expect(confirm).to_be_disabled()
        return {}
    if key == "C07.DETAIL_LANDMARKS":
        # RV-C07-08 N1/N2: a notice inside a detail panel is not a complementary landmark nested in another one, and a
        # detail panel is named by the heading it currently shows (a draft is never announced as the notice in force).
        probe = """()=>[...document.querySelectorAll('main aside')].map(a=>({name:a.getAttribute('aria-label'),
          nested:Boolean(a.parentElement.closest('aside')),heading:a.querySelector(':scope h2')?.textContent||null}))"""
        mount(p, "privacy", ORG)
        expect(p.locator(".gov-detail h2")).to_have_text("Informativa attuale")
        published = p.evaluate(probe)
        open_draft(p)
        expect(p.locator(".gov-detail h2")).to_have_text("Dettaglio informativa")
        draft = p.evaluate(probe)
        expect(p.get_by_role("note", name="Versioni conservate")).to_have_count(1)
        p.evaluate("""async()=>{const {mountManager,careRows}=await import('/__manager__.mjs');
          await mountManager('care',{care:careRows().map(r=>({...r,scope_level:'UNRESOLVED',location_public_id:null}))})}""")
        expect(p.locator("main .loading-state")).to_have_count(0)
        expect(p.get_by_role("note", name="Sede non determinata")).to_have_count(1)
        care = p.evaluate(probe)
        for state in (published, draft, care):
            assert state and not any(a["nested"] for a in state), state
            names = [a["name"] for a in state]
            assert all(names) and len(set(names)) == len(names), state
            assert all(a["name"] == a["heading"] for a in state if a["heading"]), state
        return {"privacy_draft": draft, "care": care}
    if key == "C07.DIALOG_NARROW":
        # RV-C07-08: both deactivation dialogs stay readable below 27rem (compact dialog rule) and with the alert shown
        p.set_viewport_size({"width": 400, "height": 860})
        mount(p, "availability")
        p.locator(".gov-rule-inventory tbody tr").nth(0).get_by_role("button", name="Disattiva Template ricorrente").click()
        d = p.get_by_role("dialog", name="Disattivare: Template ricorrente?")
        readable_dialog_body(d)
        d.get_by_role("button", name="Disattiva regola").click()
        expect(d.locator(".alert")).to_contain_text("Seleziona un motivo")
        readable_dialog_body(d)
        d.get_by_role("button", name="Indietro").click()
        mount(p, "practitioners", {"orgWide": True})
        p.get_by_role("button", name="Disattiva professionista").click()
        d = p.get_by_role("dialog", name="Disattivare Daria Dimostrativa?")
        readable_dialog_body(d)
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("Seleziona un motivo")
        readable_dialog_body(d)
        assert calls(p, "deactivateAvailabilityRule") == [] and calls(p, "changeLifecycle") == []
        return {}
    if key == "C07.PRIV_CURRENT_OFFPAGE":
        # EXT-C07-01: the version in force (V1) is not on the page shown; the confirmation still names it and sends its id
        mount(p, "privacy", {**ORG, "noticeList": ["pn2"]})
        expect(p.locator(".gov-privacy-list tbody tr")).to_have_count(1)
        open_draft(p)
        d = publish_dialog(p)
        expect(d).to_contain_text("V1 · Informativa uno")
        expect(d).not_to_contain_text("Nessuna versione pubblicata")
        d.get_by_role("button", name="Pubblica versione").click()
        expect(p.locator(".gov-privacy-feedback")).to_contain_text("Versione V2 pubblicata")
        assert calls(p, "publishPrivacyNotice")[0][3] == "pn1", calls(p, "publishPrivacyNotice")
        return {}
    if key == "C07.PRIV_CURRENT_NONE":
        # the server says no version is in force ({data:null}): only then «Nessuna versione pubblicata», and null is sent
        mount(p, "privacy", {**ORG, "notices": [{"public_id": "pn2", "version_code": "V2", "title": "Informativa due", "body": "Testo due", "status": "DRAFT",
                                          "published_at": None, "retired_at": None, "version": 1}]})
        open_draft(p)
        d = publish_dialog(p)
        expect(d).to_contain_text("Nessuna versione pubblicata")
        d.get_by_role("button", name="Pubblica versione").click()
        expect(p.locator(".gov-privacy-feedback")).to_contain_text("Versione V2 pubblicata")
        assert calls(p, "publishPrivacyNotice")[0][3] is None, calls(p, "publishPrivacyNotice")
        return {}
    if key == "C07.PRIV_CURRENT_UNKNOWN":
        # EXT-C07-01: if the version in force cannot be read, no dialog opens, nothing is sent, nothing claims «nessuna»
        mount(p, "privacy", {**ORG, "fail": {"getCurrentPrivacyNotice": "network"}}); open_draft(p)
        p.get_by_role("button", name="Pubblica questa bozza").click()
        status = p.locator(".gov-privacy-feedback")
        expect(status).to_contain_text("Impossibile verificare quale informativa è in vigore")
        expect(status).to_be_focused()
        assert p.get_by_role("dialog").count() == 0
        assert calls(p, "publishPrivacyNotice") == []
        assert "Nessuna versione pubblicata" not in p.locator("main").inner_text()
        return {"feedback": status.inner_text()}
    if key == "C07.PRIV_CURRENT_CHANGED":
        # DEC-C07-16: the server refuses because the version in force changed after the confirmation; explicit, re-read
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": "409:PRIVACY_NOTICE_CURRENT_CHANGED"}}); open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text("L’informativa in vigore è cambiata dopo la tua conferma")
        expect(alert).to_contain_text("nulla è stato pubblicato")
        expect(d.get_by_role("button", name="Pubblica versione")).to_be_disabled()   # RV-C07-07 F3: re-read, then confirm again
        assert len(calls(p, "publishPrivacyNotice")) == 1     # no automatic retry
        d.get_by_role("button", name="Indietro").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governancePrivacyNotices').length===2")
        return {"alert": alert.inner_text() if alert.count() else ""}
    if key == "C07.PRIV_DETAIL_CLEARED":
        # EXT-C07-01: after a failed re-read the detail no longer shows a version the last read did not return
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": "412:PRECONDITION_FAILED"}, "failAfter": {"governancePrivacyNotices": [1, "network"]}})
        open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        expect(d.locator(".alert")).to_be_visible()
        d.get_by_role("button", name="Indietro").click()
        detail = p.locator(".gov-detail")
        expect(detail).to_contain_text("Dettaglio non disponibile")
        expect(detail).not_to_contain_text("V2")
        assert p.get_by_role("button", name="Pubblica questa bozza").count() == 0
        return {}
    if key in ("C07.GUARD_PRIVACY", "C07.GUARD_CARE", "C07.GUARD_SERVICES"):
        # INT-06: a page whose capability the active role lacks renders a denial state and requests nothing
        view, route, api_name = {"C07.GUARD_PRIVACY": ("privacy", "manager-privacy", "governancePrivacyNotices"),
                                 "C07.GUARD_CARE": ("care", "manager-care-relationships", "governanceCareRelationships"),
                                 "C07.GUARD_SERVICES": ("services", "manager-services", "governanceServices")}[key]
        mount(p, view, {"capabilities": ["organization.read"], "guardRoute": route})
        expect(p.locator("main h1")).to_have_text("Funzione non disponibile")
        p.wait_for_timeout(50)
        assert calls(p, api_name) == [], calls(p, api_name)
        assert p.locator("main button").count() == 0
        return {}
    if key == "C07.GUARD_ALLOWED":
        # INT-06 control: with the capability the guard steps aside and the page loads
        mount(p, "privacy", {"guardRoute": "manager-privacy"})
        expect(p.locator("main h1")).to_have_text("Privacy")
        assert len(calls(p, "governancePrivacyNotices")) == 1
        return {}
    if key == "C07.PRIV_READONLY":
        mount(p, "privacy", {"capabilities": ["organization.read"]})
        p.locator(".gov-privacy-list tbody tr").filter(has_text="V2").get_by_role("button", name="Apri").click()
        expect(p.locator(".gov-detail")).to_contain_text("V2")
        assert p.get_by_role("button", name="Pubblica questa bozza").count() == 0
        assert p.get_by_role("button", name="＋ Nuova versione").count() == 0
        return {}
    # ------------------------------------------------------------------ T8 directional overview
    if key == "C07.OVERVIEW_KPI":
        mount(p, "overview")
        day = rome_day(p)
        assert calls(p, "listAppointments") == []                                         # EXT-C07-03: no per-status page_size:1 lists
        assert calls(p, "governanceAppointmentCounts") == [["governanceAppointmentCounts", day, ""]]   # DEC-C07-17: one aggregate
        assert len(calls(p, "governanceCareRelationshipCounts")) == 1
        assert calls(p, "governanceCareRelationships") == []                              # no relationship rows are read for a count
        values = {label: kpi(p, "Appuntamenti di oggi", label) for label in ("Prenotati", "Accettati", "Erogati", "Annullati", "Non presentati", "Totale")}
        assert values == {"Prenotati": "4", "Accettati": "1", "Erogati": "3", "Annullati": "2", "Non presentati": "0", "Totale": "10"}, values
        assert kpi(p, "Credenziali professionali", "Scadute") == "1"
        assert kpi(p, "Credenziali professionali", "In scadenza entro 30 giorni") == "1"
        assert kpi(p, "Credenziali professionali", "Non in vigore (revocata, in attesa o futura)") == "0"   # INT-03
        assert kpi(p, "Credenziali professionali", "Valida ma non verificata (non prenotabile)") == "0"
        assert kpi(p, "Credenziali professionali", "Senza credenziale registrata") == "1"
        assert kpi(p, "Relazioni assistenziali", "Longitudinali in scadenza entro 30 giorni") == "1"
        for label, value in (("Sedi", "1"), ("Stanze", "2"), ("Prestazioni", "2"), ("Professionisti", "4")):
            assert kpi(p, "Struttura", label) == value, label
        expect(p.get_by_role("region", name="Struttura").locator("dl.gov-kpi-grid dt")).to_have_count(4)   # RV05-4 term/value pairs
        # C07 final EXT-C07-05: credentials and structure come from two server aggregates; no list is paged for a count
        assert len(calls(p, "governanceCredentialCounts")) == 1 and len(calls(p, "governanceStructureCounts")) == 1
        for listing in ("governancePractitioners", "governanceLocations", "governanceRooms", "governanceServices"):
            assert calls(p, listing) == [], listing
        main = p.locator("main")
        expect(main).to_contain_text("Europe/Rome")
        for href in ("/app/manager/practitioners", "/app/manager/care-relationships", "/app/manager/locations-rooms", "/app/manager/services"):
            expect(main.locator(f'a[href="{href}"]')).to_have_count(1)
        text = main.inner_text()
        assert "Paziente Riservato" not in text and "1980" not in text, text   # aggregates only: no patient identifiers
        return {"appointments": values}
    if key == "C07.OVERVIEW_RETRY":
        mount(p, "overview", {"failOnce": {"governanceAppointmentCounts": "network"}})
        region = p.get_by_role("region", name="Appuntamenti di oggi")
        expect(region.locator(".service-error, .alert")).to_have_count(1)
        expect(region.locator(".service-error h3")).to_have_count(1)    # RV05-2: nested under the section h2
        expect(region.locator(".service-error h2")).to_have_count(0)
        assert kpi(p, "Struttura", "Sedi") == "1"            # one failed indicator does not hide the others
        region.get_by_role("button", name="Riprova").click()
        expect(region.locator(".gov-kpi")).to_have_count(6)
        assert kpi(p, "Appuntamenti di oggi", "Totale") == "10"
        return {}
    if key == "C07.OVERVIEW_CAPABILITIES":
        mount(p, "overview", {"capabilities": ["organization.read", "catalog.manage", "staff.read"]})
        assert calls(p, "governanceAppointmentCounts") == [] and calls(p, "governanceCareRelationshipCounts") == []
        assert p.get_by_role("region", name="Appuntamenti di oggi").count() == 0
        assert p.get_by_role("region", name="Relazioni assistenziali").count() == 0
        assert kpi(p, "Credenziali professionali", "Scadute") == "1"
        return {}
    if key == "C07.OVERVIEW_CATALOG_GATE":
        # RV01-2: GET /governance/services requires catalog.manage, so catalog.read alone must not request it
        mount(p, "overview", {"capabilities": ["organization.read", "catalog.read", "staff.read"]})
        assert kpi(p, "Struttura", "Sedi") == "1"
        assert calls(p, "governanceServices") == []
        expect(p.get_by_role("region", name="Struttura").locator('.gov-kpi__label', has_text="Prestazioni")).to_have_count(0)
        return {}
    if key == "C07.OVERVIEW_ZERO":
        mount(p, "overview", {"appointments": {"BOOKED": 0, "CHECKED_IN": 0, "FULFILLED": 0, "CANCELLED": 0, "NO_SHOW": 0}, "care": [], "practitioners": []})
        assert kpi(p, "Appuntamenti di oggi", "Totale") == "0"
        assert kpi(p, "Credenziali professionali", "Scadute") == "0"
        assert kpi(p, "Relazioni assistenziali", "Longitudinali in scadenza entro 30 giorni") == "0"
        return {}
    if key == "C07.OVERVIEW_INVALID":
        # EXT-C07-04: null, "", missing, negative and fractional values are «Non disponibile», never 0; so is a total built on them
        mount(p, "overview", {"appointmentCounts": {"local_date": "x", "counts": {"BOOKED": None, "CHECKED_IN": "", "CANCELLED": -1, "NO_SHOW": 1.5}, "total": 0},
                              "careCounts": {"horizon_days": 30, "longitudinal_expiring": "3"}, "locationsTotal": None})
        for label in ("Prenotati", "Accettati", "Erogati", "Annullati", "Non presentati", "Totale"):
            assert kpi(p, "Appuntamenti di oggi", label) == "Non disponibile", label
        assert kpi(p, "Relazioni assistenziali", "Longitudinali in scadenza entro 30 giorni") == "Non disponibile"
        assert kpi(p, "Struttura", "Sedi") == "Non disponibile"
        assert kpi(p, "Struttura", "Stanze") == "2"            # a valid sibling stays shown
        return {}
    if key == "C07.OVERVIEW_PARTIAL":
        # EXT-C07-04: one malformed status makes the total unavailable while the valid statuses stay shown
        mount(p, "overview", {"appointmentCounts": {"local_date": "x", "counts": {"BOOKED": 4, "CHECKED_IN": 1, "FULFILLED": 3, "CANCELLED": 2}, "total": 10}})
        assert kpi(p, "Appuntamenti di oggi", "Prenotati") == "4"
        assert kpi(p, "Appuntamenti di oggi", "Non presentati") == "Non disponibile"
        assert kpi(p, "Appuntamenti di oggi", "Totale") == "Non disponibile"
        return {}
    if key == "C07.OVERVIEW_SITE_FILTER":
        # DEC-C07-10: an organization-wide manager narrows the site-scoped aggregates; a site-bound manager has no filter
        mount(p, "overview", {"orgWide": True})
        select = p.get_by_label("Sede degli indicatori di sede")
        expect(select.locator("option")).to_have_count(2)
        day = rome_day(p)
        select.select_option("loc1")
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceAppointmentCounts').length===2")
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceCareRelationshipCounts').length===2")
        assert calls(p, "governanceAppointmentCounts") == [["governanceAppointmentCounts", day, ""], ["governanceAppointmentCounts", day, "loc1"]]
        assert calls(p, "governanceCareRelationshipCounts") == [["governanceCareRelationshipCounts", ""], ["governanceCareRelationshipCounts", "loc1"]]
        assert len(calls(p, "governanceCredentialCounts")) == 1 and len(calls(p, "governanceStructureCounts")) == 1   # not re-read
        assert calls(p, "governancePractitioners") == []                             # EXT-C07-05: no practitioner pages for a count
        assert kpi(p, "Appuntamenti di oggi", "Totale") == "10"
        p.evaluate("()=>{document.querySelector('#app').replaceChildren()}")
        mount(p, "overview")
        assert p.get_by_label("Sede degli indicatori di sede").count() == 0
        return {}
    if key == "C07.OVERVIEW_SITE_RACE":
        # RV-C07-07 F2: a slow answer for a site no longer selected never overwrites the counts of the selected site
        counts = lambda n: {"BOOKED": n, "CHECKED_IN": 0, "FULFILLED": 0, "CANCELLED": 0, "NO_SHOW": 0}
        mount(p, "overview", {"orgWide": True, "appointmentCountsBySite": {"": counts(9), "loc1": counts(1)},
                              "delays": {"governanceAppointmentCounts": [0, 0, 800, 0]}})
        select = p.get_by_label("Sede degli indicatori di sede")
        expect(select.locator("option")).to_have_count(2)
        select.select_option("loc1")
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceAppointmentCounts').length===2")
        select.select_option("")                                                  # slow "Tutte le sedi" (800 ms)
        select.select_option("loc1")                                              # fast, answered first
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceAppointmentCounts').length===4")
        p.wait_for_timeout(1200)                                                  # the stale answer has arrived by now
        assert kpi(p, "Appuntamenti di oggi", "Totale") == "1"
        return {}
    # ------------------------------------------------------------------ T9 pager focus
    if key in ("C07.PAGER_FOCUS_STAFF", "C07.PAGER_FOCUS_PRACTITIONERS"):
        view, opts = ("staff", {}) if key.endswith("STAFF") else ("practitioners", {"pageSize": 2})
        mount(p, view, opts)
        p.get_by_role("button", name="Pagina successiva").click()
        expect(p.locator(".gov-page-current")).to_have_text("2")
        p.wait_for_function("()=>!!document.activeElement?.closest('.gov-page-nav')")
        announced = p.locator("main [role=status]").filter(has_text="Pagina 2")
        expect(announced).to_have_count(1)
        return {"focus": p.evaluate("()=>document.activeElement.getAttribute('aria-label')||document.activeElement.className")}
    # ------------------------------------------------------------------ T10 care-relationship errors
    if key == "C07.CARE_412_REFETCH":
        d = revoke_with(p, "412:PRECONDITION_FAILED")
        expect(d.locator(".alert")).to_contain_text("modificata nel frattempo")
        expect(d.locator(".alert")).not_to_contain_text("aggiornat")              # EXT-C07-02: the refusal does not claim the re-read
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceCareRelationships').length===2")
        expect(d.locator("[role=status]")).to_contain_text("Elenco aggiornato con lo stato attuale")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()   # no blind retry
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07.CARE_409_REFETCH":
        d = revoke_with(p, "409:INVALID_STATE_TRANSITION")
        expect(d.locator(".alert")).to_contain_text("non è più attiva")
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceCareRelationships').length===2")
        expect(d.locator("[role=status]")).to_contain_text("Elenco aggiornato con lo stato attuale")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        return {}
    if key == "C07.CARE_REREAD_FAIL":
        # EXT-C07-02: a conflict followed by a failed re-read says so; the user is not told the list is current
        d = revoke_with(p, "412:PRECONDITION_FAILED", {"failAfter": {"governanceCareRelationships": [1, "network"]}})
        expect(d.locator("[role=status]")).to_contain_text("Aggiornamento dell’elenco non riuscito")
        expect(d.locator("[role=status]")).not_to_contain_text("Elenco aggiornato con lo stato attuale")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        return {}
    if key == "C07.CARE_UNCERTAIN":
        # EXT-C07-02: a lost answer is uncertain and is not retried blindly
        d = revoke_with(p, "network")
        expect(d.locator(".alert")).to_contain_text("Esito della richiesta non confermato")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07.CARE_5XX":
        # RV-C07-07 F4: a 5xx answer may follow a committed write: uncertain, no blind retry
        d = revoke_with(p, "502:BAD_GATEWAY")
        expect(d.locator(".alert")).to_contain_text("Esito della richiesta non confermato")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07.CARE_LANDMARKS":
        # rc4 axe landmark-unique: the DEC-04 notice added a second complementary landmark; every aside needs its own name
        mount(p, "care")
        names = p.evaluate("()=>[...document.querySelectorAll('main aside')].map(a=>a.getAttribute('aria-label'))")
        assert len(names) >= 2 and all(names) and len(set(names)) == len(names), names
        return {"asides": names}
    if key == "C07.CARE_NO_CREATE":
        # DEC-C07-04: no creation control (manual patient identifier not approved); the reason is stated; nothing is sent
        mount(p, "care")
        assert p.get_by_role("button", name="Nuova relazione").count() == 0
        assert p.locator("input[name=patient_public_id]").count() == 0
        expect(p.locator("main")).to_contain_text("Nuove relazioni non disponibili da questa pagina")
        expect(p.locator("main")).to_contain_text("ricerca guidata e minimizzata")
        assert calls(p, "createCareRelationship") == []
        return {}
    if key == "C07.CARE_VALIDATION":
        # control: 422 VALIDATION_ERROR keeps the generic validation message (revoke is the only command left on this page)
        d = revoke_with(p, "422:VALIDATION_ERROR")
        expect(d.locator(".alert")).to_contain_text("Verifica identificativi")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_enabled()   # a validation error may be corrected
        return {}
    # ------------------------------------------------------------------ DEC-C07-05 availability rule deactivation
    if key in ("C07.AVAIL_DEACTIVATE", "C07.AVAIL_CONFLICTS_CHANGED", "C07.AVAIL_IMPACT_FAIL"):
        opts = {"C07.AVAIL_DEACTIVATE": {}, "C07.AVAIL_CONFLICTS_CHANGED": {"fail": {"deactivateAvailabilityRule": "409:AVAILABILITY_RULE_CONFLICTS_CHANGED"}},
                "C07.AVAIL_IMPACT_FAIL": {"fail": {"availabilityRuleImpact": "network"}}}[key]
        mount(p, "availability", opts)
        rows = p.locator(".gov-rule-inventory tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.nth(1).get_by_role("button", name="Disattiva Template ricorrente")).to_have_count(0)   # INACTIVE: no action
        rows.nth(0).get_by_role("button", name="Disattiva Template ricorrente").click()
        status = p.locator(".gov-rule-outcome")
        if key == "C07.AVAIL_IMPACT_FAIL":
            expect(status).to_contain_text("Impossibile calcolare l’impatto: nulla è stato inviato")
            assert p.get_by_role("dialog").count() == 0 and calls(p, "deactivateAvailabilityRule") == []
            return {}
        d = p.get_by_role("dialog", name="Disattivare: Template ricorrente?")
        expect(d).to_contain_text("2 appuntamenti futuri resterebbero senza una regola che lo copre")
        expect(d).to_contain_text("non vengono annullati né spostati")
        readable_dialog_body(d)
        assert calls(p, "deactivateAvailabilityRule") == []                         # the preview sends nothing
        d.get_by_role("button", name="Disattiva regola").click()                    # no reason chosen yet
        expect(d.locator(".alert")).to_contain_text("Seleziona un motivo")
        readable_dialog_body(d)                                                    # RV-C07-08: also with the alert shown
        assert calls(p, "deactivateAvailabilityRule") == []
        d.get_by_label("Motivo").select_option("SCHEDULE_CHANGED")
        d.get_by_role("button", name="Disattiva regola").click()
        if key == "C07.AVAIL_CONFLICTS_CHANGED":
            expect(d.locator(".alert")).to_contain_text("Gli appuntamenti interessati sono cambiati dopo l’anteprima")
            expect(d.get_by_role("button", name="Disattiva regola")).to_be_disabled()
            assert len(calls(p, "deactivateAvailabilityRule")) == 1
            return {}
        expect(status).to_contain_text("Regola disattivata.")
        expect(status).to_be_focused()                                             # the trigger row is re-rendered
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='listAvailabilityRules').length>=2")
        expect(status).to_contain_text("Regola disattivata.")                      # not overwritten by the re-read
        expect(p.locator(".gov-rule-inventory tbody tr").nth(0)).not_to_contain_text("Attiv")
        sent = calls(p, "deactivateAvailabilityRule")[0]
        assert sent[1:] == ["template", "tp1", '"availability-template:tp1:1"', {"reason_code": "SCHEDULE_CHANGED", "expected_conflicts": 2}], sent
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='listAvailabilityRules').length>=2")
        return {}
    # ------------------------------------------------------------------ DEC-C07-06 practitioner deactivation (FE-81)
    if key == "C07.PRACT_SITE_NO_ACTION":
        mount(p, "practitioners")                                              # site-bound manager (DEC-C07-01)
        expect(p.locator(".gov-detail")).to_contain_text("Daria Dimostrativa")
        expect(p.get_by_role("button", name="Disattiva professionista")).to_have_count(0)
        return {}
    if key in ("C07.PRACT_DEACTIVATE", "C07.PRACT_IMPACT_INVALID", "C07.PRACT_STALE"):
        opts = {"C07.PRACT_DEACTIVATE": {"orgWide": True},
                "C07.PRACT_IMPACT_INVALID": {"orgWide": True, "impactCounts": {"future_appointments": None, "open_encounters": 1,
                                             "active_care_relationships": 0, "nurse_assignments": 0, "own_participations": 0}},
                "C07.PRACT_STALE": {"orgWide": True, "fail": {"changeLifecycle": "412:PRECONDITION_FAILED"}}}[key]
        mount(p, "practitioners", opts)
        expect(p.locator(".gov-detail")).to_contain_text("Daria Dimostrativa")
        p.get_by_role("button", name="Disattiva professionista").click()
        status = p.locator(".gov-practitioner-outcome")
        if key == "C07.PRACT_IMPACT_INVALID":                                  # EXT-04: a missing count is never shown as 0
            expect(status).to_contain_text("Impatto non disponibile: nulla è stato inviato")
            assert p.get_by_role("dialog").count() == 0 and calls(p, "changeLifecycle") == []
            return {}
        d = p.get_by_role("dialog", name="Disattivare Daria Dimostrativa?")
        for text in ("Appuntamenti futuri: 3", "Visite aperte di cui è responsabile: 1", "Relazioni di cura attive: 2",
                     "Assegnazioni infermieristiche nelle sue visite aperte: 1", "Nessun appuntamento, visita, relazione o assegnazione viene annullato"):
            expect(d).to_contain_text(text)
        readable_dialog_body(d)
        assert calls(p, "changeLifecycle") == []                               # the preview sends nothing
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("Seleziona un motivo")
        readable_dialog_body(d)                                                    # RV-C07-08: also with the alert shown
        assert calls(p, "changeLifecycle") == []
        d.get_by_label("Motivo").select_option("LEFT_ORGANIZATION")
        d.get_by_role("button", name="Disattiva professionista").click()
        if key == "C07.PRACT_STALE":
            expect(d.locator(".alert")).to_contain_text("modificato nel frattempo")
            expect(d.get_by_role("button", name="Disattiva professionista")).to_be_disabled()
            assert len(calls(p, "changeLifecycle")) == 1
            return {}
        expect(status).to_contain_text("Professionista disattivato.")
        expect(status).to_be_focused()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governancePractitioners').length>=2")
        expect(status).to_contain_text("Professionista disattivato.")
        sent = calls(p, "changeLifecycle")[0]
        # R01-C: the confirmation also carries the five counts shown in the preview, as they were read.
        assert sent[1:] == ["practitioners", "pr1", "inactivate", '"practitioner:pr1:1"', {"reason_code": "LEFT_ORGANIZATION",
                            "expected_counts": {"future_appointments": 3, "open_encounters": 1, "active_care_relationships": 2,
                                                "nurse_assignments": 1, "own_participations": 0}}], sent
        assert calls(p, "lifecycleImpact")[0][1:] == ["practitioners", "pr1"]
        return {}
    # ------------------------------------------------------------------ R01-C impact changed, R01-E site projection
    if key.startswith("R01.PRACT_"):
        return r01_practitioner(p, key)
    # ------------------------------------------------------------------ T11 services
    if key == "C07.SERVICES_SPECIALTY_FAIL":
        mount(p, "services", {"fail": {"listSpecialties": "network"}})
        expect(p.locator(".gov-service-results tbody tr")).to_have_count(2)
        expect(p.locator(".gov-specialties .service-error, .gov-specialties .alert")).to_have_count(1)
        return {}
    if key == "C07.SERVICES_ONE_SPECIALTY_CALL":
        mount(p, "services")
        expect(p.locator(".gov-service-results tbody tr")).to_have_count(2)
        expect(p.locator("select[name=specialty] option")).to_have_count(3)
        expect(p.locator(".gov-specialty-row")).to_have_count(2)
        assert len(calls(p, "listSpecialties")) == 1, calls(p, "listSpecialties")
        return {}
    if key == "C07.SERVICES_PRICE":
        mount(p, "services")
        rows = p.locator(".gov-service-results tbody tr")
        expect(rows.nth(0)).to_contain_text("0,00")
        expect(rows.nth(1)).to_contain_text("Non definita")
        expect(p.locator(".gov-detail")).to_contain_text("0,00")
        rows.nth(1).get_by_role("button", name="Apri").click()
        expect(p.locator(".gov-detail")).to_contain_text("Non definita")
        return {}
    # ------------------------------------------------------------------ C07 final closure (B2, N5/F57, F60)
    if key == "C07F.CARE_REASON_SELECT":
        # B2: the revocation reason is a closed list of six codes; no free text, nothing sent without a choice
        mount(p, "care")
        p.get_by_role("button", name="Revoca relazione").click()
        d = p.get_by_role("dialog", name="Revoca relazione")
        assert d.locator("input[name=reason_code]").count() == 0
        reason = d.get_by_label("Motivo della revoca", exact=True)
        values = reason.evaluate("s=>[...s.options].map(o=>o.value)")
        assert values == ["", "END_OF_CARE", "PATIENT_REQUEST", "PRACTITIONER_UNAVAILABLE", "CREATED_IN_ERROR",
                          "DUPLICATE_RELATIONSHIP", "ADMINISTRATIVE_CORRECTION"], values
        d.get_by_role("button", name="Conferma revoca").click()
        assert calls(p, "revokeCareRelationship") == []                 # no choice: nothing is sent
        reason.select_option("PATIENT_REQUEST")
        d.get_by_role("button", name="Conferma revoca").click()
        expect(d).to_have_count(0)
        assert calls(p, "revokeCareRelationship") == [["revokeCareRelationship", "c1", "PATIENT_REQUEST", 3]]
        expect(p.locator("main [role=status]").filter(has_text="Relazione revocata")).to_have_count(1)
        return {"options": values}
    if key == "C07F.CARE_DOUBLE_CLICK":
        # N5: a double click sends one request (the dialog is pending while the first one runs)
        mount(p, "care", {"delays": {"revokeCareRelationship": [400]}})
        p.get_by_role("button", name="Revoca relazione").click()
        d = p.get_by_role("dialog", name="Revoca relazione")
        d.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE")
        d.get_by_role("button", name="Conferma revoca").dblclick()
        expect(d).to_have_count(0)
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07F.CARE_408":
        # N5: 408 is uncertain (the write may have happened): no blind retry, the list is re-read and reconciled
        d = revoke_with(p, "408:REQUEST_TIMEOUT")
        expect(d.locator(".alert")).to_contain_text("Esito della richiesta non confermato")
        expect(d.locator(".alert")).to_be_focused()
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceCareRelationships').length===2")
        expect(d.locator("[role=status]")).to_contain_text("ancora attiva")
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07F.CARE_401":
        # N5: an expired session is its own state (central handling elsewhere); nothing changed, nothing is resent
        d = revoke_with(p, "401:AUTHENTICATION_REQUIRED")
        expect(d.locator(".alert")).to_contain_text("Sessione scaduta")
        expect(d.locator(".alert")).not_to_contain_text("non confermato")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        assert len(calls(p, "revokeCareRelationship")) == 1
        assert len(calls(p, "governanceCareRelationships")) == 1
        return {}
    if key == "C07F.CARE_429":
        # N5: rate limited = certain no change; no automatic retry, a deliberate one stays possible (no Retry-After in the contract)
        d = revoke_with(p, "429:RATE_LIMITED")
        expect(d.locator(".alert")).to_contain_text("Troppe richieste")
        expect(d.locator(".alert")).to_contain_text("nulla è stato modificato")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_enabled()
        p.wait_for_timeout(300)
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07F.CARE_403":
        d = revoke_with(p, "403:ACCESS_DENIED")
        expect(d.locator(".alert")).to_contain_text("Operazione non autorizzata")
        expect(d.locator(".alert")).to_be_focused()
        return {}
    if key == "C07F.CARE_UNCERTAIN_APPLIED":
        # N5: the server committed and the answer was lost; the re-read shows the relationship revoked (never "revocata da te")
        mount(p, "care", {"failCommitted": {"revokeCareRelationship": "network"}})
        p.get_by_role("button", name="Revoca relazione").click()
        d = p.get_by_role("dialog", name="Revoca relazione")
        d.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE")
        d.get_by_role("button", name="Conferma revoca").click()
        expect(d.locator(".alert")).to_contain_text("Esito della richiesta non confermato")
        expect(d.locator("[role=status]")).to_contain_text("risulta revocata")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {}
    if key == "C07F.CARE_UNCERTAIN_NOT_APPLIED":
        d = revoke_with(p, "network")
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governanceCareRelationships').length===2")
        status = d.locator("[role=status]")
        expect(status).to_contain_text("ancora attiva")
        expect(status).to_contain_text("riapri la revoca")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        return {"reread": status.inner_text()}
    if key == "C07F.CARE_UNCERTAIN_UNRECONCILED":
        # N5 "cannot reconcile": the re-read does not return the relationship, so the outcome stays unknown
        d = revoke_with(p, "network", {"careAfter": []})
        expect(d.locator("[role=status]")).to_contain_text("Impossibile stabilire l’esito")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        return {}
    if key == "C07F.CARE_UNCERTAIN_REREAD_FAIL":
        d = revoke_with(p, "network", {"failAfter": {"governanceCareRelationships": [1, "network"]}})
        expect(d.locator("[role=status]")).to_contain_text("Aggiornamento dell’elenco non riuscito")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        return {}
    if key == "C07F.CARE_REREAD_PENDING":
        # N5 "re-read in progress" is announced while the list is being read again
        d = revoke_with(p, "network", {"delays": {"governanceCareRelationships": [0, 800]}})
        expect(d.locator("[role=status]")).to_contain_text("Aggiornamento dell’elenco in corso")
        expect(d.locator("[role=status]")).to_contain_text("ancora attiva", timeout=3000)
        return {}
    if key == "C07F.CARE_COMMITTED_UNREADABLE":
        # N5 "confirmed": the server committed (2xx) but the body is unreadable; never "nothing changed", no retry, re-read reconciles
        mount(p, "care", {"failCommitted": {"revokeCareRelationship": "unreadable:200"}})
        p.get_by_role("button", name="Revoca relazione").click()
        d = p.get_by_role("dialog", name="Revoca relazione")
        d.get_by_label("Motivo della revoca", exact=True).select_option("END_OF_CARE")
        d.get_by_role("button", name="Conferma revoca").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text("accettata dal server")
        expect(alert).not_to_contain_text("nulla è stato modificato")
        expect(d.locator("[role=status]")).to_contain_text("risulta revocata")
        expect(d.get_by_role("button", name="Conferma revoca")).to_be_disabled()
        assert len(calls(p, "revokeCareRelationship")) == 1
        return {"alert": alert.inner_text()}
    if key in ("C07F.DEACTIVATE_COMMITTED_UNREADABLE", "C07F.RULE_COMMITTED_UNREADABLE", "C07F.PRACTITIONER_COMMITTED_UNREADABLE"):
        out = {}   # R02-11: the two commands also have a case each, so that a failure names the command
        only = {"C07F.RULE_COMMITTED_UNREADABLE": "availability", "C07F.PRACTITIONER_COMMITTED_UNREADABLE": "practitioners"}.get(key)
        for view, opts, row_button, dialog, reason, confirm in (
                ("availability", {"failCommitted": {"deactivateAvailabilityRule": "unreadable:200"}}, "Disattiva Template ricorrente",
                 "dialog.gov-availability-deactivate", "SCHEDULE_CHANGED", "Disattiva regola"),
                ("practitioners", {"orgWide": True, "failCommitted": {"changeLifecycle": "unreadable:200"}}, "Disattiva professionista",
                 "Disattivare Daria Dimostrativa?", "LEFT_ORGANIZATION", "Disattiva professionista")):
            if only and view != only:
                continue
            p.evaluate("()=>{document.querySelector('#app').replaceChildren();document.querySelectorAll('dialog').forEach(d=>d.remove())}")
            mount(p, view, opts)
            if view == "availability":
                p.locator(".gov-rule-inventory tbody tr").nth(0).get_by_role("button", name=row_button).click()
                d = p.locator(dialog)
            else:
                expect(p.locator(".gov-detail")).to_contain_text("Daria Dimostrativa")
                p.locator(".gov-detail").get_by_role("button", name=row_button).click()
                d = p.get_by_role("dialog", name=dialog)
            d.get_by_label("Motivo").select_option(reason)
            d.get_by_role("button", name=confirm).click()
            alert = d.locator(".alert")
            expect(alert).to_contain_text("accettata dal server")
            expect(alert).not_to_contain_text("nulla è stato")
            expect(d.get_by_role("button", name=confirm)).to_be_disabled()
            out[view] = alert.inner_text()
        return out
    if key == "C07F.PRIV_COMMITTED_UNREADABLE":
        mount(p, "privacy", {**ORG, "failCommitted": {"publishPrivacyNotice": "unreadable:200"}}); open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text("accettata dal server")
        expect(alert).not_to_contain_text("nulla è stato pubblicato")
        expect(d.get_by_role("button", name="Pubblica versione")).to_be_disabled()
        assert len(calls(p, "publishPrivacyNotice")) == 1
        return {"alert": alert.inner_text()}
    if key in ("C07F.PRIV_401", "C07F.PRIV_429"):
        fail, text, enabled = {"C07F.PRIV_401": ("401:AUTHENTICATION_REQUIRED", "Sessione scaduta", False),
                               "C07F.PRIV_429": ("429:RATE_LIMITED", "Troppe richieste", True)}[key]
        mount(p, "privacy", {**ORG, "fail": {"publishPrivacyNotice": fail}}); open_draft(p)
        d = publish_dialog(p)
        d.get_by_role("button", name="Pubblica versione").click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text(text)
        expect(alert).to_contain_text("nulla è stato pubblicato")
        expect(alert).not_to_contain_text("Esito non confermato")
        button = d.get_by_role("button", name="Pubblica versione")
        expect(button).to_be_enabled() if enabled else expect(button).to_be_disabled()
        assert len(calls(p, "publishPrivacyNotice")) == 1
        return {}
    if key == "C07F.PRIV_SITE_NO_PUBLISH":
        # F60: a site-bound manager with privacy.notice.manage may create drafts but is not offered publication (server: 403)
        mount(p, "privacy")
        expect(p.get_by_role("button", name="＋ Nuova versione")).to_have_count(1)
        p.locator(".gov-privacy-list tbody tr").filter(has_text="V2").get_by_role("button", name="Apri").click()
        expect(p.locator(".gov-detail")).to_contain_text("V2")
        assert p.get_by_role("button", name="Pubblica questa bozza").count() == 0
        expect(p.locator(".gov-detail")).to_contain_text("Direzione dell’intera organizzazione")
        assert calls(p, "getCurrentPrivacyNotice") == [] and calls(p, "publishPrivacyNotice") == []
        return {}
    if key == "C07F.PRIV_ORG_PUBLISH":
        mount(p, "privacy", ORG); open_draft(p)
        expect(p.locator(".gov-detail")).not_to_contain_text("Direzione dell’intera organizzazione")
        return {}
    if key == "C07F.AVAIL_401_429":
        out = {}
        for fail, text, enabled in (("401:AUTHENTICATION_REQUIRED", "Sessione scaduta", False), ("429:RATE_LIMITED", "Troppe richieste", True)):
            p.evaluate("()=>{document.querySelector('#app').replaceChildren();document.querySelectorAll('dialog').forEach(d=>d.remove())}")
            mount(p, "availability", {"fail": {"deactivateAvailabilityRule": fail}})
            p.locator(".gov-rule-inventory tbody tr").nth(0).get_by_role("button", name="Disattiva Template ricorrente").click()
            d = p.locator("dialog.gov-availability-deactivate")
            d.get_by_label("Motivo").select_option("SCHEDULE_CHANGED")
            d.get_by_role("button", name="Disattiva regola").click()
            expect(d.locator(".alert")).to_contain_text(text)
            expect(d.locator(".alert")).not_to_contain_text("Esito non confermato")
            button = d.get_by_role("button", name="Disattiva regola")
            expect(button).to_be_enabled() if enabled else expect(button).to_be_disabled()
            out[fail] = d.locator(".alert").inner_text()
        return out
    if key == "C07F.PRACT_401_429":
        out = {}
        for fail, text, enabled in (("401:AUTHENTICATION_REQUIRED", "Sessione scaduta", False), ("429:RATE_LIMITED", "Troppe richieste", True)):
            p.evaluate("()=>{document.querySelector('#app').replaceChildren();document.querySelectorAll('dialog').forEach(d=>d.remove())}")
            mount(p, "practitioners", {"orgWide": True, "fail": {"changeLifecycle": fail}})
            expect(p.locator(".gov-detail")).to_contain_text("Daria Dimostrativa")
            p.locator(".gov-detail").get_by_role("button", name="Disattiva professionista").click()
            d = p.get_by_role("dialog", name="Disattivare Daria Dimostrativa?")
            d.get_by_label("Motivo").select_option("LEFT_ORGANIZATION")
            d.get_by_role("button", name="Disattiva professionista").click()
            expect(d.locator(".alert")).to_contain_text(text)
            expect(d.locator(".alert")).not_to_contain_text("Esito non confermato")
            button = d.get_by_role("button", name="Disattiva professionista")
            expect(button).to_be_enabled() if enabled else expect(button).to_be_disabled()
            out[fail] = d.locator(".alert").inner_text()
        return out
    if key in ("C07F.PRIV_TABLE_REFLOW", "C07F.PRIV_TABLE_REFLOW_LONG"):
        # §9: at every required width the versions table is not cut: it fits its scroll region (normal and 64-character codes),
        # the page never scrolls sideways, the region is a named focusable scroll area and the row action stays reachable.
        long_rows = [{"public_id": "pn1", "version_code": "INFORMATIVA-PRIVACY-PAZIENTI-2026-VERSIONE-CONSOLIDATA-0001", "title": "Informativa " * 12,
                      "body": "Testo", "status": "PUBLISHED", "published_at": "2026-10-01T08:00:00Z", "retired_at": None, "version": 2},
                     {"public_id": "pn2", "version_code": "BOZZA_REVISIONE_LEGALE_E_DPO_SECONDO_SEMESTRE_2026_RC", "title": "Bozza " * 15, "body": "Testo",
                      "status": "DRAFT", "published_at": None, "retired_at": None, "version": 1}]
        out = {}
        for width in (320, 390, 768, 1000, 1024, 1120, 1280, 1440, 1920):
            p.set_viewport_size({"width": width, "height": 900})
            p.evaluate("()=>{document.querySelector('#app').replaceChildren()}")
            mount(p, "privacy", {**ORG, **({"notices": long_rows} if key.endswith("LONG") else {})})
            g = p.evaluate(PRIVACY_TABLE_PROBE)
            out[width] = g
            assert g["docOverflow"] <= 0, (width, g)
            assert g["wrap"]["scroll"] <= g["wrap"]["client"] + 1, (width, g)
            assert g["wrap"]["role"] == "region" and g["wrap"]["tabindex"] == "0" and g["wrap"]["label"], (width, g)
            assert g["buttonReachable"], (width, g)
        return {"widths": {w: [g["wrap"]["client"], g["wrap"]["scroll"]] for w, g in out.items()}}
    raise AssertionError(f"unknown case {key}")


CHANGED = "409:LIFECYCLE_IMPACT_CHANGED"


def five(appointments, encounters, care, nurses, own=0):
    return {"future_appointments": appointments, "open_encounters": encounters, "active_care_relationships": care,
            "nurse_assignments": nurses, "own_participations": own}


def r01_open(p, options, reason="TEMPORARY_SUSPENSION"):
    mount(p, "practitioners", {"orgWide": True, **options})
    expect(p.locator(".gov-detail")).to_contain_text("Daria Dimostrativa")
    p.get_by_role("button", name="Disattiva professionista").click()
    d = p.get_by_role("dialog", name="Disattivare Daria Dimostrativa?")
    d.get_by_label("Motivo").select_option(reason)
    return d


def r01_practitioner(p, key):
    new_confirm = "Conferma con i nuovi dati"
    if key == "R01.PRACT_SITE_PROJECTION":
        # R01-E: the rows of a site carry no registration and no credential number; nothing is shown as missing data.
        base = {"employee_code": "E", "status": "ACTIVE", "staff_status": "ACTIVE",
                "services": [{"name": "Visita", "location": "Sede Uno", "status": "ACTIVE", "valid_from": "2020-01-01T00:00:00+00:00", "valid_until": None},
                             {"name": "Ecografia", "location": "Sede Uno", "status": "ACTIVE", "valid_from": "2031-05-20T08:00:00+00:00", "valid_until": None}],
                "credentials": [{"status": "VALID", "verified": True, "valid_until": "2030-01-01"}],
                "roles": [{"code": "SPECIALIST", "specialty": "Cardiologia", "location": "Sede Uno", "status": "ACTIVE", "valid_until": None}]}
        mount(p, "practitioners", {"siteRows": [
            {**base, "public_id": "s1", "display_name": "Ada Attuale", "membership": "CURRENT", "membership_from": None, "also_at_other_sites": True},
            {**base, "public_id": "s2", "display_name": "Furio Futuro", "membership": "FUTURE", "membership_from": "2030-03-15", "also_at_other_sites": False}]})
        detail = p.locator(".gov-detail")
        expect(detail).to_contain_text("Ada Attuale")
        expect(detail).not_to_contain_text("Iscrizione")
        expect(detail).to_contain_text("Attivo anche in altre sedi")
        services = detail.locator(".gov-enabled-services li")                        # RV-R01-04 F4: a later start is shown
        expect(services.nth(0)).to_have_text("Visita")
        expect(services.nth(1)).to_have_text("Ecografia (dal 20 maggio 2031)")
        rows = p.locator(".gov-practitioner-list tbody tr")
        expect(rows.nth(1)).to_contain_text("Dal 15 marzo 2030")
        expect(rows.nth(0)).not_to_contain_text("Dal ")
        rows.nth(1).get_by_role("button", name="Apri").click()
        expect(detail).to_contain_text("In questa sede dal 15 marzo 2030")
        expect(detail).not_to_contain_text("Attivo anche in altre sedi")
        assert "undefined" not in p.locator("main").inner_text()
        return {}
    if key == "R01.PRACT_STATE_CONFLICT":
        d = r01_open(p, {"failSequence": {"changeLifecycle": ["409:INVALID_STATE_TRANSITION"]}})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("non è più attivo")
        expect(d.get_by_role("button", name="Disattiva professionista")).to_be_disabled()
        assert len(calls(p, "lifecycleImpact")) == len(calls(p, "changeLifecycle")) == 1
        return {}
    if key == "R01.PRACT_LOCK_TIMEOUT":
        # R01 closure Q05: a wait given up by the server changed nothing. The text says so, nothing is sent again by itself and an
        # explicit second click sends the same confirmation (the server compares the counts again).
        d = r01_open(p, {"failSequence": {"changeLifecycle": ["409:LOCK_WAIT_TIMEOUT"]}})
        confirm = d.get_by_role("button", name="Disattiva professionista")
        confirm.click()
        alert = d.locator(".alert")
        expect(alert).to_contain_text("Un’altra operazione stava usando gli stessi dati")
        expect(alert).to_contain_text("questa richiesta non ha modificato nulla")
        expect(alert).not_to_contain_text("non è più attivo")
        expect(alert).not_to_contain_text("Esito non confermato")
        expect(alert).to_be_focused()
        expect(confirm).to_be_enabled()
        p.wait_for_timeout(1500)
        assert len(calls(p, "changeLifecycle")) == 1, "no automatic retry"
        expect(d.get_by_label("Motivo")).to_have_value("TEMPORARY_SUSPENSION")
        confirm.click()
        expect(p.get_by_role("dialog")).to_have_count(0)
        sent = calls(p, "changeLifecycle")
        assert len(sent) == 2 and sent[0] == sent[1], sent
        return {}
    if key == "R01.PRACT_IMPACT_CHANGED":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "impactSequence": [five(3, 1, 2, 1), five(4, 1, 1, 1)]})
        d.get_by_role("button", name="Disattiva professionista").focus()
        p.keyboard.press("Enter")                                                    # keyboard only
        alert = d.locator(".alert")
        expect(alert).to_contain_text("L’impatto è cambiato")
        expect(alert).to_contain_text("non è stato disattivato")
        expect(alert).to_contain_text("Appuntamenti futuri: da 3 a 4")               # more
        expect(alert).to_contain_text("Relazioni di cura attive: da 2 a 1")          # fewer
        expect(alert).not_to_contain_text("Visite aperte")                           # unchanged: not listed as a difference
        expect(alert).to_be_focused()
        items = d.locator(".gov-practitioner-impact li")
        expect(items.nth(0)).to_have_text("Appuntamenti futuri: 4")
        expect(items.nth(2)).to_have_text("Relazioni di cura attive: 1")
        expect(d.get_by_label("Motivo")).to_have_value("TEMPORARY_SUSPENSION")       # the valid reason is kept
        readable_dialog_body(d)
        p.wait_for_timeout(400)
        assert len(calls(p, "changeLifecycle")) == 1                                 # nothing is sent again by itself
        expect(p.locator(".gov-practitioner-outcome")).to_have_text("")              # never announced as done
        assert d.get_by_role("button", name="Disattiva professionista").count() == 0
        button = d.get_by_role("button", name=new_confirm)
        expect(button).to_be_enabled()
        for _ in range(6):                                                           # the new confirmation is reachable by keyboard
            if button.evaluate("b=>b===document.activeElement"):
                break
            p.keyboard.press("Tab")
        expect(button).to_be_focused()
        p.keyboard.press("Enter")
        expect(p.locator(".gov-practitioner-outcome")).to_contain_text("Professionista disattivato.")
        first, second = calls(p, "changeLifecycle")
        assert first[5] == {"reason_code": "TEMPORARY_SUSPENSION", "expected_counts": five(3, 1, 2, 1)}, first
        assert second[5] == {"reason_code": "TEMPORARY_SUSPENSION",
                                                                                "expected_counts": five(4, 1, 1, 1)}, second
        return {}
    if key == "R01.PRACT_IMPACT_CHANGED_TWICE":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED, CHANGED]},
                         "impactSequence": [five(3, 1, 2, 1), five(4, 1, 2, 1), five(4, 0, 2, 0)]})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("Appuntamenti futuri: da 3 a 4")
        d.get_by_role("button", name=new_confirm).click()
        expect(d.locator(".alert")).to_contain_text("Visite aperte di cui è responsabile: da 1 a 0")
        expect(d.locator(".alert")).not_to_contain_text("Appuntamenti futuri")       # compared with what was confirmed last
        assert len(calls(p, "changeLifecycle")) == 2
        d.get_by_role("button", name=new_confirm).click()
        expect(p.locator(".gov-practitioner-outcome")).to_contain_text("Professionista disattivato.")
        assert calls(p, "changeLifecycle")[2][5]["expected_counts"] == five(4, 0, 2, 0)
        return {}
    if key == "R01.PRACT_IMPACT_HIDDEN_COUNT":
        # the fifth count is not a line of the preview; its change is still reported, never as "nothing changed"
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "impactSequence": [five(3, 1, 2, 1), five(3, 1, 2, 1, own=1)]})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("Assegnazioni infermieristiche proprie: da 0 a 1")
        expect(d.locator(".alert")).not_to_contain_text("coincidono")
        expect(d.get_by_role("button", name=new_confirm)).to_be_enabled()
        assert len(calls(p, "changeLifecycle")) == 1
        return {}
    if key == "R01.PRACT_IMPACT_REREAD_FAIL":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED], "lifecycleImpact": [None, "network", "500", None]},
                         "impactSequence": [five(3, 1, 2, 1), None, None, five(5, 1, 2, 1)]})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("non è stato possibile leggere i nuovi dati")
        expect(d.locator(".alert")).to_contain_text("non è stato disattivato")
        expect(d.locator(".alert")).to_be_focused()
        expect(d.get_by_role("button", name=new_confirm)).to_be_disabled()           # old counts can no longer be confirmed
        d.get_by_role("button", name="Rileggi l’impatto").click()
        expect(d.locator(".alert")).to_contain_text("non è stato possibile leggere i nuovi dati")
        d.get_by_role("button", name="Rileggi l’impatto").click()
        expect(d.locator(".alert")).to_contain_text("Appuntamenti futuri: da 3 a 5")
        expect(d.get_by_label("Motivo")).to_have_value("TEMPORARY_SUSPENSION")
        assert len(calls(p, "changeLifecycle")) == 1
        d.get_by_role("button", name=new_confirm).click()
        expect(p.locator(".gov-practitioner-outcome")).to_contain_text("Professionista disattivato.")
        return {}
    if key == "R01.PRACT_IMPACT_NOW_INACTIVE":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "impactStatus": ["ACTIVE", "INACTIVE"]})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("non è più attivo")
        expect(d.get_by_role("button", name=new_confirm)).to_be_disabled()
        assert d.get_by_role("button", name="Rileggi l’impatto").count() == 0
        d.get_by_role("button", name="Indietro").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governancePractitioners').length>=2")   # the list is read again
        return {}
    if key == "R01.PRACT_IMPACT_CLOSED_WHILE_READING":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "delays": {"lifecycleImpact": [0, 500]}})
        d.get_by_role("button", name="Disattiva professionista").click()
        p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='lifecycleImpact').length===2")
        p.keyboard.press("Escape")
        expect(d).to_have_count(0)
        p.wait_for_timeout(700)
        assert len(calls(p, "changeLifecycle")) == 1 and p.get_by_role("dialog").count() == 0
        # RV-R01-05 F5: the operator closed the dialog before reading it: the outcome is said on the page, never as done
        outcome = p.locator(".gov-practitioner-outcome")
        expect(outcome).to_contain_text("non è stato disattivato"); expect(outcome).not_to_contain_text("Professionista disattivato.")
        return {}
    if key == "R01.PRACT_IMPACT_UNCHANGED":
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "impactSequence": [five(3, 1, 2, 1), five(3, 1, 2, 1)]})
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("I dati aggiornati coincidono con quelli già mostrati")
        expect(d.get_by_role("button", name=new_confirm)).to_be_enabled()
        assert len(calls(p, "changeLifecycle")) == 1
        return {}
    if key == "R01.PRACT_OPEN_VISITS_WARNING":                                   # RV-R01-05 F1: what really happens to open visits
        d = r01_open(p, {"failSequence": {"changeLifecycle": [CHANGED]}, "impactSequence": [five(3, 1, 2, 1), five(3, 0, 2, 0)]})
        warning = d.locator(".gov-practitioner-open-visits")
        for words in ("perdono subito l’accesso", "testo non ancora salvato", "nessun altro può chiudere o riassegnare"):
            expect(warning).to_contain_text(words)
        expect(d).not_to_contain_text("vanno gestiti con le rispettive funzioni")
        d.get_by_role("button", name="Disattiva professionista").click()
        expect(d.locator(".alert")).to_contain_text("da 1 a 0"); expect(warning).to_be_hidden()      # follows the new counts
        d.get_by_role("button", name="Indietro").click()
        return {}
    if key.startswith("R01.PRACT_ESCAPE_"):                                      # RV-R01-05 F5: the request in flight is never hidden
        kind, words = {"R01.PRACT_ESCAPE_OK": (None, "Professionista disattivato."), "R01.PRACT_ESCAPE_412": ("412:PRECONDITION_FAILED", "nulla è stato modificato"),
                       "R01.PRACT_ESCAPE_NETWORK": ("network", "Esito non confermato")}[key]
        for force in (False, True):
            d = r01_open(p, {"failSequence": {"changeLifecycle": [kind]}, "delays": {"changeLifecycle": [600], "governancePractitioners": [0, 250, 250]}})
            d.get_by_role("button", name="Disattiva professionista").click()
            p.wait_for_function("()=>window.__calls.some(c=>c[0]==='changeLifecycle')")
            p.keyboard.press("Escape"); expect(d).to_be_visible()
            if force:                                                            # a browser may close it anyway (second Escape)
                p.evaluate("()=>document.querySelector('dialog[open]').close()")
            outcome = p.locator(".gov-practitioner-outcome") if force or kind is None else d.locator(".alert")
            expect(outcome).to_contain_text(words)
            if force or kind is None:
                p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='governancePractitioners').length>=2")
                p.wait_for_timeout(600)                                          # found in real Chrome on r01-rc1: the closing dialog took the focus
                expect(outcome).to_be_focused(); expect(outcome).to_be_in_viewport()     # back to a button that the new list removes
            assert len(calls(p, "changeLifecycle")) == 1
            if d.count():
                d.get_by_role("button", name="Indietro").click()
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
            page.route("**/__manager__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__")
                page.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
                detail = case(page, args.case)
                assert not errors, errors
                result = {"case": args.case, "status": "PASS", **(detail or {})}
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
