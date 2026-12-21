"""C10.2.1 component contracts: production modules in a real Chromium, the server answers are simulated in the page (no backend,
no database). They prove what the page sends (method, path, X-Salus-Background, If-Match) and what it shows; the database effects
of the same paths are proven on the sandbox lanes (browser_c1021_patient.py modes session/matrix18/staff, browser_c1021_reception.py).

Cases: E01_* (EXT-C102-01, automatic reads carry the background marker), F3_* (late answers), E03_* (EXT-C102-03, Patient
coherence), E02_* (EXT-C102-02, Reception commands without a key). `--mutant` serves a production module with one change; the
Node wrapper requires the targeted case to FAIL under it."""
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
import argparse
import json, re, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_f44_f45_contracts as base  # noqa: E402

# mutant -> (served file, text in the production module, replacement). The anchors are unique (asserted by the server).
base.MUTANTS.update({
    "M1021-TIMER": ("js/workflow-pages.mjs", "automaticReads += 1; refreshControls({ background: true })", "automaticReads += 1; refreshControls({ background: false })"),
    "M1021-RETURN": ("js/workflow-pages.mjs", "lastReturnRead = at; refreshControls({ background: true })", "lastReturnRead = at; refreshControls({ background: false })"),
    "M1021-STALE": ("js/workflow-pages.mjs", "const stale = changedSince(loaded, fresh, freshEtag) && (!own || changedSince(own, fresh, freshEtag));", "const stale = false;"),
    "M1021-SETTLED": ("js/workflow-pages.mjs", "if (settledNow || running) return;", "if (running) return;"),
    # C10.2.1 review R1021-08: the guards that a disabled button alone cannot prove
    # C11 P1/P2/P3: the Patient commands run in the change sheet; its guard is the one the button state alone cannot prove
    "M1021-SLOTGUARD": ("js/patient-change-sheet.mjs", "try { if (isSuspended()) throw suspendedError(isSuspended()); await command(); }", "try { if (false) throw suspendedError(isSuspended()); await command(); }"),
    "M1021-VERIFYLOCK": ("js/reception-pages.mjs", "if (verifyLock) { verifyLock.focus(); return; }", "if (false) { verifyLock.focus(); return; }"),
    "M1021-INFLIGHT": ("js/reception-pages.mjs", "if (inFlight) return;", "if (false) return;"),
    "M1021-SETTLEPANEL": ("js/workflow-pages.mjs", "reschedule.setSuspended(VERIFY_FIRST_TEXT);", "void VERIFY_FIRST_TEXT;"),
    "M1021-HOMONYMRESET": ("js/reception-pages.mjs", "homonymsAccepted = false;   // review R1021-01", "void 0;   // review R1021-01"),
    "M1021-VERIFYFOCUS": ("js/reception-pages.mjs", "setBusy(verify, false); if (!document.activeElement || document.activeElement === document.body) verify.focus();", "setBusy(verify, false);"),
})

STALE = "L’appuntamento è stato aggiornato. Ricarica i dettagli prima di continuare."
STARTED = "L’orario previsto per la visita è stato raggiunto. Contatta la segreteria del centro."
CLOSED = "Mancano meno di 24 ore alla visita"
UNCONFIRMED = "Esito non confermato. Verifica lo stato aggiornato prima di ripetere l’operazione."

SETUP = r"""async () => {
  const { createApiClient } = await import('/js/api-client.mjs');
  const { createSchedulingController } = await import('/js/scheduling-appointments.mjs');
  const pages = await import('/js/workflow-pages.mjs');
  window.__log = []; window.__pending = []; window.__unauth = [];
  const make = (s) => new Response(s.status === 204 ? null : (s.rawBody ?? JSON.stringify(s.body ?? {})),
    { status: s.status ?? 200, headers: { 'Content-Type': 'application/json', ...(s.etag ? { ETag: s.etag } : {}) } });
  window.__fetch = (path, options = {}) => {
    const headers = options.headers || {};
    const entry = { path, method: options.method || 'GET', bg: headers['X-Salus-Background'] ?? null, ifMatch: headers['If-Match'] ?? null };
    window.__log.push(entry);
    const spec = window.__answer(entry, options);
    if (spec.defer) return new Promise((resolve) => window.__pending.push({ entry, resolve: (s) => resolve(make(s)) }));
    return Promise.resolve(make(spec));
  };
  window.__resolve = (index, spec) => { const item = window.__pending.splice(index, 1)[0]; item.resolve(spec); };
  window.__mount = (id) => {
    const route = new AbortController();
    const api = createApiClient({ fetchImpl: window.__fetch, getCsrfToken: () => 'csrf', onUnauthorized: (code) => window.__unauth.push(code ?? null) }).forRoute(route.signal);
    const scheduling = createSchedulingController({ api, assignRoom: true });
    document.querySelector('#app').replaceChildren(pages.patientAppointment({ id, scheduling, api, store: { hasCapability: () => true }, signal: route.signal }));
    return route;
  };
  // C10.2.1 review R1021-03: the Reception visit page on the same simulated answers (one synthetic active patient)
  window.__mountReception = (id) => {
    const api = createApiClient({ fetchImpl: window.__fetch, getCsrfToken: () => 'csrf', onUnauthorized: (code) => window.__unauth.push(code ?? null) });
    const scheduling = createSchedulingController({ api, assignRoom: true });
    const reception = { loadPatient: async () => ({ public_id: 'p1', first_name: 'Alba', last_name: 'Prova', date_of_birth: '1990-01-02', status: 'ACTIVE' }) };
    document.querySelector('#app').replaceChildren(pages.receptionAppointment({ id, reception, scheduling, api, store: { hasCapability: () => true } }));
  };
  window.__visible = () => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
  };
}"""

# One synthetic Patient visit. The window is evaluated on the "server" instant T0; closes_at - evaluated_at decides the timer.
STATE = r"""(o) => {
  const T0 = Date.parse(o.now);
  const iso = (ms) => new Date(ms).toISOString();
  const row = (id, extra = {}) => ({ public_id: id, status: 'BOOKED', starts_at: iso(T0 + o.startsInMs), ends_at: iso(T0 + o.startsInMs + 1800000),
    service_name: 'Visita QA', service_public_id: 'svc', location_public_id: 'loc', practitioner_public_id: 'pr1',
    price_amount: '50.00', price_currency: 'EUR', duration_minutes: 30, version: 1,
    patient_change_window: { open: o.open, closes_at: iso(T0 + o.startsInMs - 86400000), evaluated_at: iso(T0) }, ...extra });
  window.__iso = iso; window.__T0 = T0; window.__row = row;
  // re-read answers: an open window far away (no further timer) and a window closed one second after T0
  window.__openFar = () => ({ ...window.__state.rows.A, patient_change_window: { open: true, closes_at: iso(T0 + 30 * 86400000), evaluated_at: iso(T0) } });
  window.__closed = () => ({ ...window.__state.rows.A, patient_change_window: { open: false, closes_at: iso(T0), evaluated_at: iso(T0 + 1000) } });
  window.__state = { rows: { A: row('A'), B: row('B') }, next: [], post: null,
    slots: [{ slot_id: 's1', starts_at: iso(T0 + 10 * 86400000), ends_at: iso(T0 + 10 * 86400000 + 1800000), practitioner_public_id: 'pr1', location_public_id: 'loc', healthcare_service_public_id: 'svc', room_public_id: 'r1' }] };
  window.__answer = (e) => {
    const S = window.__state;
    const list = (items) => ({ body: { items, page: 1, page_size: 100, total: items.length } });
    if (e.path.startsWith('/api/v2/services')) return list([{ public_id: 'svc', name: 'Visita QA', price_amount: '50.00', price_currency: 'EUR' }]);
    if (e.path.startsWith('/api/v2/locations')) return list([{ public_id: 'loc', name: 'Sede QA', address: 'Via QA 1' }]);
    if (e.path.startsWith('/api/v2/practitioners')) return list([{ public_id: 'pr1', first_name: 'Ada', last_name: 'Medico', specialty: 'QA' }]);
    if (e.path.startsWith('/api/v2/rooms')) return list([]);
    // C11 P1/P2/P3: the change sheet reads the days with free times and the first free time before the slots
    if (e.path.startsWith('/api/v2/availability/days')) return { body: { days: S.slots.map((s) => s.starts_at.slice(0, 10)) } };
    if (e.path.startsWith('/api/v2/availability/first')) return { body: { data: S.slots[0] ?? null } };
    if (e.path.startsWith('/api/v2/availability')) return S.holdSlots ? { defer: true } : { body: { items: S.slots } };
    const m = e.path.match(/^\/api\/v2\/appointments\/([^/?]+)(\/[a-z-]+)?/);
    if (m && e.method === 'GET' && !m[2]) {
      if (S.next.length) return S.next.shift();
      const current = S.rows[m[1]]; return { body: { data: current }, etag: `"${current.version}"` };
    }
    if (m && e.method === 'POST') return S.post ? S.post(e) : { status: 500, body: {} };
    return { status: 404, body: { code: 'NOT_FOUND' } };
  };
}"""

DAY = 86400000
# the calendar of the change sheet starts today (Rome): the fixtures follow the real day of the run
NOW = datetime.now(UTC).replace(microsecond=0)
FILL = (NOW + timedelta(days=10)).date().isoformat()


def gets(p, public_id="A"):
    return p.evaluate("(id)=>window.__log.filter(e=>e.method==='GET'&&e.path==='/api/v2/appointments/'+id)", public_id)


def posts(p):
    return p.evaluate("()=>window.__log.filter(e=>e.method==='POST')")


def open_detail(p, *, open_=True, starts_in=3 * DAY, now=None, public_id="A"):
    now = now or NOW.isoformat().replace("+00:00", "Z")
    p.evaluate(SETUP)
    p.evaluate(STATE, {"now": now, "open": open_, "startsInMs": starts_in})
    p.evaluate("(id)=>{window.__route=window.__mount(id)}", public_id)
    expect(p.locator(".patient-appointment-detail")).to_be_visible()


def actions(p):
    return p.locator(".patient-appointment-detail__actions")


def button(p, name):
    return p.get_by_role("button", name=name, exact=True)


def wait_gets(p, count, public_id="A"):
    p.wait_for_function("([n,id])=>window.__log.filter(e=>e.method==='GET'&&e.path==='/api/v2/appointments/'+id).length>=n", arg=[count, public_id], timeout=6000)


# --- EXT-C102-01 -------------------------------------------------------------------------------------------------------------
def e01_marker(p):
    """first load: normal GET; timer re-read and tab-return re-read: X-Salus-Background: 1; «Aggiorna»: normal GET."""
    # the window closes 0.5 s after the evaluation: the single timer re-reads 1.5 s after the first load
    open_detail(p, starts_in=DAY + 500)
    p.evaluate("()=>window.__state.next.push({body:{data:window.__openFar()},etag:'\"1\"'})")
    wait_gets(p, 2)
    p.evaluate("()=>window.__state.next.push({body:{data:{...window.__openFar(),patient_change_window:undefined}},etag:'\"1\"'})")
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 3)
    expect(button(p, "Aggiorna")).to_be_visible()
    button(p, "Aggiorna").click()
    wait_gets(p, 4)
    marks = [e["bg"] for e in gets(p)]
    assert marks == [None, "1", "1", None], marks
    assert not posts(p)


def e01_unauthorized(p):
    """an automatic read refused with 401 goes to the central session handling once; nothing is sent, nothing re-read in a loop."""
    open_detail(p, starts_in=DAY + 500)
    p.evaluate("()=>window.__state.next.push({status:401,body:{code:'SESSION_EXPIRED'}})")
    wait_gets(p, 2)
    p.wait_for_timeout(2500)
    assert p.evaluate("()=>window.__unauth") == ["SESSION_EXPIRED"], p.evaluate("()=>window.__unauth")
    assert [e["bg"] for e in gets(p)] == [None, "1"]
    assert not posts(p)


# --- F3: late answers --------------------------------------------------------------------------------------------------------
def f3_navigate(p):
    """an automatic read of visit A still pending when the user moves to visit B never changes B (nor the detached A)."""
    open_detail(p, starts_in=DAY + 500)
    p.evaluate("()=>window.__state.next.push({defer:true})")
    wait_gets(p, 2)
    p.evaluate("()=>{window.__route.abort();window.__route=window.__mount('B')}")
    expect(p.locator(".patient-appointment-detail")).to_be_visible()
    expect(button(p, "Annulla appuntamento")).to_be_visible()
    before = actions(p).inner_html()
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__closed()},etag:'\"1\"'})")
    p.wait_for_timeout(500)
    assert actions(p).inner_html() == before
    expect(p.get_by_role("note")).to_have_count(0)
    assert not posts(p)


def f3_inverted(p):
    """timer read (closed) and tab-return read (open) answered in reverse order: the latest read decides."""
    open_detail(p, starts_in=DAY + 500)
    p.evaluate("()=>{window.__state.next.push({defer:true},{defer:true})}")
    wait_gets(p, 2)
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 3)
    p.evaluate("()=>window.__resolve(1,{body:{data:window.__openFar()},etag:'\"1\"'})")
    expect(button(p, "Annulla appuntamento")).to_be_visible()
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__closed()},etag:'\"1\"'})")
    p.wait_for_timeout(500)
    expect(button(p, "Annulla appuntamento")).to_be_visible()
    expect(p.get_by_role("note").filter(has_text=CLOSED)).to_have_count(0)
    assert [e["bg"] for e in gets(p)] == [None, "1", "1"]
    assert not posts(p)


def f3_overlap(p):
    """the timer and a tab return in the same moment: two marked reads, one coherent drawing, no command."""
    open_detail(p, starts_in=DAY + 500)
    p.evaluate("()=>window.__state.next.push({defer:true},{defer:true})")
    wait_gets(p, 2)
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 3)
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__closed()},etag:'\"1\"'})")
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__closed()},etag:'\"1\"'})")
    expect(p.get_by_role("note").filter(has_text=CLOSED)).to_have_count(1)
    expect(button(p, "Annulla appuntamento")).to_have_count(0)
    assert [e["bg"] for e in gets(p)] == [None, "1", "1"]
    assert not posts(p)


# --- EXT-C102-03 -------------------------------------------------------------------------------------------------------------
# C11 P1/P2/P3: «Sposta» and «Annulla» open the change sheet (patient-change-sheet.mjs), a modal dialog: the page behind it is
# inert, so its action area is checked by CSS class, and the sheet's own suspension notice offers the page's way out
# («Ricarica i dettagli», «Aggiorna»). The kept value of the old panel (#reschedule-date) is the chosen day of the sheet.
def sheet(p):
    return p.locator("dialog.bottom-sheet[open]")


def day_label(p, day=None):
    return p.evaluate("(d)=>import('/js/patient-change-sheet.mjs').then(m=>m.sheetDayLabel(d))", day or FILL)


def page_button(p, css):
    return actions(p).locator(css)


def fill_panel(p):
    """«Sposta» → the sheet → the day FILL in the calendar → its free times (step 2)."""
    button(p, "Sposta appuntamento").click()
    expect(sheet(p)).to_be_visible()
    day = sheet(p).locator(f'.inline-calendar__day[data-date="{FILL}"]')
    for _ in range(3):
        if day.count(): break
        sheet(p).get_by_role("button", name="Mese successivo").click()
    expect(day).to_be_enabled()
    day.click()
    expect(sheet(p).locator(".slot-picker__row")).to_have_count(1)
    expect(sheet(p).locator(".change-sheet__subtitle")).to_contain_text(day_label(p))


def kept_day(p):
    expect(sheet(p).locator(".change-sheet__subtitle")).to_contain_text(day_label(p))


def times_suspended(p):
    """the list of times and «Continua» are disabled; a scripted click on a time changes nothing and advances nothing."""
    expect(sheet(p).get_by_role("listbox")).to_have_attribute("aria-disabled", "true")
    expect(sheet(p).get_by_role("button", name=re.compile(r"^Continua"))).to_be_disabled()
    before = p.evaluate("()=>[...document.querySelectorAll('.slot-picker__row')].map(r=>r.getAttribute('aria-selected')).join()")
    p.evaluate("()=>document.querySelectorAll('.slot-picker__row').forEach(r=>r.click())")
    p.wait_for_timeout(200)
    assert p.evaluate("()=>[...document.querySelectorAll('.slot-picker__row')].map(r=>r.getAttribute('aria-selected')).join()") == before
    expect(sheet(p).get_by_role("button", name="Conferma spostamento")).to_have_count(0)


def staff_change(p, extra):
    p.evaluate("(x)=>{const S=window.__state;S.rows.A={...S.rows.A,...x,version:2}}", extra)


def e03_stale_panel(p):
    """a staff reschedule while the sheet is on its times: the notice, suspended commands, kept day; reload makes it coherent."""
    open_detail(p)
    fill_panel(p)
    new_start = p.evaluate("()=>window.__iso(window.__T0+5*%d)" % DAY)
    staff_change(p, {"starts_at": new_start})
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 2)
    expect(sheet(p).get_by_text(STALE).first).to_be_visible()
    expect(page_button(p, ".visit-detail__cancel")).to_have_count(0)
    expect(page_button(p, ".visit-detail__move")).to_have_count(0)
    times_suspended(p)
    kept_day(p)
    sheet(p).get_by_role("button", name="Ricarica i dettagli").click()
    wait_gets(p, 3)
    assert [e["bg"] for e in gets(p)] == [None, "1", None]
    expect(p.get_by_text(STALE)).to_have_count(0)
    # review R1021-04: the reload never leaves the focus on <body>; the sheet comes back on the new reading with its title focused
    expect(sheet(p).locator(".bottom-sheet__title")).to_be_focused()
    expect(p.locator(".patient-appointment-detail")).to_contain_text(p.evaluate("(v)=>new Intl.DateTimeFormat('it-IT',{day:'numeric',month:'long',timeZone:'Europe/Rome'}).format(new Date(v))", new_start))
    kept_day(p)
    expect(sheet(p).get_by_role("listbox")).not_to_have_attribute("aria-disabled", "true")
    sheet(p).get_by_role("button", name="Chiudi").click()
    expect(sheet(p)).to_have_count(0)
    p.evaluate("()=>{window.__state.post=(e)=>({status:200,body:{data:{...window.__state.rows.A,status:'CANCELLED',version:3}},etag:'\"3\"'})}")
    button(p, "Annulla appuntamento").click()
    sheet(p).get_by_role("button", name="Sì, annulla la visita").click()
    p.wait_for_function("()=>window.__log.some(e=>e.method==='POST')")
    sent = posts(p)
    assert len(sent) == 1 and sent[0]["ifMatch"] == '"2"', sent


def e03_stale_dialog(p):
    """a staff cancellation while the Patient's cancel sheet is open: Confirm sends nothing, the exit stays; reload focuses the detail."""
    open_detail(p)
    button(p, "Annulla appuntamento").click()
    dialog = sheet(p)
    expect(dialog).to_be_visible()
    staff_change(p, {"status": "CANCELLED", "patient_change_window": None})
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 2)
    expect(dialog.get_by_text(STALE).first).to_be_visible()
    confirm = dialog.get_by_role("button", name="Sì, annulla la visita")
    if confirm.is_enabled():
        confirm.click()
    expect(confirm).to_be_disabled()
    expect(dialog.get_by_text(STALE).first).to_be_visible()
    assert not posts(p)
    dialog.get_by_role("button", name="Mantieni la visita").click()
    expect(sheet(p)).to_have_count(0)
    expect(button(p, "Ricarica i dettagli")).to_be_focused()
    # review R1021-04: the reload replaces the focused button; the focus goes to the detail heading, never to <body>
    button(p, "Ricarica i dettagli").click()
    wait_gets(p, 3)
    expect(p.locator(".patient-appointment-detail h2").first).to_be_focused()
    assert not posts(p)


def e03_window_409_cancel(p):
    """409 BOOKING_WINDOW_CLOSED: Confirm blocked, one re-read of the eligibility, no loop, the exit stays."""
    open_detail(p)
    p.evaluate("()=>{window.__state.post=()=>({status:409,body:{code:'BOOKING_WINDOW_CLOSED'}})}")
    p.evaluate("()=>window.__state.next.push({body:{data:window.__closed()},etag:'\"1\"'})")
    button(p, "Annulla appuntamento").click()
    dialog = sheet(p)
    confirm = dialog.get_by_role("button", name="Sì, annulla la visita")
    confirm.click()
    expect(dialog.get_by_text("24 ore prima").first).to_be_visible()
    expect(confirm).to_be_disabled()
    wait_gets(p, 2)
    p.wait_for_timeout(2000)
    assert len(gets(p)) == 2, gets(p)
    assert len(posts(p)) == 1
    dialog.get_by_role("button", name="Mantieni la visita").click()
    expect(p.get_by_role("note").filter(has_text=CLOSED)).to_have_count(1)
    expect(button(p, "Annulla appuntamento")).to_have_count(0)


def e03_window_409_reschedule(p):
    """409 BOOKING_WINDOW_CLOSED on the confirmation: Confirm blocked, the times suspended with the chosen day, one re-read."""
    open_detail(p)
    fill_panel(p)
    p.evaluate("()=>{window.__state.post=()=>({status:409,body:{code:'BOOKING_WINDOW_CLOSED'}})}")
    p.evaluate("()=>window.__state.next.push({body:{data:window.__closed()},etag:'\"1\"'})")
    dialog = sheet(p)
    dialog.locator(".slot-picker__row").click()
    dialog.get_by_role("button", name=re.compile(r"^Continua")).click()
    confirm = dialog.get_by_role("button", name="Conferma spostamento")
    confirm.click()
    expect(confirm).to_be_disabled()
    wait_gets(p, 2)
    dialog.get_by_role("button", name="Indietro").click()
    times_suspended(p)
    kept_day(p)
    expect(dialog.locator(".patient-reschedule-suspended")).to_contain_text(CLOSED)
    p.wait_for_timeout(1500)
    assert len(gets(p)) == 2 and len(posts(p)) == 1


def e03_window_closes_panel(p):
    """the window closes (timer re-read) while the sheet shows the times: no stale time, no submit, day visible, announced."""
    open_detail(p, starts_in=DAY + 500)
    fill_panel(p)
    sheet(p).get_by_role("listbox").focus()          # review R1021-05: the user is choosing when the window closes
    p.evaluate("()=>window.__state.next.push({body:{data:window.__closed()},etag:'\"1\"'})")
    wait_gets(p, 2)
    notice = sheet(p).locator(".patient-reschedule-suspended")
    expect(notice).to_contain_text(CLOSED)
    assert notice.get_attribute("role") == "status"
    expect(notice).to_be_focused()
    times_suspended(p)
    kept_day(p)
    expect(sheet(p).locator(".inline-calendar__day")).to_have_count(0)     # still on the times, not back to the calendar
    assert not posts(p)


def e03_reread_error(p):
    """a re-read that fails suspends the commands and the times (no reliable window); «Aggiorna» with an open window resumes."""
    open_detail(p)
    fill_panel(p)
    p.evaluate("()=>window.__state.next.push({status:503,body:{code:'SERVICE_UNAVAILABLE'}})")
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 2)
    expect(page_button(p, "button").filter(has_text="Aggiorna")).to_have_count(1)
    times_suspended(p)
    sheet(p).get_by_role("button", name="Aggiorna").click()
    wait_gets(p, 3)
    expect(page_button(p, ".visit-detail__cancel")).to_have_count(1)
    expect(sheet(p).get_by_role("listbox")).not_to_have_attribute("aria-disabled", "true")
    expect(sheet(p).locator(".patient-reschedule-suspended")).to_have_count(0)
    kept_day(p)
    assert not posts(p)


def e03_started(p):
    """BOOKED and the server instant at the start: the dedicated text, no command, no «Aggiorna», no no-show inferred."""
    open_detail(p, open_=False, starts_in=0)
    note = p.get_by_role("note")
    expect(note).to_have_count(1)
    expect(note).to_contain_text(STARTED)
    expect(button(p, "Annulla appuntamento")).to_have_count(0)
    expect(button(p, "Aggiorna")).to_have_count(0)
    expect(p.locator(".patient-appointment-detail")).not_to_contain_text("assente")


def e03_stale_slot_dialog(p):
    """review R1021-08: the confirmation is already shown when a staff change arrives; its Confirm sends nothing, even when the
    click lands in the same moment as the suspension (scripted: the button re-enabled and clicked; only the guard stops it)."""
    open_detail(p)
    fill_panel(p)
    dialog = sheet(p)
    dialog.locator(".slot-picker__row").click()
    dialog.get_by_role("button", name=re.compile(r"^Continua")).click()
    confirm = dialog.get_by_role("button", name="Conferma spostamento")
    expect(confirm).to_be_visible()
    staff_change(p, {"starts_at": p.evaluate("()=>window.__iso(window.__T0+5*%d)" % DAY)})
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 2)
    p.evaluate("()=>{window.__state.post=()=>({status:200,body:{data:window.__state.rows.A},etag:'\"3\"'})}")
    expect(confirm).to_be_disabled()
    p.evaluate("()=>{const b=[...document.querySelectorAll('dialog[open] button')].find(x=>x.textContent.trim()==='Conferma spostamento');b.disabled=false;b.click()}")
    expect(dialog.locator(".change-sheet__feedback").get_by_text(STALE)).to_be_visible()
    expect(confirm).to_be_disabled()
    p.wait_for_timeout(300)
    assert not posts(p), posts(p)


def e03_reload_double(p):
    """review R1021-06: a double click on «Ricarica i dettagli» reads once and keeps the chosen day."""
    open_detail(p)
    fill_panel(p)
    staff_change(p, {"starts_at": p.evaluate("()=>window.__iso(window.__T0+5*%d)" % DAY)})
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 2)
    expect(sheet(p).get_by_text(STALE).first).to_be_visible()
    p.evaluate("()=>window.__state.next.push({defer:true})")
    sheet(p).get_by_role("button", name="Ricarica i dettagli").dblclick()
    wait_gets(p, 3)
    p.wait_for_timeout(300)
    assert [e["bg"] for e in gets(p)] == [None, "1", None], gets(p)
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__state.rows.A},etag:'\"2\"'})")
    expect(p.get_by_text(STALE)).to_have_count(0)
    kept_day(p)


def e03_own_change(p):
    """review R1021-12: an automatic read landing between the Patient's own cancel (200) and the reload is not «aggiornato»."""
    open_detail(p)
    p.evaluate("""()=>{const S=window.__state;S.post=()=>{S.rows.A={...S.rows.A,status:'CANCELLED',version:2,patient_change_window:null};
      return {status:200,body:{data:S.rows.A},etag:'"2"'}};S.next.push({defer:true})}""")
    button(p, "Annulla appuntamento").click()
    sheet(p).get_by_role("button", name="Sì, annulla la visita").click()
    wait_gets(p, 2)                                   # the reload after the command, held
    p.evaluate("()=>window.__visible()")
    wait_gets(p, 3)                                   # the tab return re-read sees the Patient's own change
    p.wait_for_timeout(300)
    expect(p.get_by_text(STALE)).to_have_count(0)
    p.evaluate("()=>window.__resolve(0,{body:{data:window.__state.rows.A},etag:'\"2\"'})")
    # C04-F40 / C11: after a cancellation the notice is the «Visita annullata» banner, focused
    banner = p.locator(".visit-detail__state")
    expect(banner).to_have_text("Visita annullata")
    expect(banner).to_be_focused()
    expect(p.get_by_text(STALE)).to_have_count(0)


def e02_settle_panel(p):
    """review R1021-03: after an unknown outcome on the Reception page, a slot search answering later does not unlock the panel."""
    p.evaluate(SETUP)
    p.evaluate(STATE, {"now": NOW.isoformat().replace("+00:00", "Z"), "open": True, "startsInMs": 3 * DAY})
    p.evaluate("()=>window.__mountReception('A')")
    expect(p.get_by_role("button", name="Annulla appuntamento")).to_be_visible()
    p.get_by_role("button", name="Sposta appuntamento").click()
    p.locator("#reschedule-date").fill(FILL)
    p.evaluate("()=>{window.__state.holdSlots=true}")
    p.get_by_role("button", name="Cerca nuovi orari").click()
    p.wait_for_function("()=>window.__pending.length===1")
    p.evaluate("()=>{window.__state.post=()=>({status:503,body:{code:'SERVICE_UNAVAILABLE'}})}")
    p.get_by_role("button", name="Annulla appuntamento").click()
    p.locator("#appointment-reason").fill("Richiesta QA")
    p.locator("dialog[open]").get_by_role("button", name="Annulla appuntamento").click()
    expect(p.locator("dialog[open] .alert")).to_contain_text(UNCONFIRMED)
    p.evaluate("()=>window.__resolve(0,{body:{items:window.__state.slots}})")
    expect(p.locator(".slot-button")).to_have_count(1)
    expect(p.locator(".slot-button")).to_be_disabled()
    expect(p.get_by_role("button", name="Cerca nuovi orari")).to_be_disabled()
    p.evaluate("()=>document.querySelector('.slot-button').click()")
    p.wait_for_timeout(300)
    assert len(posts(p)) == 1, posts(p)
    # final review R1021F-02: the verification re-reads once and leaves the focus on the page heading, never on <body>
    p.locator("dialog[open]").get_by_role("button", name="Indietro").click()
    expect(p.get_by_role("button", name="Verifica lo stato aggiornato")).to_be_focused()
    p.get_by_role("button", name="Verifica lo stato aggiornato").click()
    expect(p.locator(".reception-verify-required")).to_have_count(0)
    expect(p.locator(".page-header h1")).to_be_focused()


# --- EXT-C102-02 (component side; the database side runs on the sandbox lane) -----------------------------------------------
DIALOG = r"""async (status) => {
  const { reasonDialog } = await import('/js/workflow-pages.mjs');
  window.__calls = 0;
  window.__dlg = reasonDialog({ title: 'Registrare l’assenza?', message: 'QA', confirmLabel: 'Segna assente',
    onConfirm: async () => { window.__calls += 1; throw Object.assign(new Error('x'), { name: 'ApiError', status, code: status === 503 ? 'SERVICE_UNAVAILABLE' : null, bodyUnreadable: status < 300 }); } });
}"""


def e02_reason_enter(p):
    """after an unknown outcome the reason dialog drops Confirm, and Enter in the reason field sends nothing again."""
    for status in (503, 200):
        p.evaluate("()=>document.querySelector('#overlay-root').replaceChildren()")
        p.evaluate(DIALOG, status)
        field = p.locator("#appointment-reason")
        field.fill("Assenza QA")
        p.get_by_role("button", name="Segna assente").click()
        alert = p.locator("dialog[open] .alert")
        expect(alert).to_be_visible()
        expect(p.get_by_role("button", name="Segna assente")).to_have_count(0)
        if status == 503:
            expect(alert).to_contain_text(UNCONFIRMED)
        else:
            expect(alert).to_contain_text("accettata")
        expect(alert).not_to_contain_text("Verifica la connessione e riprova")
        field.press("Enter")
        p.evaluate("()=>window.__dlg.querySelector('form').requestSubmit()")
        p.wait_for_timeout(300)
        assert p.evaluate("()=>window.__calls") == 1, (status, p.evaluate("()=>window.__calls"))
        expect(field).to_have_value("Assenza QA")
        p.evaluate("()=>window.__dlg.close()")


CREATE = r"""async (mode) => {
  const { receptionPatientNew } = await import('/js/reception-pages.mjs');
  window.__creates = 0; window.__lookups = 0; window.__release = null; window.__queries = [];
  const twin = { public_id: 'x1', first_name: 'Alba', last_name: 'Prova', date_of_birth: '1990-01-02', status: 'ACTIVE' };
  const reception = {
    patientPage: async (query) => { window.__lookups += 1; window.__queries.push(query);
      if (mode === 'verifyfail' && window.__creates) {      // answered after some frames, as a network answer is (focus fix-up runs)
        await new Promise((resolve) => setTimeout(resolve, 300));
        throw Object.assign(new Error('x'), { name: 'ApiError', status: 503 });
      }
      return { items: mode === 'homonym' ? [twin] : [] }; },
    createPatient: async () => {
      window.__creates += 1;
      if (mode === 'slow') await new Promise((resolve) => { window.__release = resolve; });
      const accepted = mode === 'unreadable' || mode === 'homonym';   // 'verifyfail' and 'unknown' answer 503
      const error = Object.assign(new Error('x'), { name: 'ApiError', status: accepted ? 201 : 503, code: accepted ? null : 'SERVICE_UNAVAILABLE' });
      if (accepted) error.bodyUnreadable = true;
      throw error;
    },
  };
  document.querySelector('#app').replaceChildren(receptionPatientNew({ reception, navigate: () => { window.__navigated = true; } }));
}"""


def fill_patient(p):
    p.locator("[name=first_name]").fill("Alba")
    p.locator("[name=last_name]").fill("Prova")
    p.locator("[name=date_of_birth]").fill("1990-01-02")


def e02_create_lock(p):
    """unknown outcome / accepted-unreadable: creation locked (button, Enter, requestSubmit, double click) until the list check."""
    for mode, text in (("unknown", UNCONFIRMED), ("unreadable", "accettata")):
        p.evaluate(CREATE, mode)
        fill_patient(p)
        submit = p.get_by_role("button", name="Crea paziente")
        submit.click()
        box = p.locator(".reception-create-error")
        expect(box).to_contain_text(text)
        expect(box).not_to_contain_text("Verifica la connessione e riprova")
        expect(box).to_be_focused()
        expect(submit).to_be_disabled()
        p.locator("[name=last_name]").press("Enter")
        p.evaluate("()=>document.querySelector('form.reception-patient-form').requestSubmit()")
        p.evaluate("()=>{const b=[...document.querySelectorAll('button')].find(x=>x.textContent.includes('Crea paziente'));b.click();b.click()}")
        p.wait_for_timeout(300)
        assert p.evaluate("()=>window.__creates") == 1, (mode, p.evaluate("()=>window.__creates"))
        expect(p.locator("[name=first_name]")).to_have_value("Alba")
        before = p.evaluate("()=>window.__lookups")
        p.get_by_role("button", name="Verifica nell’elenco pazienti").click()
        expect(p.get_by_text("non risulta una scheda con questi dati")).to_be_visible()
        assert p.evaluate("()=>window.__lookups") == before + 1
        expect(submit).to_be_enabled()
        expect(p.locator("[name=last_name]")).to_have_value("Prova")
        assert p.evaluate("()=>window.__creates") == 1 and not p.evaluate("()=>window.__navigated===true")


def e02_create_homonym_verify(p):
    """review R1021-01: «Crea comunque», then 201 unreadable; the check finds the card: Enter asks about the homonym again."""
    p.evaluate(CREATE, "homonym")
    fill_patient(p)
    p.get_by_role("button", name="Crea paziente").click()
    expect(p.locator(".reception-homonym-warning")).to_be_visible()
    p.get_by_role("button", name="Crea comunque").click()
    expect(p.locator(".reception-create-error")).to_contain_text("accettata")
    assert p.evaluate("()=>window.__creates") == 1
    p.get_by_role("button", name="Verifica nell’elenco pazienti").click()
    expect(p.locator(".reception-homonym-warning")).to_be_visible()
    p.locator("[name=last_name]").press("Enter")
    p.evaluate("()=>document.querySelector('form.reception-patient-form').requestSubmit()")
    p.wait_for_timeout(300)
    assert p.evaluate("()=>window.__creates") == 1, p.evaluate("()=>window.__creates")
    expect(p.locator(".reception-homonym-warning")).to_be_visible()


def e02_create_verify_sent(p):
    """review R1021-02: the check searches the values that were sent; the fields stay visible but cannot change meanwhile."""
    p.evaluate(CREATE, "unknown")
    fill_patient(p)
    p.get_by_role("button", name="Crea paziente").click()
    expect(p.locator(".reception-create-error")).to_contain_text(UNCONFIRMED)
    for name in ("first_name", "last_name", "date_of_birth"):
        expect(p.locator(f"[name={name}]")).not_to_be_editable()
    p.evaluate("()=>{const f=document.querySelector('[name=last_name]');f.value='Altra';f.dispatchEvent(new Event('input',{bubbles:true}))}")
    p.get_by_role("button", name="Verifica nell’elenco pazienti").click()
    expect(p.get_by_text("non risulta una scheda con questi dati")).to_be_visible()
    assert p.evaluate("()=>window.__queries").pop() == "Prova", p.evaluate("()=>window.__queries")
    expect(p.locator("[name=last_name]")).to_be_editable()


def e02_create_verify_fail(p):
    """final review R1021F-03: a failed list check keeps the lock, says so and gives the focus back to the check."""
    p.evaluate(CREATE, "verifyfail")
    fill_patient(p)
    p.get_by_role("button", name="Crea paziente").click()
    expect(p.locator(".reception-create-error")).to_contain_text(UNCONFIRMED)
    check = p.get_by_role("button", name="Verifica nell’elenco pazienti")
    check.click()
    expect(p.get_by_text("La verifica dell’elenco non è riuscita")).to_be_visible()
    expect(check).to_be_focused()
    expect(p.get_by_role("button", name="Crea paziente")).to_be_disabled()
    assert p.evaluate("()=>window.__creates") == 1


def e02_create_inflight(p):
    """while the create runs: Enter, requestSubmit and a double click send nothing more."""
    p.evaluate(CREATE, "slow")
    fill_patient(p)
    p.get_by_role("button", name="Crea paziente").click()
    p.wait_for_function("()=>window.__creates===1")
    p.locator("[name=last_name]").press("Enter")
    p.evaluate("()=>document.querySelector('form.reception-patient-form').requestSubmit()")
    p.locator("form.reception-patient-form button[type=submit]").dblclick(force=True)      # the real button, as it is (busy)
    p.wait_for_timeout(300)
    assert p.evaluate("()=>window.__creates") == 1, p.evaluate("()=>window.__creates")
    p.evaluate("()=>window.__release()")
    expect(p.locator(".reception-create-error")).to_contain_text(UNCONFIRMED)


CASES = {"E01_MARKER": e01_marker, "E01_UNAUTHORIZED": e01_unauthorized, "F3_NAVIGATE": f3_navigate, "F3_INVERTED": f3_inverted,
         "F3_OVERLAP": f3_overlap, "E03_STALE_PANEL": e03_stale_panel, "E03_STALE_DIALOG": e03_stale_dialog,
         "E03_WINDOW_409_CANCEL": e03_window_409_cancel, "E03_WINDOW_409_RESCHEDULE": e03_window_409_reschedule,
         "E03_WINDOW_CLOSES_PANEL": e03_window_closes_panel, "E03_REREAD_ERROR": e03_reread_error, "E03_STARTED": e03_started,
         "E02_REASON_ENTER": e02_reason_enter, "E02_CREATE_LOCK": e02_create_lock, "E02_CREATE_INFLIGHT": e02_create_inflight,
         "E03_STALE_SLOT_DIALOG": e03_stale_slot_dialog, "E03_RELOAD_DOUBLE": e03_reload_double, "E03_OWN_CHANGE": e03_own_change,
         "E02_SETTLE_PANEL": e02_settle_panel, "E02_CREATE_HOMONYM_VERIFY": e02_create_homonym_verify,
         "E02_CREATE_VERIFY_SENT": e02_create_verify_sent, "E02_CREATE_VERIFY_FAIL": e02_create_verify_fail}


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); parser.add_argument("--mutant")
    args = parser.parse_args()
    http = base.server(args.mutant); result, failed = {"case": args.case, "mutant": args.mutant, "status": "FAIL"}, None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_context(locale="it-IT", timezone_id="Europe/Rome", viewport={"width": 1280, "height": 900}).new_page()
            page.set_default_timeout(5000); expect.set_options(timeout=5000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__"); CASES[args.case](page)
                assert not errors, errors
                assert args.mutant is None or http.mutated, "mutant not applied"
                result["status"] = "PASS"
            except Exception:
                failed = traceback.format_exc()
            finally:
                browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed: sys.stderr.write(failed)
    print(json.dumps(result)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
