"""C09-D/E: the Auditor register and its export. Production modules and CSS in a real Chromium, on a recording fake API with
the shapes of the server. A component gate, not a live-stack E2E claim."""
from hashlib import sha256
from pathlib import Path
import argparse
import json, re, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402

CASES = {}
U = "0000000a-0000-4000-8000-{:012d}"      # a hex letter, so that the case of a typed identifier matters
AS_OF = "2026-12-17T09:30:15+00:00"
FIXTURE = r"""
import { auditorRegistry, auditorExports } from '/js/governance-pages.mjs';
import { notificationsPage } from '/js/workflow-pages.mjs';
export function mountAuditor(view, o) {
  window.__calls = []; window.__holds = 0; window.__saved = []; window.__gates = [];
  const failing = (status, code) => Object.assign(new Error('x'), status === 'network' ? {} : status === 'unreadable' ? { status: 200, bodyUnreadable: true } : { status: Number(status), code });
  const step = async (name) => { const list = o.fail?.[name]; const next = list?.length ? list.shift() : null; if (next) { const [s, c] = String(next).split(':'); throw failing(s, c); } };
  const api = {
    listAuditEvents: async (q) => { window.__calls.push(['list', q]); await step('list'); const size = q.page_size || 25, at = (q.page - 1) * size, rows = o.rows || [];
      return { payload: { items: rows.slice(at, at + size), total: o.total ?? rows.length, links: { next: at + size < rows.length ? 'x' : null }, as_of: o.asOf } }; },
    exportAuditEvents: async (b) => { window.__calls.push(['export', b]); if (o.gate) await new Promise((r) => window.__gates.push(r)); await step('export'); return o.exported; },
    listNotifications: async () => ({ payload: { items: [], total: 0, links: {} } }),
  };
  const create = URL.createObjectURL; URL.createObjectURL = (blob) => { blob.text().then((t) => window.__saved.push(t)); return create.call(URL, blob); };
  const session = { role: { code: 'AUDITOR' }, active_role: { role_code: 'AUDITOR' }, workplace: { organization_name: 'O', location_name: o.orgWide ? null : 'Sede Uno' } };
  const ctx = { api, session, store: { hasCapability: () => true }, signal: new AbortController().signal, holdLeave: (_note, text) => { window.__holds += 1; window.__question = text; return () => { window.__holds -= 1; }; }, };
  document.querySelector('#overlay-root').replaceChildren();
  document.querySelector('#app').replaceChildren((view === 'notifications' ? notificationsPage(ctx) : view === 'exports' ? auditorExports(ctx) : auditorRegistry(ctx)));
}
"""


def case(function):
    CASES[function.__name__.upper()] = function
    return function


def event(n, **over):
    row = {"public_id": U.format(n), "occurred_at": "2026-12-16T23:30:00+00:00", "event_code": "ENCOUNTER_STARTED", "outcome": "SUCCESS",
           "actor_public_id": U.format(900), "active_role_code": "DOCTOR", "target_type": "Encounter", "target_public_id": U.format(500 + n),
           "request_id": U.format(700 + n), "metadata": {}, "schema_version": 1}
    return {**row, **over}


def exported(rows, total=None, digest=None):
    total = len(rows) if total is None else total
    body = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    return {"manifest": {"format": "SALUS_AUDIT_JSON_V1", "created_at": AS_OF, "row_count": len(rows), "limit": 1000, "total_matching": total,
                         "truncated": total > len(rows), "sha256": digest or sha256(body).hexdigest(), "filters": {}}, "items": rows}


def mount(p, view="audit", **options):
    p.evaluate("async([v,o])=>{const {mountAuditor}=await import('/__auditor__.mjs');mountAuditor(v,o)}", [view, {"asOf": AS_OF, **options}])
    expect(p.locator("main h1")).to_be_visible()
    expect(p.locator('main [aria-busy="true"]')).to_have_count(0)


def calls(p, name):
    return [c[1] for c in p.evaluate("()=>window.__calls") if c[0] == name]


def filters(p):
    panel = p.locator(".gov-audit-filters")
    if not panel.evaluate("e=>e.open"):
        panel.locator("summary").click()
    return panel


def results(p):
    return p.get_by_role("region", name="Risultati audit")


def export_dialog(p, reason="VERIFICA_ACCESSI"):
    results(p).get_by_role("button", name="Esporta JSON", exact=True).click()
    dialog = p.get_by_role("dialog", name="Esporta eventi audit")
    dialog.locator("input[name=reason_code]").fill(reason)
    return dialog


def send(dialog):
    dialog.get_by_role("button", name="Esporta JSON", exact=True).click()


@case
def list_rome(p):
    """The browser is in New York: day and time are those of the clinic, like the days of the filters."""
    mount(p, rows=[event(1), event(2, event_code="ROOM_CREATED", target_type="Room"), event(3, event_code="ACCESS_DENIED", outcome="DENIED", target_type="Encounter", active_role_code="NURSE")])
    rows = p.locator("main tbody tr")
    expect(rows.nth(0)).to_contain_text("17/12/2026"); expect(rows.nth(0)).to_contain_text("00:30")
    expect(rows.nth(1)).to_contain_text("Stanza creata"); expect(rows.nth(1)).to_contain_text("Stanza")
    expect(rows.nth(2)).to_contain_text("Accesso negato"); expect(rows.nth(2)).to_contain_text("Infermiere")
    expect(p.locator("main")).to_contain_text("Situazione alle 10:30:15")


@case
def detail(p):
    mount(p, rows=[event(1, event_code="ACCESS_DENIED", outcome="DENIED", metadata={"reason_code": "OUT_OF_SCOPE", "permission_code": "clinical.dossier.read", "future_key": "TESTO IGNOTO"}),
                   event(2, event_code="APPOINTMENT_CANCELLED", target_type="Appointment", metadata={"reason_code": "UNCODED_REASON"}), event(3, request_id="x" * 128)])
    trigger = p.get_by_role("button", name="Dettagli").first; trigger.click()
    d = p.get_by_role("dialog", name="Dettaglio evento di audit")
    expect(d).to_contain_text("17 dicembre 2026"); expect(d).to_contain_text("00:30:00"); expect(d).to_contain_text("ora italiana")
    expect(d).to_contain_text("Risorsa fuori dal perimetro autorizzato")
    technical = d.get_by_role("group", name="Dati tecnici")
    for text in ("ACCESS_DENIED", "clinical.dossier.read", "OUT_OF_SCOPE", U.format(501), U.format(900), U.format(701), U.format(1)):
        expect(technical).to_contain_text(text)
    expect(d).not_to_contain_text("TESTO IGNOTO"); expect(d).not_to_contain_text("future_key"); expect(d).to_contain_text("1 dato non riconosciuto non è mostrato")
    p.keyboard.press("Escape"); expect(d).to_have_count(0); expect(trigger).to_be_focused()
    p.get_by_role("button", name="Dettagli").nth(1).click(); expect(p.get_by_role("dialog")).to_contain_text("Motivo scritto a mano o non riconosciuto: non mostrato")
    p.keyboard.press("Escape"); p.set_viewport_size({"width": 320, "height": 640}); p.get_by_role("button", name="Dettagli").nth(2).click()
    assert p.get_by_role("dialog").evaluate("e=>e.scrollWidth<=e.clientWidth"), "a long identifier wraps"


@case
def filters_combined(p):
    mount(p, rows=[event(1)]); panel = filters(p)
    panel.get_by_label("Dal", exact=True).fill("2026-03-29"); panel.get_by_label("Al", exact=True).fill("2026-03-29")
    panel.get_by_label("Evento", exact=True).select_option("ACCESS_DENIED"); panel.get_by_label("Esito", exact=True).select_option("DENIED")
    panel.get_by_label("Ruolo", exact=True).select_option("NURSE"); panel.get_by_label("Tipo di risorsa", exact=True).select_option("Encounter")
    panel.get_by_label("Identificativo risorsa", exact=True).fill(f"  {U.format(5).upper()} "); panel.get_by_role("button", name="Filtra").click()
    expect(panel.locator("summary")).to_contain_text("Tipo di risorsa: Accesso clinico")
    assert calls(p, "list")[-1] == {"occurred_from": "2026-03-28T23:00:00.000Z", "occurred_to": "2026-03-29T22:00:00.000Z", "event_code": "ACCESS_DENIED", "outcome": "DENIED",
                                    "active_role_code": "NURSE", "target_type": "Encounter", "target_public_id": U.format(5), "page": 1, "page_size": 10}
    filters(p).get_by_role("button", name="Azzera filtri").click(); expect(panel.locator("summary")).to_contain_text("Nessun filtro attivo")
    assert calls(p, "list")[-1] == {"page": 1, "page_size": 10}


@case
def filters_reachable(p):
    """Only what the perimeter can return is offered: never a filter that is empty by construction."""
    values = "s=>[...s.querySelectorAll('option')].map(o=>o.value).filter(Boolean)"
    mount(p, rows=[event(1)]); site = filters(p).get_by_label("Evento", exact=True).evaluate(values); kinds = filters(p).get_by_label("Tipo di risorsa", exact=True).evaluate(values)
    assert {"ACCESS_DENIED", "ENCOUNTER_STARTED", "REPORT_FINALIZED", "ASSERTION_VERIFIED", "APPOINTMENT_CANCELLED", "CARE_RELATIONSHIP_REVOKED", "ROOM_CREATED"} <= set(site)
    assert not {"LOGIN_SUCCESS", "AUDIT_QUERY", "AUDIT_EXPORT_CREATED", "USER_ROLE_ASSIGNED", "PATIENT_CREATED", "DOCUMENT_UPLOADED"} & set(site), site
    assert "Patient" not in kinds and {"Encounter", "Report", "Room"} <= set(kinds)
    assert len(site) == len(set(site))
    mount(p, rows=[event(1)], orgWide=True); wide = filters(p).get_by_label("Evento", exact=True).evaluate(values)
    assert {"PATIENT_CREATED", "DOCUMENT_UPLOADED", "PRIVACY_NOTICE_PUBLISHED", *site} <= set(wide) and "LOGIN_SUCCESS" not in wide
    assert "Patient" in filters(p).get_by_label("Tipo di risorsa", exact=True).evaluate(values)


@case
def invalid_range(p):
    mount(p, rows=[event(1)]); panel = filters(p); end = panel.get_by_label("Al", exact=True)
    panel.get_by_label("Dal", exact=True).fill("2026-12-10"); end.fill("2026-12-09"); panel.get_by_role("button", name="Filtra").click()
    expect(end).to_be_focused(); expect(end).to_have_attribute("aria-invalid", "true"); expect(end).to_have_accessible_description(re.compile("precede la data iniziale"))
    assert len(calls(p, "list")) == 1
    end.fill("2026-12-10"); panel.get_by_role("button", name="Filtra").click(); expect(end).not_to_have_attribute("aria-invalid", "true"); assert len(calls(p, "list")) == 2
    ident = filters(p).get_by_label("Identificativo risorsa", exact=True); ident.fill("Rossi"); panel.get_by_role("button", name="Filtra").click()
    expect(ident).to_be_focused(); expect(ident).to_have_attribute("aria-invalid", "true"); assert len(calls(p, "list")) == 2, "a name is never sent"


@case
def paging(p):
    mount(p, rows=[event(n) for n in range(1, 25)]); following = p.get_by_role("button", name="Pagina successiva")
    following.focus(); p.keyboard.press("Enter"); expect(p.locator(".gov-page-current")).to_have_text("2"); expect(following).to_be_focused()
    assert calls(p, "list")[-1] == {"page": 2, "page_size": 10, "occurred_to": AS_OF}, calls(p, "list")[-1]
    p.keyboard.press("Enter"); expect(p.locator(".gov-page-current")).to_have_text("3"); expect(p.locator(".gov-page-current")).to_be_focused(); expect(following).to_be_disabled()
    p.get_by_role("button", name="Pagina precedente").click(); expect(p.locator(".gov-page-current")).to_have_text("2")
    expect(results(p).get_by_text("24 eventi trovati", exact=True)).to_be_visible()
    p.get_by_role("button", name="Aggiorna", exact=True).click(); expect(p.locator(".gov-page-current")).to_have_text("1")
    assert calls(p, "list")[-1] == {"page": 1, "page_size": 10}, "a refresh reads the register as it is now"
    following.click(); expect(p.locator(".gov-page-current")).to_have_text("2")
    assert calls(p, "list")[-1].get("occurred_to") == AS_OF
    p.get_by_label("Per pagina", exact=True).select_option("25"); expect(p.locator(".gov-page-current")).to_have_text("1")
    assert calls(p, "list")[-1] == {"page": 1, "page_size": 25}, "a new page size reads the register as it is now"


@case
def paging_keeps_the_filter(p):
    """The instant of the reading never widens the period chosen by the reader."""
    mount(p, rows=[event(n) for n in range(1, 25)]); panel = filters(p); panel.get_by_label("Al", exact=True).fill("2026-12-10"); panel.get_by_role("button", name="Filtra").click()
    p.get_by_role("button", name="Pagina successiva").click(); expect(p.locator(".gov-page-current")).to_have_text("2")
    assert calls(p, "list")[-1]["occurred_to"] == "2026-12-10T23:00:00.000Z"


@case
def empty(p):
    mount(p, rows=[]); expect(p.get_by_text("Nessun evento", exact=True)).to_be_visible(); expect(p.locator("main")).to_contain_text("Nel tuo perimetro non risultano eventi")
    panel = filters(p); panel.get_by_label("Esito", exact=True).select_option("DENIED"); panel.get_by_role("button", name="Filtra").click()
    expect(p.locator("main")).to_contain_text("Nessun elemento corrisponde ai filtri applicati"); expect(p.locator(".gov-audit-context")).to_contain_text("sede non è dimostrabile")


@case
def list_error(p):
    mount(p, rows=[event(1)], fail={"list": ["503"]}); expect(results(p).get_by_role("button", name="Esporta JSON")).to_be_disabled()
    p.get_by_role("button", name="Riprova").click(); expect(results(p).get_by_text("1 evento trovato", exact=True)).to_be_visible(); assert len(calls(p, "list")) == 2


@case
def export_sending(p):
    """RV9-3: while the request is travelling nothing closes the dialog, and nothing sends a second one."""
    mount(p, "exports", rows=[event(1)], exported=exported([event(1)]), gate=True); d = export_dialog(p)
    d.get_by_role("button", name="Esporta JSON", exact=True).evaluate("b=>{b.click();b.click()}"); p.wait_for_function("()=>window.__gates.length===1")
    for name in ("Annulla", "Chiudi finestra"):
        expect(d.get_by_role("button", name=name)).to_be_disabled()
    p.keyboard.press("Escape"); p.keyboard.press("Escape"); p.locator("input[name=reason_code]").evaluate("i=>i.form.requestSubmit()")
    expect(d).to_be_visible(); assert p.evaluate("()=>window.__holds") == 1 and len(calls(p, "export")) == 1
    question = p.evaluate("()=>window.__question"); assert "file non sarà salvato" in question and "storico" not in question, question
    p.evaluate("()=>window.__gates[0]()"); expect(d).to_have_count(0); assert p.evaluate("()=>window.__holds") == 0
    expect(results(p).get_by_role("button", name="Esporta JSON", exact=True)).to_be_focused()


@case
def export_done(p):
    rows = [event(1), event(2, metadata={"reason_code": "QA"})]
    mount(p, rows=rows, exported=exported(rows)); panel = filters(p); panel.get_by_label("Esito", exact=True).select_option("SUCCESS"); panel.get_by_role("button", name="Filtra").click()
    expect(results(p).get_by_text("2 eventi trovati", exact=True)).to_be_visible(); d = export_dialog(p); expect(d).to_contain_text("Esito: Successo")
    with p.expect_download() as download:
        send(d)
    assert re.fullmatch(r"salus-audit-2026-12-17-103015\.json", download.value.suggested_filename)
    assert json.loads(Path(download.value.path()).read_bytes()) == exported(rows); assert calls(p, "export") == [{"outcome": "SUCCESS", "reason_code": "VERIFICA_ACCESSI"}]
    said = p.locator(".gov-audit-export-outcome"); expect(said).to_contain_text("2 eventi"); expect(said).to_contain_text("controlla i download"); expect(said).to_contain_text("corrisponde"); expect(said).to_have_attribute("role", "status")
    expect(said).not_to_contain_text(re.compile("autentic|certific|non ripudi", re.I))


@case
def export_limit(p):
    rows = [event(n) for n in range(1, 6)]
    mount(p, rows=rows, total=1204, exported=exported(rows, total=1204)); d = export_dialog(p)
    expect(d).to_contain_text("solo i 1.000 eventi più recenti"); send(d); said = p.locator(".gov-audit-export-outcome")
    expect(said).to_contain_text("5 eventi più recenti su 1.204"); expect(said).to_contain_text("incompleta")


@case
def export_mismatch(p):
    mount(p, rows=[event(1)], exported=exported([event(1)], digest="0" * 64)); d = export_dialog(p); send(d)
    expect(d.get_by_role("alert")).to_contain_text("non corrispondono al loro manifesto"); expect(d.get_by_role("alert")).to_be_focused(); assert p.evaluate("()=>window.__saved") == []


@case
def export_outcomes(p):
    for failure, text, closed in [("network", "Esito non confermato", True), ("503", "Esito non confermato", True), ("unreadable", "risposta non è leggibile", True), ("401", "Sessione scaduta", True),
                                  ("429", "Troppe richieste", False), ("422", "non accettati", False), ("403", "non autorizzata", True), ("404", "Richiesta rifiutata", True), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", False)]:
        mount(p, rows=[event(1)], fail={"export": [failure]}, exported=exported([event(1)])); d = export_dialog(p); send(d); alert = d.get_by_role("alert")
        expect(alert).to_contain_text(text); expect(alert).to_be_focused(); submit = d.get_by_role("button", name="Esporta JSON", exact=True)
        (expect(submit).to_be_disabled if closed else expect(submit).to_be_enabled)(); assert len(calls(p, "export")) == 1, "never sent again by itself"
        expect(d.locator("input[name=reason_code]")).to_have_value("VERIFICA_ACCESSI"); assert p.evaluate("()=>[window.__holds,window.__saved.length]") == [0, 0]
        if failure in ("network", "503", "unreadable"):
            expect(alert).to_contain_text("registrata")
        d.get_by_role("button", name="Chiudi" if closed else "Annulla", exact=True).click(); expect(d).to_have_count(0)


@case
def export_received_not_saved(p):
    """The answer arrived, so the export is recorded: a later failure of the browser is never told as "the file did not arrive"."""
    mount(p, rows=[event(1)], exported=exported([event(1)])); p.evaluate("()=>{URL.createObjectURL=()=>{throw Error('x')}}"); d = export_dialog(p); send(d)
    alert = d.get_by_role("alert"); expect(alert).to_contain_text("è stata registrata"); expect(alert).to_contain_text("nessun file è stato salvato"); expect(alert).not_to_contain_text("Esito non confermato")
    expect(d.get_by_role("button", name="Esporta JSON", exact=True)).to_be_disabled()


@case
def export_differs_from_the_list(p):
    """The register grew, or a filter was typed and not applied: the reader is told what the file holds."""
    mount(p, rows=[event(1)], exported=exported([event(1), event(2)])); filters(p).get_by_label("Esito", exact=True).select_option("DENIED"); d = export_dialog(p)
    expect(d).to_contain_text("filtri modificati ma non applicati"); send(d); said = p.locator(".gov-audit-export-outcome"); expect(said).to_contain_text("La consultazione ne mostrava 1")
    filters(p).get_by_role("button", name="Filtra").click(); expect(said).to_have_text(""); d = export_dialog(p); expect(d).not_to_contain_text("non applicati")


@case
def keyboard_and_names(p):
    """A size chosen with the arrows keeps the focus on the choice; each "Dettagli" says of which event; the status exists before its text."""
    mount(p, rows=[event(n) for n in range(1, 30)]); size = p.get_by_label("Per pagina", exact=True).last; size.focus(); size.select_option("25")
    expect(p.locator("main tbody tr")).to_have_count(25); expect(p.get_by_label("Per pagina", exact=True).last).to_be_focused()
    expect(p.get_by_role("button", name="Dettagli", exact=True).first).to_have_accessible_description(re.compile("17/12/2026.*Accesso clinico avviato"))
    assert p.locator(".gov-audit-export-outcome").evaluate("e=>getComputedStyle(e).display") != "none"
    panel = filters(p); panel.get_by_label("Dal", exact=True).fill("2026-12-10"); panel.get_by_label("Request ID", exact=True).fill(U.format(7).upper().replace("8000", "8ABC")); panel.get_by_role("button", name="Filtra").click()
    expect(panel.locator("summary")).to_contain_text("Dal: 10/12/2026"); assert calls(p, "list")[-1]["request_id"] == U.format(7).replace("8000", "8abc")
    expect(filters(p).get_by_label("Request ID", exact=True)).to_have_accessible_description(re.compile("completo"))


@case
def stale_focus_intent(p):
    """"Next" followed at once by "Refresh": the focus belongs to the last command."""
    mount(p, rows=[event(n) for n in range(1, 25)]); p.evaluate("()=>{document.querySelector('button[aria-label=\"Pagina successiva\"]').click();[...document.querySelectorAll('main button')].find(b=>b.textContent==='Aggiorna').click()}")
    expect(p.locator(".gov-page-current")).to_have_text("1"); expect(p.get_by_role("heading", name="Risultati audit")).to_be_focused()


@case
def export_reason(p):
    mount(p, rows=[event(1)], exported=exported([event(1)])); d = export_dialog(p, ""); send(d); field = d.locator("input[name=reason_code]")
    assert not calls(p, "export") and field.evaluate("e=>e.validity.valueMissing")
    field.fill("codice non valido"); send(d); assert not calls(p, "export") and field.evaluate("e=>e.validity.patternMismatch")


@case
def export_after_leaving(p):
    """The page is gone: the late answer neither saves a file nor speaks on another page."""
    mount(p, rows=[event(1)], exported=exported([event(1)]), gate=True); send(export_dialog(p)); p.wait_for_function("()=>window.__gates.length===1")
    p.evaluate("()=>{document.querySelector('#app').replaceChildren();document.querySelector('#overlay-root').replaceChildren();window.__gates[0]()}"); p.wait_for_timeout(200)
    assert p.evaluate("()=>[window.__saved.length,window.__holds]") == [0, 0]


@case
def notifications(p):
    mount(p, "notifications"); expect(p.locator("main")).to_contain_text("Per il ruolo Auditor non sono previste notifiche automatiche")


@case
def reflow(p):
    rows = [event(n, request_id="R" * 128, active_role_code="HEALTH_MANAGER", event_code="PATIENT_ACCOUNT_LINK_RELINK_ISSUED") for n in range(1, 13)]
    for width in (320, 360, 390, 412, 768, 1024, 1120, 1280, 1440, 1920):
        p.set_viewport_size({"width": width, "height": 600}); mount(p, "exports", rows=rows); filters(p)
        assert p.evaluate("document.documentElement.scrollWidth") <= width, width
        p.get_by_role("button", name="Dettagli").last.scroll_into_view_if_needed(); d = export_dialog(p)
        assert d.evaluate("e=>e.scrollWidth<=e.clientWidth&&e.getBoundingClientRect().right<=innerWidth"), width
        button = d.get_by_role("button", name="Esporta JSON", exact=True); button.scroll_into_view_if_needed(); expect(button).to_be_in_viewport(); p.keyboard.press("Escape"); expect(d).to_have_count(0)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True, choices=list(CASES)); parser.add_argument("--evidence"); args = parser.parse_args()
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_context(viewport={"width": 1440, "height": 900}, locale="it-IT", timezone_id="America/New_York", accept_downloads=True).new_page()
            page.set_default_timeout(4000); errors = []; page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/__auditor__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__"); CASES[args.case](page); assert not errors, errors
                result["status"] = "PASS"
            except Exception:
                failed = traceback.format_exc()
            finally:
                if args.evidence:
                    page.screenshot(path=str(Path(args.evidence) / f"aud_{args.case}.png"), full_page=True, animations="disabled")
                browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed:
        sys.stderr.write(failed)
    print(json.dumps(result, ensure_ascii=False)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
