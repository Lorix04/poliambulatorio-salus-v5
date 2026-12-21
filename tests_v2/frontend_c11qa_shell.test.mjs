// C11-QA (collaudo realistico): staff header identity for every staff role (Q-13).
import assert from "node:assert/strict";
import test from "node:test";
import fs from "node:fs";
import "../frontend/v2/js/shells.mjs";

const shells = fs.readFileSync(new URL("../frontend/v2/js/shells.mjs", import.meta.url), "utf8");

test("Q-13: every staff role shows the person's name from the session workplace, not the e-mail", () => {
  const menu = shells.slice(shells.indexOf("function accountMenu("), shells.indexOf("const triggerName"));
  assert.match(menu, /roleCode !== "PATIENT" && receptionHeaderContext\(session\)\.name/);
});

test("Q-13: the staff header context names the real organization and site, no generic placeholder labels", () => {
  const context = shells.slice(shells.indexOf("function staffContext("), shells.indexOf("function administrationBrand("));
  assert.match(context, /const place = receptionHeaderContext\(session\);/);
  assert.doesNotMatch(context, /Governance organizzativa|Workspace staff|"Poliambulatorio Salus"|"Centro Salus"/);
});

test("Q-29 (REGOLE R1): the Reception sidebar names its home «Oggi», not «Panoramica»", () => {
  assert.match(shells, /\["\/app\/reception\/today", "house", "Oggi", "appointment\.manage"\]/);
});
