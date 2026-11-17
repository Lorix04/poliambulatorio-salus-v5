import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const pages = fs.readFileSync(new URL("../frontend/v2/styles/pages.css", import.meta.url), "utf8");
const shells = fs.readFileSync(new URL("../frontend/v2/styles/shells.css", import.meta.url), "utf8");
const workflow = fs.readFileSync(new URL("../frontend/v2/js/workflow-pages.mjs", import.meta.url), "utf8");

test("F39 responsive fix keeps patient multi-column surfaces single-column on narrow screens", () => {
  const block = pages.slice(pages.lastIndexOf("/* F39 responsive fix"));
  assert.match(block, /\.patient-booking-layout[\s\S]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s*!important/);
  assert.match(block, /\.patient-confirmation-card__actions[\s\S]*grid-template-columns:\s*1fr/);
  assert.match(block, /\.patient-appointment-row__actions[\s\S]*grid-column:\s*1\s*\/\s*-1\s*!important/);
  assert.match(block, /\.patient-slot-row[\s\S]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s*!important/);
});

test("F39 privacy tables expose labels for stacked mobile records", () => {
  assert.match(workflow, /dataset:\s*\{\s*label:\s*columns\[index\]\s*\|\|\s*"Dato"\s*\}/);
  const block = pages.slice(pages.lastIndexOf("/* F39 responsive fix"));
  assert.match(block, /\.patient-privacy-table td::before[\s\S]*content:\s*attr\(data-label\)/);
  assert.match(block, /\.patient-privacy-table[\s\S]*min-width:\s*0\s*!important/);
});

test("F39 mobile shell reserves bottom-navigation safe area", () => {
  const block = shells.slice(shells.lastIndexOf("/* F39 responsive fix"));
  assert.match(block, /env\(safe-area-inset-bottom\)/);
  assert.match(block, /\.patient-content-column[\s\S]*padding-bottom:\s*calc\(5\.85rem\s*\+\s*env\(safe-area-inset-bottom\)\)/);
});


test("F39 patient bottom navigation uses larger legible mobile labels and icons", () => {
  assert.match(shells, /\.patient-nav \.nav-link\{[\s\S]*font-size:clamp\(\.74rem,3\.15vw,\.82rem\)/);
  assert.match(shells, /\.patient-nav \.nav-link>\.icon\{[\s\S]*width:clamp\(1\.35rem,6vw,1\.6rem\)/);
  const narrow = shells.slice(shells.lastIndexOf("@media (max-width: 25rem)"));
  assert.match(narrow, /font-size:\s*\.72rem/);
});
