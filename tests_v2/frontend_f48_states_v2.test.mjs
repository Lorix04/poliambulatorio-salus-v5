import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
test('internal dirty navigation uses an actual application dialog, retaining native beforeunload', () => {
 const router = read('../frontend/v2/js/router.mjs');
 assert.match(router, /state-dialog--unsaved/, 'SPA navigation needs actual Salus modal');
 assert.match(router, /mountDialog\(/, 'modal requires browser focus management');
 assert.match(router, /beforeunload/, 'external unload must stay protected');
});
test('patient reports empty card has a bounded desktop width', () => {
 const css=read('../frontend/v2/styles/components.css');
 assert.match(css, /\.patient-reports-empty\s*\{[^}]*max-width\s*:/, 'empty card should not span the content region');
});
