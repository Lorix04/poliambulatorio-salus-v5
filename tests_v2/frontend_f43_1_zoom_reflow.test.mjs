import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'frontend', 'v2', 'styles');
const css = (name) => readFileSync(path.join(root, name), 'utf8');

test('F43.1 reflow: the document does not impose a 320 CSS pixel minimum width', () => {
  assert.match(css('base.css'), /html\s*\{\s*min-width:\s*0\s*;/);
});

test('F43.1 authentication: the layout can grow taller than the viewport', () => {
  const auth = css('authentication.css');
  assert.match(auth, /F43\.1[\s\S]*?\.auth-shell\s*\{[\s\S]*?height:\s*auto\s*;/);
  assert.match(auth, /\.auth-stage\s*\{[\s\S]*?overflow:\s*visible\s*;/);
});

test('F43.1 authentication: staff and administration story gutters stay bounded at low zoom', () => {
  const auth = css('authentication.css');
  assert.match(auth, /\.auth-story--staff \.auth-story__content,[\s\S]*?\.auth-story--action \.auth-story__content\s*\{\s*padding-left:\s*clamp\(/);
});

test('F43.1 actions: activation cards do not exceed their available column', () => {
  const auth = css('authentication.css');
  assert.match(auth, /\.auth-shell--activate \.auth-card\s*\{\s*width:\s*min\(35rem,\s*100%\)/);
  assert.match(auth, /\.auth-action-layout\s*\{\s*max-width:\s*100%/);
});

test('F43.1 navigation: narrow pagination and 1024px patient header have reflow rules', () => {
  assert.match(css('components.css'), /@media\s*\(max-width:\s*27rem\)[\s\S]*?\.pagination\s*\{\s*display:\s*grid/);
  const shell = css('shells.css');
  // C11: both sides still shrink to 0 (no overflow on this band); they are now equal, so the navigation is centred on every page
  assert.match(shell, /@media\s*\(min-width:\s*64rem\) and \(max-width:\s*80rem\)[\s\S]*?\.patient-header\s*\{\s*grid-template-columns:\s*minmax\(0, 1fr\) auto minmax\(0, 1fr\)/);
});
