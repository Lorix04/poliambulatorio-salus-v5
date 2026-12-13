"""C06 Nurse behavioral contracts: production ES modules and CSS in a real Chromium, controlled synthetic data,
a recording fake API and no backend (same isolated loopback static server as browser_f44_f45_contracts.py).
This is a component gate, not a live-stack E2E claim."""
from pathlib import Path
import argparse
import re, json, sys, traceback
from playwright.sync_api import sync_playwright, expect, TimeoutError as PlaywrightTimeout

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCTOR_FIXTURE = (ROOT / "tests_v2/doctor_c05_contract_fixture.mjs").read_bytes()
NURSE_FIXTURE = (ROOT / "tests_v2/nurse_c06_contract_fixture.mjs").read_bytes()

OLD = "2026-11-01T09:30:00Z"     # an older definitive value (another access of the same assignment)
NEW = "2026-11-08T10:05:00Z"     # the most recent value
LATER = "2026-11-08T11:00:00Z"


# C06.1 EXT-C06-01: batch of systolic, diastolic, heart rate; writes[i] scripts the i-th write (see the fixture).
C061_PA = {
    "C061.PA_DIA_UNCERTAIN": (["ok", "lost"], ["Sistolica: salvata", "Diastolica: esito incerto",
                               "Pressione arteriosa: sistolica salvata; esito della diastolica incerto, potrebbe essere stata salvata",
                               "Per le rilevazioni con esito incerto non è possibile sapere se siano state salvate"],
                              ["registrata solo in parte", "diastolica non salvata"]),
    "C061.PA_DIA_REJECTED": (["ok", "422:VALIDATION_ERROR"], ["Pressione arteriosa registrata solo in parte: sistolica salvata, diastolica non salvata.",
                              "Le rilevazioni rifiutate dal server non sono state salvate."], ["esito incerto"]),
    "C061.PA_SYS_UNCERTAIN": (["lost"], ["Pressione arteriosa: esito della sistolica incerto, potrebbe essere stata salvata; diastolica non salvata."],
                              ["registrata solo in parte", "sistolica salvata"]),
    "C061.PA_THIRD_UNCERTAIN": (["ok", "ok", "lost"], ["Frequenza cardiaca: esito incerto", "Le rilevazioni indicate come «salvata» sono registrate."],
                                ["Pressione arteriosa", "non salvata"]),
    "C061.PA_THIRD_REJECTED": (["ok", "ok", "422:VALIDATION_ERROR"], ["Frequenza cardiaca: non salvata, rifiutata dal server",
                               "Le rilevazioni rifiutate dal server non sono state salvate."], ["Pressione arteriosa", "esito incerto"]),
}


def mount(p, view, options=None):
    p.evaluate("async([v,o])=>{const {mountNurse}=await import('/__nurse__.mjs');await mountNurse(v,o)}", [view, options or {}])
    expect(p.locator("main .loading-state")).to_have_count(0)


def build(p, rows):
    """Synthetic observations built in the page with the fixture helper (same DTO shape as observation_dict)."""
    return p.evaluate("async(rows)=>{const {obs}=await import('/__nurse__.mjs');return rows.map(r=>obs(...r))}", rows)


def recent(p):
    return p.locator(".nurse-recent li").all_inner_texts()


def notices(p):
    return p.locator(".nurse-recent .alert").all_inner_texts()


SYS = ["s1", "SYS", "Pressione sistolica", "120", NEW]
DIA_OLD = ["d0", "DIA", "Pressione diastolica", "82", OLD]


CODES = [{"public_id": "c-sys", "category": "VITAL", "code": "8480-6", "display": "Pressione sistolica"},
         {"public_id": "c-dia", "category": "VITAL", "code": "8462-4", "display": "Pressione diastolica"},
         {"public_id": "c-hr", "category": "VITAL", "code": "8867-4", "display": "Frequenza cardiaca"},
         {"public_id": "c-sat", "category": "VITAL", "code": "59408-5", "display": "Saturazione"}]


def editor(p, options=None):
    mount(p, "encounter", {"codes": CODES, **(options or {})})
    expect(p.locator("#nurse-systolic")).to_be_enabled()


def fill(p, **values):
    for name, value in values.items():
        p.locator(f"#nurse-{name}").fill(value)


def calls(p, name):
    return p.evaluate("(n)=>window.__calls.filter(c=>c[0]===n)", name)


def submit(p, confirm_review=True):
    """C06.1 PD-07: the review dialog opens on every viewport; by default it is confirmed (the assertions that follow are
    unchanged). confirm_review=False leaves it open for the cases that inspect it."""
    p.get_by_role("button", name="Salva rilevazioni").click()
    if confirm_review:
        confirm(p)


def confirm(p):
    """Confirm the review dialog if it is open (an explicit action of a notice goes through the normal, reviewed submit)."""
    review = p.locator("dialog.nurse-review-dialog[open]")
    try:
        review.wait_for(state="visible", timeout=600)     # absent when validation stopped the submission
    except PlaywrightTimeout:                             # C06.1 FE-7: only the absence of the dialog is tolerated
        return
    review.get_by_role("button", name="Conferma registrazione").click()


def outcomes(p):
    expect(p.locator(".nurse-message")).to_be_visible()
    return p.locator(".nurse-message .nurse-outcomes li").all_inner_texts()


def values(p):
    return {name: p.locator(f"#nurse-{name}").input_value() for name in ("systolic", "diastolic", "heart", "saturation")}


def allergy(id, display, **extra):
    row = {"public_id": id, "display": display, "code": f"C-{id}", "assertion": "PRESENT", "status": "ACTIVE", "verification_status": "UNCONFIRMED",
           "verification_required": False, "source_encounter_invalidated": False, "assessment_encounter_invalidated": False,
           "replaces_public_id": None, "superseded_by_public_id": None, "is_current": True, "recorded_at": NEW}
    row.update(extra); return row


def panel(p):
    section = p.get_by_role("region", name="Allergie del paziente")
    expect(section).to_be_visible()
    return section


def case(p, key):
    if key == "C06.N04_GONE":
        p.evaluate("async()=>{const {mountNurse}=await import('/__nurse__.mjs');await mountNurse('encounter',{encounterError:'404'})}")
        alert = p.locator("main [role=alert]")
        expect(alert).to_contain_text("Attività non disponibile")
        expect(alert).to_contain_text("assegnazione")
        link = alert.get_by_role("link", name="Torna alle attività di oggi")
        assert link.get_attribute("href") == "/app/nurse/today"
        text = p.locator("main").inner_text()
        assert "Gaia" not in text and "Data di nascita" not in text and "data di nascita" not in text, text   # nothing disclosed (C06.1 R08 NEW-1: current wording)
        return {"text": alert.inner_text()}
    # ---------------------------------------------------------------- allergy panel (read-only, characterization)
    if key == "C06.N03_TIERS":
        mount(p, "encounter", {"allergies": [allergy("a1", "Penicillina", verification_status="CONFIRMED"), allergy("a2", "Lattice"),
                                             allergy("a3", "Arachidi", verification_required=True, source_encounter_invalidated=True)]})
        items = panel(p).locator("li").all_inner_texts()
        assert any("Penicillina" in t and "Allergia documentata e verificata" in t for t in items), items
        assert any("Lattice" in t and "Allergia documentata, non verificata" in t for t in items), items
        assert any("Arachidi" in t and "Da verificare" in t and "accesso clinico invalidato" in t for t in items), items
        expect(panel(p)).to_contain_text("richiedono valutazione del medico")
        return {"items": items}
    if key == "C06.N03_CHAIN_M3B":
        mount(p, "encounter", {"allergies": [allergy("a1", "Penicillina", status="SUPERSEDED", superseded_by_public_id="a2", is_current=False),
                                             allergy("a2", "Amoxicillina", status="ENTERED_IN_ERROR", replaces_public_id="a1", is_current=False)]})
        text = panel(p).inner_text()
        assert "Da rivalutare" in text and "ultima voce della catena annullata per errore" in text, text
        assert "Penicillina, corretta in Amoxicillina" in text, text
        assert "Nessuna allergia nota" not in text and "non disponibile" not in text, text
        return {"text": text}
    if key == "C06.N03_CHAIN_M3C":
        mount(p, "encounter", {"allergies": [allergy("a1", "Penicillina", status="SUPERSEDED", superseded_by_public_id="a2", is_current=False),
                                             allergy("a2", "Amoxicillina", replaces_public_id="a1", source_encounter_invalidated=True, verification_required=True)]})
        text = panel(p).inner_text()
        assert "Da rivalutare" in text and "correzione registrata in un accesso clinico invalidato" in text, text
        assert "Allergia documentata" not in text, text            # an invalidated correction is never «documentata»
        return {"text": text}
    if key == "C06.N03_NONE_UNAVAILABLE":
        mount(p, "encounter", {"allergies": [allergy("a1", None, assertion="KNOWN_ABSENT", code=None)]})
        expect(panel(p)).to_contain_text("Nessuna allergia nota.")
        mount(p, "encounter", {"allergies": []})
        expect(panel(p)).to_contain_text("Informazione sulle allergie non disponibile.")
        return {}
    if key == "C06.N03_NO_ACTIONS":
        mount(p, "encounter", {"scope": "CLINICAL_RECORD", "allergies": [
            allergy("a1", "Penicillina", verification_status="CONFIRMED"), allergy("a3", "Arachidi", verification_required=True),
            allergy("a4", "Ibuprofene", status="SUPERSEDED", superseded_by_public_id="a5", is_current=False),
            allergy("a5", "Ketoprofene", status="ENTERED_IN_ERROR", replaces_public_id="a4", is_current=False)]})
        controls = panel(p).locator("button, a, input, select, textarea, [role=button]").count()
        assert controls == 0, controls                              # no verify / correct / invalidate / resolve (A–D) for the Nurse
        names = [c[0] for c in p.evaluate("window.__calls")]
        assert not any(n in names for n in ("assessAssertion", "createClinicalAssertion", "correctObservation", "enterObservationInError")), names
        return {"controls": controls}
    # ---------------------------------------------------------------- C06 ADR-049 Rev2: one token per recorded parameter
    if key == "C06.N02_ALL_SAVED":
        editor(p); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("3 rilevazioni salvate correttamente")
        writes = calls(p, "createObservation"); issued = calls(p, "issueOperation")
        assert len(writes) == 3 and len(issued) == 3, (writes, issued)
        keys = [w[3] for w in writes]
        assert len(set(keys)) == 3 and all(k.startswith("op_") for k in keys), keys
        order = [c[0] for c in p.evaluate("window.__calls") if c[0] in ("issueOperation", "createObservation", "acknowledgeOperation")]
        assert order == ["issueOperation", "createObservation", "acknowledgeOperation"] * 3, order   # sequential, ack awaited
        assert values(p) == {"systolic": "", "diastolic": "", "heart": "", "saturation": ""}
        return {"keys": len(keys)}
    if key == "C06.N02_PARTIAL_REJECT":
        editor(p, {"writes": ["ok", "422:VALIDATION_ERROR"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        items = outcomes(p)
        assert items == ["Sistolica: salvata", "Diastolica: non salvata, rifiutata dal server", "Frequenza cardiaca: non inviata"], items
        assert len(calls(p, "createObservation")) == 2
        assert values(p) == {"systolic": "", "diastolic": "80", "heart": "70", "saturation": ""}, values(p)
        expect(p.get_by_role("button", name="Salva rilevazioni")).to_be_enabled()
        return {"items": items}
    if key == "C06.N02_RESUBMIT_NO_RESEND":
        editor(p, {"writes": ["ok", "422:VALIDATION_ERROR"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        outcomes(p); fill(p, diastolic="81"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("2 rilevazioni salvate correttamente")
        codes = [w[2]["clinical_code_public_id"] for w in calls(p, "createObservation")]
        assert codes == ["c-sys", "c-dia", "c-dia", "c-hr"], codes        # the saved systolic is never sent again
        return {"codes": codes}
    if key == "C06.N02_UNCERTAIN":
        editor(p, {"writes": ["ok", "lost"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        items = outcomes(p)
        assert items == ["Sistolica: salvata", "Diastolica: esito incerto, potrebbe essere stata salvata", "Frequenza cardiaca: non inviata"], items
        expect(p.get_by_role("button", name="Salva rilevazioni")).to_be_disabled()
        expect(p.get_by_role("button", name="Rileggi le rilevazioni")).to_be_visible()
        p.locator("form.nurse-vitals-form").evaluate("f=>f.requestSubmit()")
        for _ in range(4):                                                  # C06.1 FE-6 / IR-12: still no review after 1 s
            p.wait_for_timeout(250)
            assert p.locator("dialog.nurse-review-dialog").count() == 0
        assert len(calls(p, "createObservation")) == 2                    # nothing resent automatically
        return {"items": items}
    if key == "C06.N02_PENDING_ELSEWHERE":
        editor(p, {"issueConflictOnce": True}); fill(p, systolic="120", diastolic="80"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("altra scheda")
        expect(p.locator(".nurse-message")).to_contain_text("Nessun nuovo dato è stato inviato")
        expect(p.locator(".nurse-message")).to_be_focused()   # R07-R7: the blocked notice without an action is focused too
        items = outcomes(p)
        assert items == ["Sistolica: non inviata", "Diastolica: non inviata"], items
        assert len(calls(p, "issueOperation")) == 1 and not calls(p, "createObservation") and not calls(p, "cancelOperation")
        assert values(p)["systolic"] == "120" and values(p)["diastolic"] == "80"
        return {"items": items}
    if key == "C06.N02_COMPLETED_BEFORE":
        earlier = [{"operation_id": "op-earlier", "key": "op_earlier", "operation": "clinical.observation.create", "target_type": "Encounter",
                    "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:00:00Z"}]
        editor(p, {"pendingOps": earlier}); fill(p, heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("risulta già registrato")
        assert not calls(p, "createObservation") and not calls(p, "issueOperation")
        p.get_by_role("button", name="Registra come nuovo valore").click(); confirm(p)      # C06.1 PD-07: reviewed
        expect(p.locator(".nurse-message")).to_contain_text("1 rilevazione salvata correttamente")
        acks = [c[1] for c in calls(p, "acknowledgeOperation")]
        assert acks[0] == "op-earlier" and len(calls(p, "createObservation")) == 1, acks
        return {"acks": acks}
    if key == "C06.N02_UNBLOCK_EDITED":
        earlier = [{"operation_id": "op-earlier", "key": "op_earlier", "operation": "clinical.observation.create", "target_type": "Encounter",
                    "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:00:00Z"}]
        editor(p, {"pendingOps": earlier}); fill(p, heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("risulta già registrato")
        fill(p, heart="75")                                  # edited after the notice: the action must send what is on screen
        p.get_by_role("button", name="Registra come nuovo valore").click(); confirm(p)      # C06.1 PD-07: reviewed
        expect(p.locator(".nurse-message")).to_contain_text("1 rilevazione salvata correttamente")
        sent = [w[2]["value_numeric"] for w in calls(p, "createObservation")]
        assert sent == [75], sent
        return {"sent": sent}
    if key == "C06.N02_UNBLOCK_MOBILE_REVIEW":
        earlier = [{"operation_id": "op-earlier", "key": "op_earlier", "operation": "clinical.observation.create", "target_type": "Encounter",
                    "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:00:00Z"}]
        p.set_viewport_size({"width": 390, "height": 844})
        editor(p, {"pendingOps": earlier}); fill(p, heart="70"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni"); review.get_by_role("button", name="Conferma registrazione").click()
        expect(p.locator(".nurse-message")).to_contain_text("risulta già registrato")
        p.get_by_role("button", name="Registra come nuovo valore").click()
        expect(review).to_be_visible()                       # the explicit action is reviewed again on a phone
        assert not calls(p, "createObservation")
        review.get_by_role("button", name="Conferma registrazione").click()
        expect(p.locator(".nurse-message")).to_contain_text("1 rilevazione salvata correttamente")
        return {"writes": len(calls(p, "createObservation"))}
    if key == "C06.N02_A11Y_NOTICE":
        earlier = [{"operation_id": "op-earlier", "key": "op_earlier", "operation": "clinical.observation.create", "target_type": "Encounter",
                    "target_public_id": "e1", "status": "COMPLETED", "created_at": "2026-11-08T09:00:00Z"}]
        editor(p, {"pendingOps": earlier})
        p.evaluate("""()=>{window.__inserted=[];new MutationObserver(ms=>{for(const m of ms)for(const n of m.addedNodes)
          if(n.classList&&n.classList.contains('nurse-message'))window.__inserted.push({list:!!n.querySelector('.nurse-outcomes'),
          action:!!n.querySelector('button')})}).observe(document.querySelector('form.nurse-vitals-form'),{childList:true})}""")
        fill(p, heart="70"); submit(p)
        action = p.get_by_role("button", name="Registra come nuovo valore"); expect(action).to_be_focused()
        described = p.evaluate("()=>{const id=document.activeElement.getAttribute('aria-describedby');const n=id&&document.getElementById(id);return n?n.textContent:''}")
        assert "Frequenza cardiaca: non inviata" in described and "risulta già registrato" in described, described
        inserted = p.evaluate("window.__inserted")
        assert inserted == [{"list": True, "action": True}], inserted        # inserted once, already complete (live region)
        action.click(); confirm(p)                                            # C06.1 PD-07: reviewed
        expect(p.locator(".nurse-message")).to_contain_text("1 rilevazione salvata correttamente")
        assert p.evaluate("document.activeElement !== document.body"), "focus lost after the explicit action"
        return {"inserted": inserted}
    if key == "C06.N05_FEEDBACK_VISIBLE":
        # C06-BQ-01/02 (real Chrome, 1076x466 CSS px): on a non-compact viewport the outcome notice was prepended above the
        # fold and the busy Save button dropped focus to <body>. Every outcome notice must be focused and on screen.
        p.set_viewport_size({"width": 1076, "height": 466})

        def shown(expected):
            notice = p.locator(".nurse-message")
            expect(notice).to_contain_text(expected)
            state = p.evaluate("""()=>{const n=document.querySelector('.nurse-message');const r=n.getBoundingClientRect();
              return {focused:n.contains(document.activeElement)&&document.activeElement!==document.body,
                      body:document.activeElement===document.body,top:r.top,bottom:r.bottom,vh:innerHeight}}""")
            assert state["focused"] and not state["body"], state
            assert state["top"] >= 0 and state["top"] < state["vh"], state         # the notice starts inside the viewport
            return state

        editor(p, {"writes": ["ok", "422:VALIDATION_ERROR"]})
        p.get_by_role("button", name="Salva rilevazioni").scroll_into_view_if_needed(); submit(p)
        empty = shown("Inserisci almeno un parametro")
        assert not calls(p, "createObservation")
        fill(p, heart="70"); p.get_by_role("button", name="Salva rilevazioni").scroll_into_view_if_needed(); submit(p)
        saved = shown("1 rilevazione salvata correttamente")
        fill(p, saturation="97"); p.get_by_role("button", name="Salva rilevazioni").scroll_into_view_if_needed(); submit(p)
        refused = shown("non salvata, rifiutata dal server")
        return {"empty": empty, "saved": saved, "refused": refused}
    if key == "C06.N02_UI_ERROR_AFTER_SAVE":
        editor(p, {"writes": ["nodata", "ok"]}); fill(p, systolic="120", diastolic="80"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("2 rilevazioni salvate correttamente")
        assert len(calls(p, "createObservation")) == 2                       # a UI failure after a save never aborts the batch
        return {}
    if key == "C06.N02_MIDBATCH_WORDING":
        editor(p, {"issueConflictAt": 2}); fill(p, systolic="120", diastolic="80"); submit(p)
        items = outcomes(p)
        assert items == ["Sistolica: salvata", "Diastolica: non inviata"], items
        text = p.locator(".nurse-message").inner_text()
        assert "Nessun nuovo dato è stato inviato" not in text and "Nessun dato è stato inviato" not in text, text   # R03 CS-N3
        assert "indicate come «salvata» sono registrate" in text, text
        assert "Pressione arteriosa registrata solo in parte" in text, text                                              # R03 CS-N4
        return {"text": text}
    if key == "C06.N02_RESUME_CHECK":
        editor(p, {"writes": ["ok", "422:VALIDATION_ERROR"]}); fill(p, systolic="120", diastolic="80"); submit(p)
        outcomes(p); fill(p, diastolic="130"); submit(p)                       # R03 CS-N2: the existing rule, against the saved systolic
        expect(p.locator("#nurse-diastolic, #nurse-systolic").first).to_be_visible()
        assert len(calls(p, "createObservation")) == 2, calls(p, "createObservation")
        assert p.evaluate("[...document.querySelectorAll('#nurse-systolic,#nurse-diastolic')].some(f=>f.validationMessage.includes('maggiore'))")
        fill(p, diastolic="81"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("1 rilevazione salvata correttamente")
        return {"writes": len(calls(p, "createObservation"))}
    if key == "C06.N02_REREAD_GONE":
        editor(p, {"writes": ["lost"], "encounterErrorAfter": 1}); fill(p, heart="70"); submit(p)
        p.get_by_role("button", name="Rileggi le rilevazioni").click()
        expect(p.locator(".nurse-message")).to_contain_text("non è più disponibile")                                    # R03 CS-N5
        expect(p.locator(".nurse-message")).not_to_contain_text("connessione")
        return {}
    if key == "C06.N02_SESSION_WORDING":
        editor(p, {"writes": ["401:AUTHENTICATION_REQUIRED"]}); fill(p, heart="70"); submit(p)
        text = p.locator(".nurse-message").inner_text()
        assert "restano nel modulo" not in text and "accedi di nuovo" in text.lower(), text                                      # R03 CS-N9
        return {"text": text}
    if key == "C06.N02_ACK_RETRY":
        editor(p, {"ackFailures": 2}); fill(p, systolic="120", diastolic="80"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("2 rilevazioni salvate correttamente")
        assert len(calls(p, "createObservation")) == 2
        acks = [c[1] for c in calls(p, "acknowledgeOperation")]
        assert acks.count("op-1") == 3, acks       # failed, retried once, then acknowledged as this batch's own saved reading
        return {"acks": acks}
    if key == "C06.N02_REVOKED":
        editor(p, {"writes": ["404:RESOURCE_NOT_FOUND"]}); fill(p, heart="70"); submit(p)
        items = outcomes(p)
        assert items == ["Frequenza cardiaca: non salvata, rifiutata dal server"], items
        expect(p.locator(".nurse-message")).to_contain_text("assegnazione")
        assert values(p)["heart"] == "70"
        return {"items": items}

    # C051-N-01 (High): the latest definitive value was entered in error; the older FINAL value must not appear as current.
    if key == "C06.N01_EIE":
        rows = build(p, [SYS, DIA_OLD, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"status": "ENTERED_IN_ERROR", "is_current": False}]])
        mount(p, "encounter", {"observations": rows})
        items = recent(p)
        assert any("Pressione sistolica" in t for t in items), items
        assert not any("Pressione diastolica" in t for t in items), items          # neither 95 (invalidated) nor 82 (history)
        assert any("Nessun valore definitivo corrente per Pressione diastolica" in t for t in notices(p)), notices(p)
        expect(p.locator(".nurse-recent")).not_to_contain_text("82")
        return {"items": items}
    # The access holding the latest value was invalidated as a whole.
    if key == "C06.N01_ENC":
        rows = build(p, [SYS, DIA_OLD, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"encounter_invalidated": True, "is_current": False, "encounter_public_id": "e9"}]])
        mount(p, "encounter", {"observations": rows})
        items = recent(p)
        assert not any("Pressione diastolica" in t for t in items), items
        assert any("l'accesso in cui era stato registrato" in t for t in notices(p)), notices(p)
        return {"items": items}
    # A preliminary value newer than the invalidated one stays listed and marked; the older FINAL does not come back.
    if key == "C06.N01_PRELIM":
        rows = build(p, [SYS, DIA_OLD, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"status": "ENTERED_IN_ERROR", "is_current": False}],
                         ["d2", "DIA", "Pressione diastolica", "88", LATER, {"status": "PRELIMINARY"}]])
        mount(p, "encounter", {"observations": rows})
        dia = [t for t in recent(p) if "Pressione diastolica" in t]
        assert len(dia) == 1 and "88" in dia[0] and "Preliminare" in dia[0], dia
        assert notices(p), "the preliminary value does not replace the invalidated definitive one"
        return {"items": dia}
    # A valid correction is the current value; the corrected original is not listed and no notice appears.
    if key == "C06.N01_CORRECTED":
        rows = build(p, [SYS, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"superseded_by_public_id": "d2", "is_current": False}],
                         ["d2", "DIA", "Pressione diastolica", "90", NEW, {"status": "CORRECTED", "replaces_public_id": "d1"}]])
        mount(p, "encounter", {"observations": rows})
        dia = [t for t in recent(p) if "Pressione diastolica" in t]
        assert len(dia) == 1 and "90" in dia[0], dia
        assert not notices(p), notices(p)
        return {"items": dia}
    # Correction chain whose last link was entered in error: no current value, the original and the older value stay out.
    if key == "C06.N01_CHAIN":
        rows = build(p, [SYS, DIA_OLD, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"superseded_by_public_id": "d2", "is_current": False}],
                         ["d2", "DIA", "Pressione diastolica", "90", NEW, {"status": "ENTERED_IN_ERROR", "replaces_public_id": "d1", "is_current": False}]])
        mount(p, "encounter", {"observations": rows})
        assert not any("Pressione diastolica" in t for t in recent(p)), recent(p)
        assert len([t for t in notices(p) if "Pressione diastolica" in t]) == 1, notices(p)
        return {}
    # No previous value at all: the notice alone, no invented value.
    if key == "C06.N01_NONE":
        rows = build(p, [SYS, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"status": "ENTERED_IN_ERROR", "is_current": False}]])
        mount(p, "encounter", {"observations": rows})
        assert not any("Pressione diastolica" in t for t in recent(p)), recent(p)
        assert len(notices(p)) == 1, notices(p)
        return {}
    # The «last update» line never reports the date of a value that is not current.
    if key == "C06.N01_ALL_INVALID":
        rows = build(p, [["d1", "DIA", "Pressione diastolica", "95", NEW, {"status": "ENTERED_IN_ERROR", "is_current": False}]])
        mount(p, "encounter", {"observations": rows})
        text = p.locator(".nurse-last-update").inner_text()
        assert text != "Nessuna rilevazione registrata in questo accesso." and "Nessun valore attuale" in text, text      # R03 CS-N8
        return {"last_update": text}
    if key == "C06.N01_LAST_UPDATE":
        rows = build(p, [DIA_OLD, ["d1", "DIA", "Pressione diastolica", "95", NEW, {"status": "ENTERED_IN_ERROR", "is_current": False}]])
        mount(p, "encounter", {"observations": rows})
        expect(p.locator(".nurse-last-update")).not_to_contain_text("01/11/2026")
        assert not recent(p), recent(p)
        return {"last_update": p.locator(".nurse-last-update").inner_text()}
    if key == "C06.N06_PAGE_HEADING":
        # C06-A11Y-01 (axe page-has-heading-one on every Nurse encounter route; real Chrome: #route-status stays empty because
        # followLateHeading waits for an h1 that never comes). The encounter route has exactly one page h1 (screen-reader
        # only: the visible title and its look are unchanged) and heading levels never skip; the activity detail embedded in
        # «Oggi» keeps the page's own h1 (one h1, no skip there either: the first fix attempt broke this, axe heading-order).
        levels = "()=>[...document.querySelectorAll('main h1,main h2,main h3,main h4,main h5,main h6')].filter(h=>h.getClientRects().length).map(h=>Number(h.tagName[1]))"
        def ordered(seq):
            return bool(seq) and seq[0] == 1 and all(b <= a + 1 for a, b in zip(seq, seq[1:]))
        mount(p, "encounter")
        heading = p.locator("main h1")
        expect(heading).to_have_count(1)
        expect(heading).to_have_text("Attività infermieristica: Rilevazione parametri")
        box = heading.bounding_box()
        assert box and box["width"] <= 1 and box["height"] <= 1, box                      # visually hidden (.sr-only)
        expect(p.locator("main .nurse-detail > h2")).to_have_text("Rilevazione parametri")  # the visible title is untouched
        encounter = p.evaluate(levels)
        assert ordered(encounter), encounter
        mount(p, "today", {"startsAt": p.evaluate("()=>new Date().toISOString()")})
        p.get_by_role("button", name="Apri attività").first.click()
        expect(p.locator("main .nurse-detail")).to_be_visible()
        today = p.evaluate(levels)
        assert today.count(1) == 1 and ordered(today), today
        return {"encounter": encounter, "today": today}
    if key == "C06.N06_ERROR_AFTER_SUCCESS":
        # C06 R07-R5: a reload after an earlier success (here: «Avvia accesso», onStarted → load()) answers the masked 404.
        # The router's late-heading observer has already disconnected, so the page itself must not leave the stale
        # screen-reader h1 «Attività infermieristica: …» next to the error, and the error heading becomes the single h1.
        mount(p, "encounter", {"status": "PLANNED", "encounterErrorAfter": 1})
        expect(p.locator("main h1")).to_have_text("Attività infermieristica: Rilevazione parametri")
        p.get_by_role("button", name="Avvia accesso").click()
        expect(p.locator("main .service-error--missing")).to_be_visible()
        heading = p.locator("main h1")
        expect(heading).to_have_count(1)
        expect(heading).to_have_text("Attività non disponibile")
        assert p.locator("main .service-error--missing h2").count() == 0
        return {"h1": heading.inner_text()}
    # ================================================================ C06.1
    if key in C061_PA:
        # EXT-C06-01: the batch summary states only what each reading's own outcome proves (2nd and 3rd operation included).
        writes, expected, forbidden = C061_PA[key]
        editor(p, {"writes": writes}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        outcomes(p)
        text = p.locator(".nurse-message").inner_text()
        for phrase in expected:
            assert phrase in text, (phrase, text)
        for phrase in forbidden + ["non risultano salvate", "le altre non sono state inviate"]:
            assert phrase not in text, (phrase, text)
        return {"text": text}
    if key in ("C061.REVIEW_DESKTOP", "C061.REVIEW_MOBILE"):
        # PD-07: the review step on every viewport, with patient, access, parameters, values and units; «Torna ai campi» is safe.
        if key == "C061.REVIEW_MOBILE":
            p.set_viewport_size({"width": 390, "height": 844})
        editor(p); fill(p, systolic="120", diastolic="80", saturation="97"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_be_visible()
        text = review.inner_text()
        for phrase in ("Gaia QA", "Data di nascita 12/03/1984", "Rilevazione parametri · Visita demo", "Sede demo", "Sistolica", "120 mmHg",
                       "Diastolica", "80 mmHg", "Saturazione", "97 %", "Torna ai campi", "Conferma registrazione"):
            assert phrase in text, (phrase, text)
        box = review.bounding_box(); vw = p.evaluate("innerWidth")
        assert box["x"] >= 0 and box["x"] + box["width"] <= vw + 1, (box, vw)            # no horizontal overflow
        # C06.1 browser QA (c061-rc1, 823 px): the title must not touch the dialog edge on the desktop layout either.
        title = review.locator("#nurse-review-title").bounding_box()
        assert title["x"] - box["x"] >= 12 and title["y"] - box["y"] >= 8, (title, box)
        review.get_by_role("button", name="Torna ai campi").click()
        expect(review).to_be_hidden()
        assert not calls(p, "issueOperation") and not calls(p, "createObservation")       # nothing sent
        assert values(p) == {"systolic": "120", "diastolic": "80", "heart": "", "saturation": "97"}
        submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("3 rilevazioni salvate correttamente")
        return {"text": text}
    if key == "C061.NO_AUTO_OPEN":
        # PD-07 (FE-64): no activity, encounter or dossier is opened before the Nurse chooses one.
        now = p.evaluate("()=>new Date().toISOString()")
        mount(p, "today", {"startsAt": now})
        expect(p.locator(".nurse-empty-detail")).to_contain_text("Seleziona un’attività")
        assert not calls(p, "getEncounter") and not calls(p, "getDossier"), p.evaluate("window.__calls")
        p.locator(".nurse-pending").get_by_role("button", name="Apri attività di Gaia QA", exact=False).click()
        expect(p.locator(".nurse-detail")).to_be_visible()
        assert len(calls(p, "getEncounter")) == 1 and len(calls(p, "getDossier")) == 1
        return {}
    if key == "C061.HOMONYMS":
        # PD-12: two patients of the Nurse's own list with the same name and birth date are flagged and told apart.
        twin_a = {"public_id": "p-a", "display_name": "Mario Rossi", "date_of_birth": "1950-05-05"}
        twin_b = {"public_id": "p-b", "display_name": "Mario Rossi", "date_of_birth": "1950-05-05"}
        other = {"public_id": "p-c", "display_name": "Anna Lunghissimonomecognome Della Valle Di Sopra", "date_of_birth": "1950-05-05"}
        now = p.evaluate("()=>Date.now()")
        at = lambda s_: p.evaluate("(ms)=>new Date(ms).toISOString()", now + s_ * 1000)
        mount(p, "today", {"codes": CODES, "encounterList": [{"id": "e-a", "patient": twin_a, "startsAt": at(0)},
                                                             {"id": "e-b", "patient": twin_b, "startsAt": at(1), "service": "Medicazione"},
                                                             {"id": "e-c", "patient": other, "startsAt": at(2)}]})
        pending = p.locator(".nurse-pending")
        expect(pending.locator(".nurse-homonym")).to_have_count(2)
        names = [b.get_attribute("aria-label") for b in pending.get_by_role("button").all()]
        assert len(set(names)) == 3 and all("data di nascita" in n and "ore" in n for n in names), names    # distinguishable names
        assert any("Medicazione" in n for n in names), names                                      # same minute: the service tells them apart
        assert not any("Anna" in n and "Omonimo" in n for n in names)
        assert sum(1 for n in names if n.endswith(", omonimo")) == 2 and not any("Anna" in n and "omonimo" in n for n in names), names  # A11Y-3
        pending.get_by_role("button").nth(1).click()
        detail = p.locator(".nurse-detail")
        expect(detail.locator(".nurse-homonym-note")).to_contain_text("Omonimo tra le tue attività")
        expect(detail.locator(".nurse-patient-banner")).to_contain_text("Medicazione")
        expect(p.locator("#nurse-systolic")).to_be_enabled()
        fill(p, heart="70"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_contain_text("Omonimo tra le tue attività")
        expect(review).to_contain_text("Medicazione")
        described = review.evaluate("d=>(d.getAttribute('aria-describedby')||'').split(' ').filter(Boolean).map(id=>document.getElementById(id)?.textContent||'').join(' | ')")
        assert "Mario Rossi" in described and "Omonimo tra le tue attività" in described, described     # A11Y-3
        review.get_by_role("button", name="Torna ai campi").click()
        dossiers = [c[1] for c in calls(p, "getDossier")]
        assert dossiers == ["p-b"], dossiers                                         # only the chosen patient's data was read
        return {"names": names}
    if key == "C061.STALE_SWITCH":
        # PD-12: a late answer for the previously chosen activity never replaces the activity chosen afterwards.
        a = {"public_id": "p-a", "display_name": "Mario Rossi", "date_of_birth": "1950-05-05"}
        b = {"public_id": "p-b", "display_name": "Luisa Bianchi", "date_of_birth": "1961-01-01"}
        now = p.evaluate("()=>Date.now()")
        at = lambda s_: p.evaluate("(ms)=>new Date(ms).toISOString()", now + s_ * 1000)
        mount(p, "today", {"codes": CODES, "delays": {"e-a": 600}, "encounterList": [{"id": "e-a", "patient": a, "startsAt": at(0)},
                                                                                    {"id": "e-b", "patient": b, "startsAt": at(1)}]})
        pending = p.locator(".nurse-pending")
        pending.get_by_role("button", name="Apri attività di Mario Rossi", exact=False).click()
        pending.get_by_role("button", name="Apri attività di Luisa Bianchi", exact=False).click()
        banner = p.locator(".nurse-detail .nurse-patient-banner")
        expect(banner).to_contain_text("Luisa Bianchi")
        p.wait_for_timeout(900)                                                          # the late answer for Mario arrives
        expect(banner).to_contain_text("Luisa Bianchi")
        assert "Mario Rossi" not in p.locator("#nurse-activity-detail").inner_text()
        assert [c[1] for c in calls(p, "getDossier")] == ["p-b"]
        return {}
    if key == "C061.PATIENT_MISMATCH":
        mount(p, "encounter", {"codes": CODES, "dossierPatientId": "p-other"})
        expect(p.locator("main .alert--danger")).to_contain_text("non corrispondono al paziente")
        assert p.locator("#nurse-systolic").count() == 0 and p.locator(".nurse-recent").count() == 0
        return {}
    if key == "C061.PRESSURE_SPLIT":
        # PD-09: one current systolic and no diastolic in this access: prudential warning, no pairing, in the editor and review.
        rows = build(p, [["s1", "8480-6", "Pressione sistolica", "120", NEW], ["h1", "8867-4", "Frequenza cardiaca", "70", NEW, {"unit_code": "bpm"}],
                         ["d-other", "8462-4", "Pressione diastolica", "80", NEW, {"encounter_public_id": "other"}]])
        editor(p, {"observations": rows})
        note = p.locator(".nurse-pressure-check [role=note]")
        expect(note).to_contain_text("1 valore di pressione sistolica e 0 di diastolica")
        assert "storico" not in note.inner_text() and "medico responsabile" in note.inner_text()      # CS-5: an action the Nurse can take
        options = p.locator("#nurse-extra-code option").all_inner_texts()
        assert not any("sistolica" in o.lower() or "diastolica" in o.lower() for o in options), options   # CS-14
        fill(p, systolic="121", diastolic="79"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_contain_text("non è possibile stabilire con certezza quali coppie siano complete")
        review.get_by_role("button", name="Torna ai campi").click()
        assert not calls(p, "createObservation")
        return {"note": note.inner_text()}
    if key == "C061.PRESSURE_EXISTING":
        rows = build(p, [["s1", "8480-6", "Pressione sistolica", "120", NEW], ["d1", "8462-4", "Pressione diastolica", "80", NEW]])
        editor(p, {"observations": rows})
        assert p.locator(".nurse-pressure-check [role=note]").count() == 0           # balanced: no split warning
        fill(p, systolic="121", diastolic="79"); submit(p, confirm_review=False)
        expect(p.get_by_role("dialog", name="Controlla le rilevazioni")).to_contain_text("sono già registrati valori di pressione arteriosa")
        return {}
    if key == "C061.NO_RESTORE_401":
        # C06.1 closure (user decision on BQ-06, EXT-C061-01/02/03): values not sent when the session expired are NOT kept
        # and NOT offered back after the new sign-in; the safety assertions of the former C061.DRAFT_401 are kept.
        editor(p, {"writes": ["ok", "401:SESSION_EXPIRED"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("Sessione scaduta")
        assert "Diastolica: non salvata, sessione scaduta" in outcomes(p)                    # FE-9: not «rifiutata dal server»
        stored = p.evaluate("()=>[localStorage.length, sessionStorage.length]")
        assert stored == [0, 0], stored                                                    # nothing persisted
        writes = p.evaluate("window.__writesTotal")
        editor(p)                                                                          # same account, same access, after sign-in
        assert values(p) == {"systolic": "", "diastolic": "", "heart": "", "saturation": ""}, values(p)
        expect(p.locator(".nurse-message")).to_have_count(0)                               # no «ripristinati» notice
        assert "ripristinat" not in p.locator("main").inner_text()
        assert p.evaluate("window.__writesTotal") == writes                                 # nothing sent automatically
        # CS-7 / EXT-C061-03: the systolic saved before the expiry is never used to complete a pair after the sign-in.
        fill(p, diastolic="80"); submit(p, confirm_review=False)
        expect(p.get_by_role("dialog", name="Controlla le rilevazioni")).to_have_count(0)
        assert "entrambi i valori" in p.locator("#nurse-systolic").evaluate("e=>e.validationMessage"), "pair not required"
        assert p.evaluate("window.__writesTotal") == writes
        return {}
    if key == "C061.NO_RESTORE_TOKEN_401":
        # Former C061.DRAFT_TOKEN_401 (FE-7(d)): a 401 on the token request of the 2nd reading; nothing comes back.
        editor(p, {"issueErrorAt": [2, "401:SESSION_EXPIRED"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_be_visible()
        writes = p.evaluate("window.__writesTotal")
        editor(p)
        assert values(p) == {"systolic": "", "diastolic": "", "heart": "", "saturation": ""}, values(p)
        expect(p.locator(".nurse-message")).to_have_count(0)
        assert p.evaluate("window.__writesTotal") == writes
        return {}
    if key == "C061.NO_RESTORE_EXTRA":
        # Former C061.DRAFT_EXTRA: an extra parameter, its code and unit are not kept either (notes are disabled in this
        # fixture catalog, review R11 F5).
        codes = CODES + [{"public_id": "c-temp", "category": "VITAL", "code": "8310-5", "display": "Temperatura corporea"}]
        editor(p, {"codes": codes, "writes": ["401:SESSION_EXPIRED"]})
        p.locator("details.nurse-more-vitals summary").click()
        p.select_option("#nurse-extra-code", "c-temp"); p.fill("#nurse-extra-value", "37.2"); p.fill("#nurse-extra-unit", "Cel")
        submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("Sessione scaduta")
        editor(p, {"codes": codes})
        assert p.input_value("#nurse-extra-code") == "" and p.input_value("#nurse-extra-value") == "" and p.input_value("#nurse-extra-unit") == ""
        expect(p.locator(".nurse-message")).to_have_count(0)
        return {}
    if key == "C061.UNSENT_VALUES_PREDICATE":
        # Replaces C061.DRAFT_ROUTE_RECONCILE (no draft state is left to reconcile): the session-expiry notice of the login
        # page is chosen from the values on screen; nothing is read into memory or storage.
        editor(p)
        probe = "async()=>(await import('/js/nurse-pages.mjs')).hasUnsentNurseValues()"
        assert p.evaluate(probe) is False
        fill(p, heart="70")
        assert p.evaluate(probe) is True
        fill(p, heart="", saturation="97")
        assert p.evaluate(probe) is True
        fill(p, saturation="")
        assert p.evaluate(probe) is False
        assert p.evaluate("async()=>Object.keys(await import('/js/nurse-pages.mjs')).filter(k=>/Draft/.test(k))") == []
        # Review R11 F1: only values that can become a reading count; a unit alone is not a reading.
        p.locator("details.nurse-more-vitals summary").click()
        p.fill("#nurse-extra-unit", "Cel")
        assert p.evaluate(probe) is False
        p.select_option("#nurse-extra-code", "c-hr"); p.fill("#nurse-extra-value", "70")
        assert p.evaluate(probe) is True
        submit(p)                                                                          # fully saved: value cleared, unit kept
        expect(p.locator(".nurse-message")).to_contain_text("salvata correttamente")
        assert p.input_value("#nurse-extra-value") == "" and p.input_value("#nurse-extra-unit") == "Cel"
        assert p.evaluate(probe) is False                                                  # no false «non registrati» notice
        return {}
    if key == "C061.PA_IN_PROGRESS":
        # CS-1: 409 IDEMPOTENCY_REQUEST_IN_PROGRESS may still commit: uncertain, never «non salvata».
        editor(p, {"writes": ["ok", "409:IDEMPOTENCY_REQUEST_IN_PROGRESS"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        items = outcomes(p)
        assert items[1] == "Diastolica: esito incerto, potrebbe essere stata salvata", items
        text = p.locator(".nurse-message").inner_text()
        assert "registrata solo in parte" not in text and "rifiutat" not in text, text
        return {"items": items}
    if key == "C061.PRESSURE_LIVE":
        # A11Y-1: the split warning that appears after a save is announced (live region), not a silent note.
        editor(p, {"writes": ["ok", "422:VALIDATION_ERROR"]}); fill(p, systolic="120", diastolic="80"); submit(p)
        box = p.locator(".nurse-pressure-check")
        expect(box).to_contain_text("1 valore di pressione sistolica e 0 di diastolica")
        assert box.get_attribute("role") == "status", box.get_attribute("role")
        return {}
    if key == "C061.PRESSURE_LIVE_BEFORE":
        # R06 A11Y-1 / R08 NEW-3: the live region exists (empty) before the first change after a save, not created with it.
        editor(p)
        box = p.locator(".nurse-pressure-check")
        assert box.get_attribute("role") == "status" and box.get_attribute("aria-live") == "polite", box.evaluate("b=>b.outerHTML")
        assert box.inner_text().strip() == ""
        return {}
    if key == "C061.REVIEW_FOCUS_SHORT":
        # R08 NEW-2 / R06 N1: on a short desktop viewport with long notes the safe action keeps the initial focus and both
        # actions stay reachable inside the viewport.
        p.set_viewport_size({"width": 1076, "height": 466})
        rows = build(p, [["s1", "8480-6", "Pressione sistolica", "120", NEW]])
        editor(p, {"observations": rows}); fill(p, systolic="121", diastolic="79", heart="70", saturation="97"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_be_visible()
        expect(review.get_by_role("button", name="Torna ai campi")).to_be_focused()      # not the scrolling body
        for name in ("Torna ai campi", "Conferma registrazione"):
            expect(review.get_by_role("button", name=name)).to_be_in_viewport()
        return {}
    if key == "C061.NO_RESTORE_REVIEW":
        # Replaces C061.DRAFT_RESTORED_CLEARED: after an expiry and a new sign-in the review never carries restore notes.
        editor(p, {"writes": ["ok", "401:SESSION_EXPIRED"]}); fill(p, systolic="120", diastolic="80", heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("Sessione scaduta")
        editor(p)
        fill(p, heart="71"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_be_visible()
        text = review.inner_text()
        assert "ripristinat" not in text and "salvata da sola" not in text, text
        return {}
    if key == "C061.NO_UNDEFINED_HALF":
        # EXT-C061-01 reachability: a non-pressure reading saved before the expiry (heart), then a 401. Nothing on the page
        # may present it as a half of the pressure («La undefined …»).
        editor(p, {"writes": ["ok", "401:SESSION_EXPIRED"]}); fill(p, heart="70", saturation="97"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("Sessione scaduta")
        editor(p)
        text = p.locator("main").inner_text()
        assert "undefined" not in text and "salvata da sola" not in text, text
        fill(p, heart="72"); submit(p, confirm_review=False)
        review = p.get_by_role("dialog", name="Controlla le rilevazioni")
        expect(review).to_be_visible()
        assert "undefined" not in review.inner_text() and "salvata da sola" not in review.inner_text(), review.inner_text()
        return {}
    if key == "C061.DOSSIER_NO_PATIENT":
        mount(p, "encounter", {"codes": CODES, "dossierNoPatient": True})                   # CS-12: fail closed
        expect(p.locator("main .alert--danger")).to_contain_text("non corrispondono al paziente")
        assert p.locator("#nurse-systolic").count() == 0
        return {}
    if key == "C061.HOMONYM_UNAVAILABLE":
        mount(p, "encounter", {"codes": CODES, "listError": True})                          # CS-11 / FE-8: not silent
        expect(p.locator(".nurse-homonym-note")).to_contain_text("Controllo omonimi non disponibile")
        expect(p.locator("#nurse-systolic")).to_be_enabled()
        return {}
    if key == "C061.NO_RESTORE_OTHER_ACCOUNT":
        # Former C061.DRAFT_OTHER_ACCOUNT, unchanged assertions: another account never sees the previous Nurse's values.
        editor(p, {"writes": ["401:SESSION_EXPIRED"]}); fill(p, heart="70"); submit(p)
        expect(p.locator(".nurse-message")).to_contain_text("Sessione scaduta")
        editor(p, {"user": "u-nurse-2", "userRole": "ur-nurse-2"})                          # another account signs in
        assert values(p)["heart"] == ""
        expect(p.locator(".nurse-message")).to_have_count(0)
        editor(p)                                                                          # and nothing comes back later
        assert values(p)["heart"] == ""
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
            page.route("**/__doctor__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=DOCTOR_FIXTURE))
            page.route("**/__nurse__.mjs", lambda route: route.fulfill(status=200, content_type="text/javascript", body=NURSE_FIXTURE))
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
