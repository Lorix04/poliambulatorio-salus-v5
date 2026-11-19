import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
const code=await readFile(new URL('../frontend/v2/js/governance-pages.mjs', import.meta.url),'utf8');
const css=await readFile(new URL('../frontend/v2/styles/governance.css', import.meta.url),'utf8');
test('F46 audit: metadata notice lives in header, not beside filters',()=>{
 assert.match(code,/contextNotice\.classList\.add\('gov-audit-context'\)/);
 assert.match(code,/node\.querySelector\('\.page-header'\)\.append\(contextNotice\)/);
 assert.match(code,/mk\('div','gov-audit-top',.*filterPanel,result\)/);
 assert.match(css,/\.gov-audit \.(?:gov-filter-grid|page-header)/);
});
test('F46 professional credentials: expiry and registration are still present in one section',()=>{
 assert.match(code,/gov-credential-composite/);
 assert.match(code,/Scadenza: /);
 assert.match(code,/Iscrizione: /);
 assert.match(code,/gov-enabled-services/);
});
test('F46 privacy: no duplicate version lead, retaining published/effective date',()=>{
 assert.match(code,/\['file-text','Versione',h\('strong',\{text:row.version_code\}\)\]/);
 assert.match(code,/\['calendar-check','Valida dal',date\(privacyValidFrom\(row\)\)\]/);
});
test('F46 pagination: navigable with accessible previous/next buttons',()=>{
 assert.match(code,/className:'gov-page-nav'/);
 assert.match(code,/'aria-label':'Pagina precedente'/);
 assert.match(code,/'aria-label':'Pagina successiva'/);
 assert.match(code,/disabled:page<=1/);
 assert.match(code,/disabled:!hasNext/);
});
test('F46 export contract: retains reason and JSON without CSV simulation',()=>{
 assert.match(code,/api\.exportAuditEvents\(/);
 assert.match(code,/name:'reason_code',required:true/);
 assert.match(code,/Esporta JSON/);
 assert.doesNotMatch(code,/Esporta CSV|format:'CSV'/);
});
