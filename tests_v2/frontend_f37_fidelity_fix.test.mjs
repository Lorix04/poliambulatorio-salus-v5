import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("F37 fidelity pass keeps API-bound token fields while restoring mockup guidance", async () => {
  const auth = await read("../frontend/v2/js/auth-pages.mjs");
  assert.match(auth, /Codice di attivazione/);
  assert.match(auth, /Codice ricevuto/);
  assert.match(auth, /Dopo l’attivazione dovrai accedere nuovamente/);
  assert.match(auth, /Dopo aver impostato una nuova password/);
  assert.match(auth, /identity\.activate\(token\.input\.value, password\.input\.value\)/);
  assert.match(auth, /identity\.resetPassword\(token\.input\.value, password\.input\.value\)/);
});

test("F37 fidelity pass exposes inline password instructions and labeled visibility toggles", async () => {
  const auth = await read("../frontend/v2/js/auth-pages.mjs");
  assert.match(auth, /auth-password-rules--inline/);
  assert.match(auth, /Meglio se con lettere, numeri e simboli/);
  assert.match(auth, /Puoi usare spazi e caratteri Unicode/);
  assert.match(auth, /auth-control__action--labeled/);
  assert.match(auth, /aria-describedby/);
});

test("F37 recovery and reset companions are stateful instead of showing premature success", async () => {
  const auth = await read("../frontend/v2/js/auth-pages.mjs");
  assert.match(auth, /dataset: \{ state: "initial" \}/);
  assert.match(auth, /companion\.dataset\.state = "success"/);
  assert.match(auth, /companion\.hidden = false/);
  assert.match(auth, /hidden: true/);
  assert.match(auth, /card\.hidden = true/);
  assert.match(auth, /layout\.dataset\.state = "success"/);
  assert.match(auth, /Richiesta ricevuta/);
  assert.match(auth, /Password aggiornata/);
  assert.match(auth, /Vai al login/);
});

test("F37 fidelity CSS restores reference-scale branding, artwork and responsive collapse", async () => {
  const css = await read("../frontend/v2/styles/authentication.css");
  for (const selector of [
    ".auth-header__brand--standard", ".auth-artwork--staff", ".auth-story__shield",
    ".auth-artwork--administration", ".auth-password-rules--inline", ".auth-action-info",
  ]) assert.match(css, new RegExp(selector.replaceAll(".", "\\.")));
  assert.match(css, /auth-artwork--staff\{[^}]*grid-column:2 \/ 4/);
  assert.match(css, /auth-artwork--administration\{[^}]*grid-column:2 \/ 4/);
  assert.match(css, /@media\(max-width:63\.99rem\)/);
  assert.match(css, /\.auth-story,.auth-artwork\{display:none\}/);
});

test("F37 fidelity correction restores reference footer, assistance and text-link details", async () => {
  const [auth, shells, icons] = await Promise.all([
    read("../frontend/v2/js/auth-pages.mjs"),
    read("../frontend/v2/js/shells.mjs"),
    read("../frontend/v2/js/icons.mjs"),
  ]);
  assert.match(shells, /auth-footer__locale/);
  assert.match(shells, /Lingua: Italiano/);
  assert.match(auth, /context === "administration".*icon\("info"\)/s);
  assert.match(auth, /auth-back-link--text/);
  assert.match(icons, /"check"/);
});

test("F37 fidelity correction locks action surfaces to one stage row and reference-scale geometry", async () => {
  const css = await read("../frontend/v2/styles/authentication.css");
  assert.match(css, /auth-shell--activate \.auth-stage.*grid-template-rows/s);
  assert.match(css, /auth-shell--recovery \.auth-action-layout\{min-height:41\.4rem\}/);
  assert.match(css, /auth-shell--reset \.auth-action-layout--reset\{[^}]*width:min\(39rem/s);
  assert.match(css, /auth-action-layout--reset\{[^}]*grid-template-columns:minmax\(0,1fr\)/s);
  assert.match(css, /auth-shell--administration\.auth-shell--login \.auth-main\{transform:translateX\(-2rem\)\}/);
  assert.match(css, /auth-shell--patient\.auth-shell--login \.auth-header__brand--standard\{transform:translateY\(2\.55rem\)\}/);
});

test("F37 final fidelity pass includes the remaining Staff facade brand and tapered Administration plane", async () => {
  const [shells, css] = await Promise.all([
    read("../frontend/v2/js/shells.mjs"),
    read("../frontend/v2/styles/authentication.css"),
  ]);
  assert.match(shells, /auth-campus-brand/);
  assert.match(css, /\.auth-campus-brand\{/);
  assert.match(css, /clip-path:polygon\(0 0,96% 0,50% 100%,0 100%\)/);
  assert.match(css, /\.auth-card--staff\{padding-top:2\.55rem;padding-bottom:2\.85rem\}/);
  assert.match(css, /\.auth-card--administration\{padding-top:2\.55rem;padding-bottom:2\.75rem\}/);
});


test("F37 reset success centers the icon and confirmation copy", async () => {
  const css = await read("../frontend/v2/styles/authentication.css");
  assert.match(css, /auth-companion--reset\[data-state="success"\] \.auth-companion__symbol\{[^}]*align-self:center/s);
  assert.match(css, /auth-companion--reset\[data-state="success"\] \.auth-companion__surface>h2,[\s\S]*text-align:center/);
});

test("F37 patient landscape is anchored flush to the left and below the story viewport", async () => {
  const css = await read("../frontend/v2/styles/authentication.css");
  assert.match(css, /\.auth-story__patient-scene\{[^}]*left:-6\.5%;[^}]*right:auto;[^}]*bottom:-1\.15rem;[^}]*width:108%;[^}]*object-position:left bottom/s);
});
