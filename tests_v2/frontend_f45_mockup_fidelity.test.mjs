import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
const js = await readFile(new URL('../frontend/v2/js/governance-pages.mjs', import.meta.url),'utf8');
const css = await readFile(new URL('../frontend/v2/styles/governance.css', import.meta.url),'utf8');
test('F45 Organizzazione renders original icon-led section headings with explanatory text',()=>{
  assert.match(js,/const sectionHeading/);
  assert.match(js,/Elenco delle sedi operative del poliambulatorio/);
  assert.match(js,/Elenco delle stanze operative e relativa destinazione d’uso/);
  assert.match(css,/\.gov-section-heading__copy/);
});
test('F45 one-page organization lists suppress only redundant pagination controls',()=>{
  assert.match(js,/hideSinglePageFooter/);
  assert.match(js,/!data\.links\?\.next/);
  assert.match(js,/hideSinglePageFooter:true/);
});
test('F45 services details occupy the right column below specialties at desktop widths',()=>{
  assert.match(css,/\.gov-services \.gov-grid--side>\.gov-detail\{grid-column:2;grid-row:2\}/);
  assert.match(css,/\.gov-services \.gov-grid--side>\.gov-detail\{grid-column:auto;grid-row:auto\}/);
});
test('F45 relationship search, filters and results share a single card',()=>{
  assert.match(js,/field\('Professionista',practitioner\)/);
  assert.match(js,/row\.practitioner\?\.public_id === practitioner\.value/);
  assert.match(js,/gov-filter-grid gov-filter-grid--three/);
});
test('F45 retains native governance APIs and audit JSON export',()=>{
  assert.match(js,/api\.governanceLocations\(page\)/);
  assert.match(js,/api\.governanceRooms\(page\)/);
  assert.match(js,/api\.exportAuditEvents/);
  assert.match(js,/Esporta JSON/);
  assert.doesNotMatch(js,/Esporta CSV|format:'CSV'/);
});
