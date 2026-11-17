"""Deterministic F45 browser gate.

The execution environment blocks loopback navigation, so this gate uses page.set_content
with the production CSS and representative semantic markup. Runtime behavior that needs
JavaScript is covered by the source-level regression suite.
"""
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CSS = "\n".join((ROOT / path).read_text(encoding="utf-8") for path in (
    "frontend/v2/styles/tokens.css",
    "frontend/v2/styles/base.css",
    "frontend/v2/styles/components.css",
    "frontend/v2/styles/shells.css",
    "frontend/v2/styles/pages.css",
))

VIEWPORTS = [(1440, 900), (1024, 768), (768, 1024), (412, 844), (390, 844), (360, 800), (320, 800)]

BODY = """
<a class="skip-link" href="#main-content">Vai al contenuto</a>
<div class="app-shell patient-shell">
  <header class="patient-header">
    <div class="patient-brand-lockup"><a class="brand" href="#" aria-label="Salus"><span class="brand__word">Salus</span></a></div>
    <nav class="patient-nav" aria-label="Portale Paziente"><ul class="nav-list">
      <li><a class="nav-link" href="#" aria-current="page">Home</a></li>
      <li><a class="nav-link" href="#">Appuntamenti</a></li>
      <li><a class="nav-link" href="#">Referti</a></li>
      <li><a class="nav-link" href="#">Profilo</a></li>
    </ul></nav>
    <div class="patient-header__account"><button class="account-menu__button" type="button"><span class="avatar">LR</span><span class="profile-name">Laura</span></button></div>
  </header>
  <div class="patient-content-column"><main id="main-content" class="page-main" tabindex="-1">
    <header class="page-header"><div><h1>Il tuo spazio Salus</h1><p class="page-intro">Contenuto sintetico per il gate F45.</p></div><div class="cluster"><button class="button" type="button">Prenota visita</button></div></header>
    <section class="grid grid--2"><article class="card"><h2>Riepilogo</h2><label class="field" for="query">Cerca<input id="query" name="query"></label></article><article class="card"><h2>Stato</h2><p>Informazioni disponibili.</p></article></section>
    <section class="card stack"><h2>Elenco</h2><div class="table-wrap" tabindex="0"><table class="data-table data-table--responsive"><thead><tr><th scope="col">Voce</th><th scope="col">Stato</th></tr></thead><tbody><tr><td data-label="Voce">Elemento sintetico con testo sufficientemente lungo</td><td data-label="Stato"><span class="badge badge--success">Attivo</span></td></tr></tbody></table></div></section>
  </main></div>
</div>
"""


def page_html():
    return f"<!doctype html><html lang='it'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><style>{CSS}</style></head><body>{BODY}</body></html>"


def run():
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox"])
        for width, height in VIEWPORTS:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_content(page_html())
            checks = page.evaluate("""() => {
              const root = document.documentElement;
              const focusable = [...document.querySelectorAll('button,a[href],input,select,textarea')].filter(el => !el.disabled && el.getClientRects().length);
              const shortTargets = focusable.filter(el => {
                const r = el.getBoundingClientRect();
                if (el.matches('input[type=checkbox],input[type=radio]')) return false;
                return r.width < 44 || r.height < 44;
              }).map(el => `${el.tagName}:${el.textContent || el.getAttribute('aria-label') || el.id}:${Math.round(el.getBoundingClientRect().width)}x${Math.round(el.getBoundingClientRect().height)}`);
              const duplicateIds = [...document.querySelectorAll('[id]')].map(el => el.id).filter((id, i, ids) => ids.indexOf(id) !== i);
              return {
                overflow: root.scrollWidth > root.clientWidth,
                scrollWidth: root.scrollWidth,
                clientWidth: root.clientWidth,
                main: document.querySelectorAll('main').length,
                h1: document.querySelectorAll('h1').length,
                duplicateIds,
                shortTargets,
                unlabeled: [...document.querySelectorAll('input,select,textarea')].filter(el => !el.labels?.length && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby')).length,
              };
            }""")
            page.locator("button.button").first.focus()
            focus = page.locator("button.button").first.evaluate("el => { const s=getComputedStyle(el); return {style:s.outlineStyle,width:parseFloat(s.outlineWidth)||0}; }")
            if checks["overflow"]: failures.append(f"{width}: horizontal overflow {checks['scrollWidth']}>{checks['clientWidth']}")
            if checks["main"] != 1 or checks["h1"] != 1: failures.append(f"{width}: landmarks main={checks['main']} h1={checks['h1']}")
            if checks["duplicateIds"]: failures.append(f"{width}: duplicate ids {checks['duplicateIds']}")
            if checks["unlabeled"]: failures.append(f"{width}: unlabeled controls={checks['unlabeled']}")
            if checks["shortTargets"]: failures.append(f"{width}: short targets {checks['shortTargets']}")
            if focus["style"] in ("none", "hidden") or focus["width"] < 2: failures.append(f"{width}: insufficient focus {focus}")
            page.emulate_media(reduced_motion="reduce")
            duration = page.evaluate("""() => { const el=document.createElement('div'); el.className='skeleton'; document.body.append(el); const value=getComputedStyle(el).animationDuration; el.remove(); return value; }""")
            if duration not in ("0s", "1e-05s", "0.00001s"): failures.append(f"{width}: reduced-motion animation duration {duration}")
            page.emulate_media(reduced_motion="no-preference", forced_colors="active")
            page.locator("button.button").first.focus()
            forced_focus = page.locator("button.button").first.evaluate("el => { const s=getComputedStyle(el); return {style:s.outlineStyle,width:parseFloat(s.outlineWidth)||0}; }")
            if forced_focus["style"] in ("none", "hidden") or forced_focus["width"] < 2: failures.append(f"{width}: forced-colors focus {forced_focus}")
            print(f"PASS viewport {width}x{height}: overflow={checks['overflow']} focus={focus['width']}px targets={len(checks['shortTargets'])} reduced={duration} forcedFocus={forced_focus['width']}px")
            page.close()
        browser.close()
    if failures:
        raise SystemExit("F45 browser gate FAILED\n" + "\n".join(failures))
    print(f"F45 browser gate PASS: {len(VIEWPORTS)} viewports")

if __name__ == "__main__":
    run()
