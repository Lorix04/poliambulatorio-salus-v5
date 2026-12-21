// C11-QA phase 3: the help features that lead nowhere are removed (owner mandate C11-QA, overrides REGOLE §5 P1 on «Serve aiuto?»).
// Contextual instructions inside error and refusal messages (e.g. «contatta la segreteria» when the 24-hour window is closed)
// are kept: they tell what to do in that situation and are not a help feature.
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import "../frontend/v2/js/shells.mjs";
import "../frontend/v2/js/workflow-pages.mjs";
import "../frontend/v2/js/patient-pages.mjs";
import "../frontend/v2/js/auth-pages.mjs";

const read = (path) => fs.readFileSync(new URL(path, import.meta.url), "utf8");
const sources = Object.fromEntries(["shells", "workflow-pages", "patient-pages", "auth-pages"].map((name) => [name, read(`../frontend/v2/js/${name}.mjs`)]));

test("no non-working help block is left: «Serve aiuto?», «Supporto · Hai bisogno di aiuto?», «Hai bisogno di aiuto? Vai ai contatti»", () => {
  for (const [name, source] of Object.entries(sources)) {
    for (const text of ["Serve aiuto?", "Hai bisogno di aiuto?", "Vai ai contatti", "sidebarHelp", "sidebar__help", "visit-detail__help", "patient-booking-help", "Se hai bisogno di assistenza"]) {
      assert.ok(!source.includes(text), `${name}: ${text}`);
    }
  }
});

test("the footers carry no «…assistenza» text that leads to no page", () => {
  assert.doesNotMatch(sources.shells, /accessibilità e assistenza/);
  assert.doesNotMatch(sources.shells, /app-footer__information|auth-footer__links/);
});
