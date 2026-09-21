const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

const css = readFileSync(join(__dirname, '../static/css/app.css'), 'utf8');

test('public navigation collapses at 900px before its links can wrap', () => {
  assert.match(css, /@media\(max-width:900px\)\{\.site-menu\{display:block\}/);
  assert.match(css, /\.site-header>nav\{display:none;[^}]*max-height:calc\(100vh - 84px\);overflow-y:auto/);
});

test('dropdown hover styling never replaces the register button background', () => {
  assert.match(css, /\.site-header>nav\.open a:not\(\.button\):hover\{background:#f1f4ed\}/);
  assert.doesNotMatch(css, /\.site-header>nav\.open a:hover\{/);
});
