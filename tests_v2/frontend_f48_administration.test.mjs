import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, existsSync} from 'node:fs';
const src=readFileSync(new URL('../frontend/v2/js/administration-pages.mjs',import.meta.url),'utf8');
const css=readFileSync(new URL('../frontend/v2/styles/administration.css',import.meta.url),'utf8');
const cmp=readFileSync(new URL('../qa/f_admin_compare_final.py',import.meta.url),'utf8');
test('F48 users: one clear detail action, no duplicate ellipsis link',()=>{
 assert.match(src,/actionLink\(row\.public_id\)/);
 assert.doesNotMatch(src,/admin-more-link/);
});
test('F48 visual comparison: mockups and image diff bundled, no machine-specific paths',()=>{
 for (const n of ['users','detail','new']) assert.ok(existsSync(new URL(`../qa/admin_f48_evidence/mockup_${n}.png`,import.meta.url)));
 assert.doesNotMatch(cmp,/Image\.open\(['"]\/mnt\/data/);
 assert.match(cmp,/below_fold_pixels/);
 assert.match(cmp,/after_fullpage/);
});
test('F48: role/organization inline labels desktop only and no removed required employee code',()=>{
 assert.match(css,/grid-template-columns:minmax\(9rem,12rem\) minmax\(0,1fr\)/);
 assert.match(src,/inputField\('Codice dipendente','staff-code','employee_code'\)/);
 assert.match(src,/revokeAdminUserSessions/);
});
