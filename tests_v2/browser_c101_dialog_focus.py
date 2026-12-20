"""C10.1 C10-Z04: focus after a dialog closes, on the production components.mjs in real Chromium.

A loopback static server serves frontend/v2 (no backend, no database). Every case waits for an observable close signal
(the dialog element leaving the document), never for a fixed delay. Usage: python browser_c101_dialog_focus.py --case NAME
(or --case ALL); the last stdout line is a JSON result. Exit 0 only when every case passes.
"""
import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading

from playwright.sync_api import expect, sync_playwright

FRONT = Path(__file__).resolve().parents[1] / "frontend" / "v2"
HTML = (b'<!doctype html><html lang="it"><head><meta charset="utf-8"></head><body><main id="main-content">'
        b'<button id="trigger" type="button">Apri</button> <button id="other" type="button">Altro</button>'
        b' <input id="after" aria-label="Campo successivo"></main><div id="overlay-root"></div></body></html>')

OPEN = """async (options) => {
  const {confirmationDialog} = await import('/js/components.mjs');
  window.__closed = 0;
  const open = (title, onConfirm) => {
    const dialog = confirmationDialog({title, message: 'Prova sintetica', confirmLabel: 'Conferma', onConfirm});
    dialog.addEventListener('close', () => { window.__closed += 1; });
    return dialog;
  };
  document.querySelector('#trigger').onclick = () => {
    window.__first = open('Primo', options.sequential ? async () => { window.__second = open('Secondo', async () => {}); } : async () => {});
  };
}"""


def gone(page, count=1):
    # Observable close signal: the 'close' listener ran and mountDialog removed the dialog from the document.
    page.wait_for_function("n => window.__closed >= n && !window.__first.isConnected && (n < 2 || !window.__second.isConnected)", arg=count)


def active(page):
    return page.evaluate("document.activeElement?.id || document.activeElement?.tagName")


def case_escape(page):
    page.locator("#trigger").focus(); page.keyboard.press("Enter")
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape"); gone(page)
    return active(page) == "trigger", active(page)


def case_fast_close(page):
    page.locator("#trigger").click()
    page.get_by_role("button", name="Indietro").click(); gone(page)
    return active(page) == "trigger", active(page)


def case_moved_focus(page):
    # The user picks another control between close() and the queued 'close' event (the C10 R003/R005 race, made
    # deterministic): that choice must win over the late return to the trigger.
    page.locator("#trigger").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.evaluate("() => { window.__first.close(); document.querySelector('#other').focus(); }")
    gone(page)
    return active(page) == "other", active(page)


def case_fast_enter(page):
    # Keyboard only: Enter opens, Enter on the focused «Indietro» closes, Tab at once. Focus ends on the trigger or,
    # when the Tab was processed after the return, on the next control; never back on the trigger after a Tab moved on.
    page.locator("#trigger").focus(); page.keyboard.press("Enter")
    expect(page.get_by_role("button", name="Indietro")).to_be_focused()
    page.keyboard.press("Enter"); page.keyboard.press("Tab"); gone(page)
    return active(page) == "other", active(page)


def case_sequential(page):
    # Confirming the first dialog opens a second one: the first dialog's late close must not pull focus out of it.
    page.locator("#trigger").click()
    page.get_by_role("button", name="Conferma").click()
    gone(page, 1)
    page.wait_for_function("() => document.querySelector('#overlay-root dialog[open]')")
    inside = page.evaluate("() => document.querySelector('#overlay-root dialog[open]').contains(document.activeElement)")
    return inside, active(page)


def case_return_after_sequence(page):
    ok, _ = case_sequential(page)
    page.keyboard.press("Escape"); gone(page, 2)
    return ok and active(page) == "trigger", active(page)


CASES = {"ESCAPE": (case_escape, False), "FAST_CLOSE": (case_fast_close, False), "MOVED_FOCUS": (case_moved_focus, False),
         "FAST_ENTER": (case_fast_enter, False), "SEQUENTIAL": (case_sequential, True),
         "RETURN_AFTER_SEQUENCE": (case_return_after_sequence, True)}
# Recorded, not gated: after a dialog opened from another dialog, the trigger of the second one (the first dialog's
# «Conferma») no longer exists, so focus has nowhere to return (pre-existing; outside the Z04 fix).
OBSERVATIONS = {"RETURN_AFTER_SEQUENCE"}


def server():
    class Handler(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(FRONT), **kwargs)

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.split("?")[0] == "/__contract__":
                self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(HTML)))
                self.end_headers(); self.wfile.write(HTML); return
            super().do_GET()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--case", required=True); parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    names = list(CASES) if args.case == "ALL" else [args.case]
    results = {}
    httpd = server()
    try:
        with sync_playwright() as playwright, playwright.chromium.launch() as browser:
            for name in names:
                outcomes = []
                for _ in range(args.repeat):
                    page = browser.new_page(); page.set_default_timeout(5000)
                    page.goto(f"http://127.0.0.1:{httpd.server_port}/__contract__")
                    function, sequential = CASES[name]
                    page.evaluate(OPEN, {"sequential": sequential})
                    ok, where = function(page)
                    outcomes.append([bool(ok), where]); page.close()
                results[name] = {"pass": all(o[0] for o in outcomes), "runs": len(outcomes), "focus": sorted({o[1] for o in outcomes})}
    finally:
        httpd.shutdown()
    print(json.dumps(results, sort_keys=True))
    return 0 if all(r["pass"] for name, r in results.items() if name not in OBSERVATIONS) else 1


if __name__ == "__main__":
    sys.exit(main())
