"""C08 System Administrator contracts: production ES modules and CSS in a real Chromium with controlled synthetic data, a
recording fake API and no backend. A component gate, not a live-stack E2E claim."""
from pathlib import Path
import argparse
import json, re, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = (ROOT / "tests_v2/admin_c08_contract_fixture.mjs").read_bytes()
CASES = {}


def case(function):
    CASES[function.__name__.upper()] = function
    return function


def mount(p, view, **options):
    p.evaluate("async([v,o])=>{const {mountAdministration}=await import('/__administration__.mjs');await mountAdministration(v,o)}", [view, options])
    expect(p.locator("main h1")).to_be_visible()
    expect(p.locator("main .loading-state, main [aria-busy=true]")).to_have_count(0)


def calls(p, name):
    return p.evaluate("(n)=>window.__calls.filter(c=>c[0]===n)", name)


def detail(p, account, **options):
    mount(p, "detail", id=account, path=f"/administration/users/{account}", **options)


def figure(p, region, label):
    item = p.get_by_role("region", name=region).get_by_role("listitem").filter(has_text=label)
    expect(item).to_have_count(1)
    return item


def suspend(p, confirm=True):
    reason = p.get_by_label("Motivo della modifica")
    if not reason.input_value():
        reason.select_option("ADMIN_REQUEST")
    p.get_by_role("button", name="Sospendi account").click()
    dialog = p.get_by_role("dialog", name="Sospendi account?")
    if confirm:
        dialog.get_by_role("button", name="Conferma").click()
    return dialog


@case
def overview_counts(p):
    """Every figure is the total of a server list, links to that same list and never becomes 0 when it could not be read."""
    mount(p, "overview", path="/administration/overview")
    for label, status, total in [("Attivi", "ACTIVE", 2), ("Invitati", "INVITED", 3), ("Bloccati", "LOCKED", 1), ("Sospesi", "SUSPENDED", 1), ("Disabilitati", "DISABLED", 1)]:
        item = figure(p, "Account per stato", label)
        expect(item.locator(".admin-figure__value")).to_have_text(str(total))
        expect(item.get_by_role("link")).to_have_attribute("href", f"/administration/users?status={status}")
    for label, role, total in [("Medico", "DOCTOR", 2), ("Amministratore", "SYSADMIN", 2), ("Auditor", "AUDITOR", 0), ("Paziente", "PATIENT", 0)]:
        item = figure(p, "Account per ruolo", label)
        expect(item.locator(".admin-figure__value")).to_have_text(str(total))
        expect(item.get_by_role("link")).to_have_attribute("href", f"/administration/users?role_code={role}")
    queries = [call[1] for call in calls(p, "listAdminUsers")]
    assert len(queries) == 12 and all(q["page_size"] == 1 and q["page"] == 1 for q in queries), queries
    assert not calls(p, "listAuditEvents"), "the overview must not create audit consultations by itself"


@case
def overview_unreadable(p):
    mount(p, "overview", path="/administration/overview", failQuery={"status=LOCKED": "503"}, totals={"status=SUSPENDED": None, "role_code=DOCTOR": -1})
    for region, label in [("Account per stato", "Bloccati"), ("Account per stato", "Sospesi"), ("Account per ruolo", "Medico")]:
        expect(figure(p, region, label).locator(".admin-figure__value")).to_have_text("Non disponibile")
    expect(figure(p, "Account per stato", "Attivi").locator(".admin-figure__value")).to_have_text("2")
    p.get_by_role("button", name="Aggiorna").click()
    p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='listAdminUsers').length===24")


@case
def users_query(p):
    """The links of the overview open the list already filtered, also before the role catalogue has been read."""
    mount(p, "users", path="/administration/users?status=SUSPENDED")
    assert calls(p, "listAdminUsers")[0][1]["status"] == "SUSPENDED"
    expect(p.locator("#admin-user-status")).to_have_value("SUSPENDED"); expect(p.locator(".admin-user-table tbody tr")).to_have_count(1)
    mount(p, "users", path="/administration/users?role_code=DOCTOR")
    queries = calls(p, "listAdminUsers"); assert len(queries) == 1 and queries[0][1]["role_code"] == "DOCTOR", queries
    expect(p.locator("#admin-user-role")).to_have_value("DOCTOR"); expect(p.locator(".admin-user-table tbody tr")).to_have_count(2)
    p.get_by_role("button", name="Azzera filtri").click(); expect(p.locator(".admin-user-table tbody tr")).to_have_count(8)
    expect(p.locator("#admin-user-role")).to_have_value("")
    mount(p, "users", path="/administration/users?status=INVENTED&role_code=%3Cimg%3E")
    query = calls(p, "listAdminUsers")[0][1]; assert "status" not in query and "role_code" not in query, query


@case
def security_list(p):
    mount(p, "security", path="/administration/security")
    main = p.locator("main")
    assert calls(p, "listAuditEvents") == [["listAuditEvents", {"page": 1, "page_size": 25}]]
    rows = main.locator("tbody tr"); expect(rows).to_have_count(25)
    expect(rows.nth(0)).to_contain_text("Account sospeso"); expect(rows.nth(0)).to_contain_text("Richiesta amministrativa")
    expect(rows.nth(0).get_by_role("link")).to_have_attribute("href", "/administration/users/u-active")
    expect(rows.nth(1)).to_contain_text("Accesso negato"); expect(rows.nth(1).get_by_role("link")).to_have_count(0)
    expect(rows.nth(1)).to_contain_text("Fuori dal perimetro")
    expect(rows.nth(2)).to_contain_text("Altro motivo"); assert "Testo libero" not in main.inner_text(), "RV2-1: a reason outside the known codes is never repeated"
    assert "hidden-patient-id" not in p.locator("#app").inner_html(), "the identifier of a non-account target must not reach the page"
    expect(main).to_contain_text("Ogni consultazione viene registrata"); expect(main.get_by_role("button", name=re.compile("Esporta"))).to_have_count(0)
    main.get_by_role("button", name="Successivi").click(); expect(rows).to_have_count(9)
    assert calls(p, "listAuditEvents")[-1][1]["page"] == 2
    expect(main.get_by_role("heading", name="Eventi registrati")).to_be_focused()


@case
def security_filters(p):
    mount(p, "security", path="/administration/security")
    main = p.locator("main")
    main.get_by_role("combobox", name="Evento", exact=True).select_option("ACCESS_DENIED"); main.get_by_role("combobox", name="Esito", exact=True).select_option("DENIED")
    main.get_by_label("Dal", exact=True).fill("2026-12-01"); main.get_by_label("Al", exact=True).fill("2026-12-10")
    assert len(calls(p, "listAuditEvents")) == 1, "every query is audited: only an explicit request may send one"
    main.get_by_role("button", name="Cerca").click(); expect(main.locator("tbody tr")).to_have_count(1)
    assert calls(p, "listAuditEvents")[-1][1] == {"page": 1, "page_size": 25, "event_code": "ACCESS_DENIED", "outcome": "DENIED",
        "occurred_from": "2026-11-30T23:00:00.000Z", "occurred_to": "2026-12-10T23:00:00.000Z"}, calls(p, "listAuditEvents")[-1]
    main.get_by_label("Dal", exact=True).fill("2026-12-11"); main.get_by_role("button", name="Cerca").click()
    expect(main.get_by_role("alert")).to_contain_text("intervallo"); assert len(calls(p, "listAuditEvents")) == 2
    for name in ("Dal", "Al"):                                              # RV6-4: the error belongs to both dates, until it is corrected
        expect(main.get_by_label(name, exact=True)).to_have_attribute("aria-invalid", "true"); expect(main.get_by_label(name, exact=True)).to_have_accessible_description(re.compile("intervallo"))
    main.get_by_label("Al", exact=True).fill("2026-12-12"); main.get_by_role("button", name="Cerca").click(); expect(main.get_by_label("Dal", exact=True)).not_to_have_attribute("aria-invalid", "true")


@case
def security_account(p):
    """The history of one account: events on it, or made by it; the account stays in every page and filter."""
    mount(p, "security", path="/administration/security?account=u-active")
    main = p.locator("main")
    assert calls(p, "listAuditEvents")[0][1].get("target_public_id") == "u-active", "the history of one account must be asked for that account"
    expect(main.get_by_role("link", name="Torna all’account")).to_have_attribute("href", "/administration/users/u-active")
    expect(main).to_contain_text("cambi di assegnazione")
    main.get_by_label("Eventi dell’account").select_option("actor"); main.get_by_role("button", name="Cerca").click(); expect(main.locator("tbody tr")).to_have_count(25)
    query = calls(p, "listAuditEvents")[-1][1]; assert query["actor_public_id"] == "u-active" and "target_public_id" not in query, query
    main.get_by_role("button", name="Successivi").click(); expect(main.locator("tbody tr")).to_have_count(5)
    assert calls(p, "listAuditEvents")[-1][1]["actor_public_id"] == "u-active"


@case
def security_failures(p):
    mount(p, "security", path="/administration/security", sequence={"listAuditEvents": ["503"]})
    main = p.locator("main"); main.get_by_role("button", name="Riprova").click(); expect(main.locator("tbody tr")).to_have_count(25)
    p.evaluate("()=>__hold('listAuditEvents')")                      # the answer of an abandoned request never replaces the last one
    main.get_by_role("combobox", name="Evento", exact=True).select_option("USER_SUSPENDED"); main.get_by_role("button", name="Cerca").click()
    main.get_by_role("combobox", name="Evento", exact=True).select_option("LOGIN_FAILED"); main.get_by_role("button", name="Cerca").click()
    p.wait_for_function("()=>window.__calls.filter(c=>c[0]==='listAuditEvents').length===4")
    p.evaluate("()=>__free('listAuditEvents',{latestFirst:true})"); expect(main.locator("tbody tr")).to_have_count(1); p.wait_for_timeout(50)
    expect(main.locator("tbody tr")).to_contain_text("Accesso fallito")
    mount(p, "security", path="/administration/security", events=[]); expect(main).to_contain_text("Nessun evento")


@case
def invitation(p):
    detail(p, "u-invited"); panel = p.get_by_role("region", name="Invito"); expect(panel).to_contain_text("In attesa")
    detail(p, "u-expired"); expect(panel).to_contain_text("Scaduto")
    panel.get_by_role("button", name="Invia di nuovo l’invito").click()
    dialog = p.get_by_role("dialog", name="Inviare un nuovo invito?"); expect(dialog).to_contain_text("u-expired@demo.example.com")
    assert not calls(p, "provisionStaffAccount")
    dialog.get_by_role("button", name="Invia invito").click(); expect(dialog).to_have_count(0)
    assert calls(p, "provisionStaffAccount") == [["provisionStaffAccount", {"email": "u-expired@demo.example.com", "role_code": "DOCTOR", "organization_public_id": "org1", "location_public_id": None}]]
    notice = p.locator("#admin-account-notice"); expect(notice).to_be_focused(); expect(notice).to_contain_text("Nuovo invito"); expect(panel).to_contain_text("In attesa")
    detail(p, "u-expired", delivered=False); panel.get_by_role("button", name="Invia di nuovo l’invito").click(); dialog.get_by_role("button", name="Invia invito").click()
    expect(notice).to_contain_text("non è riuscito")
    detail(p, "u-invited-admin"); expect(panel).to_contain_text("Scaduto"); expect(panel.get_by_role("button")).to_have_count(0)
    detail(p, "u-active"); expect(panel).to_have_count(0)


@case
def status_choice(p):
    """RV6-1, RV6-11: the reason is a conscious choice and the dialog says what is permanent before the confirmation."""
    detail(p, "u-active"); reason = p.get_by_label("Motivo della modifica"); expect(reason).to_have_value("")
    p.get_by_role("button", name="Disabilita account").click(); expect(p.get_by_role("dialog")).to_have_count(0)
    expect(reason).to_be_focused(); expect(reason).to_have_attribute("aria-invalid", "true"); expect(reason).to_have_accessible_description(re.compile("Seleziona un motivo"))
    reason.select_option("LEFT_ORGANIZATION"); expect(reason).not_to_have_attribute("aria-invalid", "true")
    p.get_by_role("button", name="Disabilita account").click(); dialog = p.get_by_role("dialog", name="Disabilita account?")
    expect(dialog).to_contain_text("non può essere annullata"); expect(dialog).to_contain_text("Cessazione del rapporto"); assert not calls(p, "changeAdminUserStatus")


@case
def status_reason(p):
    detail(p, "u-active"); suspend(p); expect(p.get_by_role("dialog")).to_have_count(0)
    assert calls(p, "changeAdminUserStatus")[0] == ["changeAdminUserStatus", "u-active", {"status": "SUSPENDED", "reason_code": "ADMIN_REQUEST"}, '"user:u-active:1"']
    notice = p.locator("#admin-account-notice"); expect(notice).to_be_focused(); expect(notice).to_contain_text("Account sospeso")
    expect(p.get_by_role("button", name="Riattiva account")).to_be_visible()
    detail(p, "u-active"); p.get_by_label("Motivo della modifica").select_option("SECURITY_CHECK"); dialog = suspend(p, False)
    expect(dialog).to_contain_text("Verifica di sicurezza"); dialog.get_by_role("button", name="Conferma").click(); expect(dialog).to_have_count(0)
    assert calls(p, "changeAdminUserStatus")[0][2]["reason_code"] == "SECURITY_CHECK"
    detail(p, "u-disabled"); expect(p.locator(".admin-security")).to_contain_text("non può essere riattivato")
    expect(p.locator(".admin-security").get_by_role("button")).to_have_count(0); expect(p.get_by_label("Motivo della modifica")).to_have_count(0)


@case
def status_outcomes(p):
    """Busy and throttled: certain rollback, the person may retry. Conflict, uncertain, expired session: never again blindly."""
    for kind, text, again in [("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("429:RATE_LIMITED", "Troppe richieste", True), ("409:INVALID_STATE_TRANSITION", "nulla è stato modificato", False),
                              ("412:PRECONDITION_FAILED", "nulla è stato modificato", False), ("network", "Esito non confermato", False), ("500", "Esito non confermato", False),
                              ("401:AUTHENTICATION_REQUIRED", "Sessione scaduta", False), ("403:FORBIDDEN", "non autorizzata", False), ("unreadable:200", "Non ripetere", False)]:
        detail(p, "u-active", sequence={"changeAdminUserStatus": [kind]}); dialog = suspend(p)
        alert = dialog.get_by_role("alert"); expect(alert).to_contain_text(text)
        if not again:
            expect(alert).to_be_focused()      # the blocked confirm hands the focus over; otherwise it stays on the enabled confirm
        confirm = dialog.get_by_role("button", name="Conferma")
        assert len(calls(p, "changeAdminUserStatus")) == 1, kind
        reads = len(calls(p, "getAdminUser"))
        if again:
            expect(confirm).to_be_enabled(); confirm.click(); expect(dialog).to_have_count(0); assert len(calls(p, "changeAdminUserStatus")) == 2
        else:
            expect(confirm).to_be_disabled(); dialog.get_by_role("button", name="Indietro").click(); expect(dialog).to_have_count(0)
            p.wait_for_function("n=>window.__calls.filter(c=>c[0]==='getAdminUser').length===n", arg=reads + 1)   # the account is read again
            assert len(calls(p, "changeAdminUserStatus")) == 1, kind


@case
def confirmed_but_unread(p):
    """The change is committed and the new read fails: the outcome stays visible, with a retry of the read only."""
    detail(p, "u-active", sequence={"getAdminUser": [None, "503"]}); suspend(p); expect(p.get_by_role("dialog")).to_have_count(0)
    main = p.locator("main"); expect(main.locator("#admin-account-notice")).to_contain_text("Account sospeso"); expect(main.locator("#admin-account-notice")).to_be_focused()
    main.get_by_role("button", name="Riprova").click(); expect(main.get_by_role("button", name="Riattiva account")).to_be_visible()
    assert len(calls(p, "changeAdminUserStatus")) == 1


@case
def own_account(p):
    """The server refuses every command on the own account: the page says so instead of offering them."""
    detail(p, "u-admin"); main = p.locator("main")
    for name in ["Sospendi account", "Disabilita account", "Revoca tutte le sessioni", "Reimposta secondo fattore"]:
        expect(main.get_by_role("button", name=name)).to_have_count(0)
    expect(main.get_by_role("link", name="Cambia assegnazione")).to_have_count(0); expect(main).to_contain_text("È il tuo account")
    expect(main.get_by_role("link", name="Eventi di sicurezza dell’account")).to_have_attribute("href", "/administration/security?account=u-admin")


@case
def sessions_revoke(p):
    detail(p, "u-active"); p.get_by_role("button", name="Revoca tutte le sessioni").click(); dialog = p.get_by_role("dialog"); dialog.get_by_role("button", name="Revoca tutte").click()
    expect(dialog).to_have_count(0); expect(p.locator("#admin-account-notice")).to_contain_text("Sessioni revocate"); expect(p.locator("#admin-account-notice")).to_be_focused()
    detail(p, "u-active", fail={"revokeAdminUserSessions": "network"}); p.get_by_role("button", name="Revoca tutte le sessioni").click(); dialog.get_by_role("button", name="Revoca tutte").click()
    expect(dialog.get_by_role("alert")).to_contain_text("Esito non confermato"); expect(dialog.get_by_role("button", name="Revoca tutte")).to_be_disabled()


def fill_new(p):
    p.locator("#staff-organization").select_option("org1"); p.locator("#staff-role").select_option("RECEPTION")
    for field, value in [("first-name", "Prova"), ("last-name", "Sintetica"), ("email", "nuova@demo.example.com"), ("code", "QA-99")]:
        p.locator(f"#staff-{field}").fill(value)
    p.get_by_role("button", name="Crea account").click()


@case
def new_account_errors(p):
    for kind, text in [("409:INVALID_STATE_TRANSITION", "Account già esistente"), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione"), ("network", "potrebbe essere stato creato"), ("422:VALIDATION_ERROR", "Verifica i dati"),
                       ("403:FORBIDDEN", "non autorizzata"), ("unreadable:201", "Non ripetere")]:
        mount(p, "new", path="/administration/users/new", fail={"provisionStaffAccount": kind}); fill_new(p)
        alert = p.locator(".admin-form-error").get_by_role("alert"); expect(alert).to_contain_text(text); expect(alert).to_be_focused()
        expect(p.locator("#staff-email")).to_have_value("nuova@demo.example.com")
        uncertain = kind in {"network", "unreadable:201"}; submit = p.get_by_role("button", name="Crea account")
        # sending again after a lost answer is safe: an account still INVITED only gets a new invitation (provision_staff_user)
        expect(submit).to_be_disabled() if kind == "unreadable:201" else expect(submit).to_be_enabled()
        link = p.locator(".admin-form-error").get_by_role("link", name="Cerca l’account"); expect(link).to_have_count(1 if uncertain else 0)
        if uncertain:
            expect(link).to_have_attribute("href", "/administration/users")


@case
def new_account_reissued(p):
    """The e-mail of an account still INVITED: the server only renews the invitation, so the page does not say «created»."""
    mount(p, "new", path="/administration/users/new"); existing = "u-invited@demo.example.com"
    fill_new(p); expect(p.locator(".admin-created")).to_contain_text("Account Prova Sintetica creato")
    for delivered, text in [(True, "un nuovo invito"), (False, "non è riuscito")]:
        mount(p, "new", path="/administration/users/new", delivered=delivered)
        p.locator("#staff-organization").select_option("org1"); p.locator("#staff-role").select_option("RECEPTION")
        for field, value in [("first-name", "Altro"), ("last-name", "Nome"), ("email", existing), ("code", "QA-98")]:
            p.locator(f"#staff-{field}").fill(value)
        p.get_by_role("button", name="Crea account").click(); done = p.locator(".admin-created")
        expect(done.get_by_role("heading", name="Account già invitato")).to_be_visible(); expect(done).to_contain_text(text)
        expect(done).to_contain_text("Nome e codice già registrati non sono cambiati"); expect(done).not_to_contain_text("creato")
        expect(p.get_by_role("button", name="Account già invitato")).to_be_disabled()


@case
def mfa_reset_outcomes(p):
    """RV8-4: a reset whose answer is lost is not «not completed», and it is not offered again."""
    for kind, text, again in [("network", "potrebbe essere stata eseguita", False), ("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("403:FORBIDDEN", "Operazione non consentita", False)]:
        detail(p, "u-active", fail={"resetAdminUserMfa": kind}); p.get_by_label("Ho verificato l’identità").check(); p.get_by_role("button", name="Reimposta secondo fattore").click(); dialog = p.get_by_role("dialog")
        confirm = dialog.get_by_role("button", name="Reimposta", exact=True); confirm.click(); alert = dialog.get_by_role("alert"); expect(alert).to_contain_text(text); expect(alert).not_to_contain_text("non completata")
        expect(confirm).to_be_enabled() if again else expect(confirm).to_be_disabled(); assert len(calls(p, "resetAdminUserMfa")) == 1
        reads = len(calls(p, "getAdminUser")); dialog.get_by_role("button", name="Indietro").click(); expect(dialog).to_have_count(0)
        if kind == "network": p.wait_for_function("n=>window.__calls.filter(c=>c[0]==='getAdminUser').length>n", arg=reads)


@case
def assignment_errors(p):
    path = "/administration/users/u-active/assignment"
    for kind, text, again in [("409:LOCK_WAIT_TIMEOUT", "Un’altra operazione", True), ("network", "Esito non confermato", False), ("403:FORBIDDEN", "non autorizzata", False),
                              ("422:VALIDATION_ERROR", "Motivo non valido", True), ("409:INVALID_STATE_TRANSITION", "nulla è stato modificato", False)]:
        mount(p, "assignment", id="u-active", path=path, fail={"reassignAdminUser": kind})
        p.locator("#assignment-org").select_option("org1"); p.locator("#assignment-role").select_option("NURSE"); p.locator("#assignment-reason").fill("QA_REASSIGN")
        button = p.get_by_role("button", name="Conferma riassegnazione"); button.click()
        alert = p.locator(".admin-assignment-feedback").get_by_role("alert"); expect(alert).to_contain_text(text); expect(alert).to_be_focused()
        expect(button).to_be_enabled() if again else expect(button).to_be_disabled()
        assert len(calls(p, "reassignAdminUser")) == 1
    mount(p, "assignment", id="u-active", path=path); expect(p.get_by_label("Motivo")).to_have_accessible_description(re.compile("CAMBIO_REPARTO"))
    mount(p, "assignment", id="u-active", path=path)     # a reason the server would refuse is explained before sending
    p.locator("#assignment-org").select_option("org1"); p.locator("#assignment-role").select_option("NURSE"); p.locator("#assignment-reason").fill("cambio reparto")
    p.get_by_role("button", name="Conferma riassegnazione").click()
    expect(p.locator(".admin-assignment-feedback")).to_contain_text("lettere maiuscole"); assert not calls(p, "reassignAdminUser")
    mount(p, "assignment", id="u-admin", path="/administration/users/u-admin/assignment")
    expect(p.locator("main")).to_contain_text("È il tuo account"); expect(p.get_by_role("button", name="Conferma riassegnazione")).to_have_count(0)


@case
def roles_retry(p):
    mount(p, "roles", path="/administration/roles", sequence={"listAdminRoles": ["503"]})
    p.locator("main").get_by_role("button", name="Riprova").click(); expect(p.locator("main tbody tr")).to_have_count(7)


@case
def data_scope(p):
    """C08.1 (EXT-C08-02): the pages list the accounts of the patients too, so they never say that nothing about a patient is
    visible: they tell the technical data of an account from the health data, which are not here."""
    for view, path in (("users", "/administration/users"), ("security", "/administration/security"), ("security", "/administration/security?account=u-active")):
        mount(p, view, path=path); banner = p.locator(".admin-info-banner"); text = " ".join(banner.inner_text().split())
        assert "account dei pazienti" in text and "dati tecnici" in text and "dati sanitari" in text, (path, text)
        assert "informazioni dei pazienti" not in text and "o dei pazienti" not in text, (path, text)
    mount(p, "users", path="/administration/users"); banner = p.locator(".admin-info-banner")
    for shown in ("e-mail", "organizzazione", "stato", "ruolo", "data di creazione", "ultimo accesso", "sessioni"): expect(banner).to_contain_text(shown)     # what the account pages do show
    # the security events are also refused requests on clinical records (audit SECURITY_EVENT_CODES: ACCESS_DENIED): never their content
    mount(p, "security", path="/administration/security"); banner = p.locator(".admin-info-banner"); expect(banner).to_contain_text("Ogni consultazione viene registrata")
    for shown in ("accesso negati", "schede", "referti", "documenti", "tipo di risorsa", "contenuto clinico"): expect(banner).to_contain_text(shown)


@case
def navigation(p):
    mount(p, "overview", path="/administration/overview")
    nav = p.get_by_role("navigation").filter(has=p.get_by_role("link", name="Utenti")).first
    expect(nav.get_by_role("link", name="Panoramica")).to_have_attribute("aria-current", "page")
    result = p.evaluate("""async()=>{const r=await import('/js/router.mjs');return {overview:r.matchRoute('/administration/overview'),landing:r.matchRoute('/administration').name}}""")
    assert result["overview"]["name"] == "administration-overview" and result["overview"]["role"] == "SYSADMIN" and result["landing"] == "administration-users", result


@case
def reflow(p):
    """No horizontal page scroll at 320 CSS px; every control of the new pages keeps a usable target."""
    p.set_viewport_size({"width": 320, "height": 640})
    for view, path, extra in [("overview", "/administration/overview", {}), ("security", "/administration/security?account=u-active", {}),
                              ("detail", "/administration/users/u-expired", {"id": "u-expired"}), ("detail", "/administration/users/u-active", {"id": "u-active"})]:
        mount(p, view, path=path, **extra)
        assert p.evaluate("()=>document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 0, (view, "horizontal overflow")
        small = p.evaluate("()=>[...document.querySelectorAll('main :is(button,select,input,a.button)')].filter(e=>e.offsetParent&&e.type!=='checkbox'&&e.getBoundingClientRect().height<44).map(e=>e.outerHTML.slice(0,90))")
        assert not small, (view, small)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True, choices=list(CASES)); parser.add_argument("--evidence"); args = parser.parse_args()
    http = server(None); result = {"case": args.case, "status": "FAIL"}; failed = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="it-IT", timezone_id="Europe/Rome")
            page = context.new_page(); page.set_default_timeout(4000); errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/__administration__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=FIXTURE))
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__"); CASES[args.case](page); assert not errors, errors
                result["status"] = "PASS"
            except Exception:
                failed = traceback.format_exc()
            finally:
                if args.evidence:
                    page.screenshot(path=str(Path(args.evidence) / f"{args.case}.png"), full_page=True, animations="disabled")
                context.close(); browser.close()
    finally:
        http.shutdown(); http.server_close()
    if failed:
        sys.stderr.write(failed)
    print(json.dumps(result, ensure_ascii=False)); return int(failed is not None)


if __name__ == "__main__":
    raise SystemExit(main())
