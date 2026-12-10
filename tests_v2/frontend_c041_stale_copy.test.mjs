// C04.1 UI/UX review UX-8: on the Patient profile a 412/409 said «Questa scheda è stata modificata da un altro utente.»,
// wrong when the Patient changed their own contacts in another tab or session. Staff wording stays the default.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const components = readFileSync(new URL("../frontend/v2/js/components.mjs", import.meta.url), "utf8");
const patient = readFileSync(new URL("../frontend/v2/js/patient-pages.mjs", import.meta.url), "utf8");

test("the stale-data alert keeps the staff wording by default and accepts a title", () => {
  assert.match(components, /export function staleDataAlert\(onReview, title = "Questa scheda è stata modificata da un altro utente\."\)/);
  assert.match(components, /h\("strong", \{ text: title \}\)/);
});

test("the Patient profile uses its own wording for a stale save", () => {
  assert.match(patient, /staleDataAlert\(load, "I tuoi dati sono stati modificati in un’altra scheda o sessione\."\)/);
});
