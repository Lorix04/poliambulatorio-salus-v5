import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
const js=await readFile(new URL('../frontend/v2/js/governance-pages.mjs',import.meta.url),'utf8');
const css=await readFile(new URL('../frontend/v2/styles/governance.css',import.meta.url),'utf8');
test('F44 detail panels use shared icon-led information hierarchy',()=>{
 assert.match(js,/function richDetail\(/);
 assert.match(js,/gov-detail-item__icon/);
 assert.match(css,/\.gov-detail-item/);
});
test('F44 search fields have a search affordance and accessible focus',()=>{
 assert.match(js,/gov-field--search/);
 assert.match(css,/\.gov-field--search/);
 assert.match(css,/:focus-visible/);
});
test('F44 Privacy list has a validity column and selected state',()=>{
 assert.match(js,/label:'Valida dal'/);
 assert.match(js,/const privacyValidFrom =/);
 assert.match(css,/\.gov-row-selected/);
});
test('F44 auditor export shows export summary and keeps JSON authorization contract',()=>{
 assert.match(js,/gov-export-summary/);
 assert.match(js,/api\.exportAuditEvents/);
 assert.match(js,/Esporta JSON/);
 assert.doesNotMatch(js,/Esporta CSV|format:'CSV'/);
});
test('F44 styles adapt panels and controls at narrow widths',()=>{
 assert.match(css,/max-width:\s*47\.99rem/);
 assert.match(css,/\.gov-filter-buttons/);
 assert.match(css,/\.gov-detail\s*\{/);
});
