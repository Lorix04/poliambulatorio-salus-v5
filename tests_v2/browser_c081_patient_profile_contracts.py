"""C08.1 (C08-Q12): what the patient sees when the save of the own contacts meets another one. Production modules in a real Chromium,
the server answers are simulated (the server side is tests_v2/test_c081_patient_profile_concurrency.py)."""
from pathlib import Path
import argparse
import json, sys, traceback
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_f44_f45_contracts import server  # noqa: E402

OPEN = """async([status,code])=>{const {patientProfile}=await import('/js/patient-pages.mjs');
  window.__sent=[];window.__guard=null;const row={first_name:'Alba',last_name:'QA',date_of_birth:'1990-01-01',fiscal_code:null,email:'alba.qa@demo.example.com',phone:'06 1',address:'Via QA'};
  const portal={loadProfile:async()=>({...row}),updateProfile:async(v)=>{window.__sent.push(v);throw Object.assign(new Error('x'),{name:'ApiError',status,code})}};
  document.querySelector('#app').replaceChildren(patientProfile({portal,setLeaveGuard:(g)=>{window.__guard=g}}))}"""


def case(p, key):
    status, code, shown, absent = {"BUSY": (409, "LOCK_WAIT_TIMEOUT", "i recapiti non sono stati salvati", "altra scheda"),
                                   "STALE": (412, "PRECONDITION_FAILED", "sono stati modificati in un’altra scheda o sessione", "Recapiti aggiornati")}[key]
    p.evaluate(OPEN, [status, code])
    phone = p.locator("#profile-phone"); expect(phone).to_have_value("06 1"); phone.fill("06 2"); p.get_by_role("button", name="Salva modifiche").click()
    box = p.locator("form.patient-profile-primary > :is(.alert, .stale-data-alert)"); expect(box).to_have_count(1); expect(box).to_contain_text(shown); expect(box).not_to_contain_text(absent); expect(box).to_be_focused()
    p.wait_for_timeout(1500)                                    # nothing is sent again by itself, nothing typed is lost
    assert p.evaluate("()=>window.__sent.length") == 1 and p.evaluate("()=>window.__guard()") is True
    expect(phone).to_have_value("06 2"); expect(p.get_by_role("button", name="Salva modifiche")).to_be_enabled()


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); args = parser.parse_args()
    http = server(None); result, failed = {"case": args.case, "status": "FAIL"}, None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(); page = browser.new_context(locale="it-IT", timezone_id="Europe/Rome").new_page()
            page.set_default_timeout(4000); expect.set_options(timeout=4000)
            try:
                page.goto(f"http://127.0.0.1:{http.server_port}/__contract__"); case(page, args.case); result["status"] = "PASS"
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
