const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

const css = readFileSync(join(__dirname, '../static/css/app.css'), 'utf8');
const shopkeeperJs = readFileSync(join(__dirname, '../static/js/shopkeeper.js'), 'utf8');
const appJs = readFileSync(join(__dirname, '../static/js/app.js'), 'utf8');
const dashboardBase = readFileSync(join(__dirname, '../templates/shopkeeper/base_dashboard.html'), 'utf8');

test('public navigation collapses at 900px before its links can wrap', () => {
  assert.match(css, /@media\(max-width:900px\)\{\.site-menu\{display:block\}/);
  assert.match(css, /\.site-header>nav\{display:none;[^}]*max-height:calc\(100vh - 84px\);overflow-y:auto/);
});

test('dropdown hover styling never replaces the register button background', () => {
  assert.match(css, /\.site-header>nav\.open a:not\(\.button\):hover\{background:#f1f4ed\}/);
  assert.doesNotMatch(css, /\.site-header>nav\.open a:hover\{/);
});

test('shopkeeper workspace uses one responsive content grid without a blocking loader', () => {
  assert.match(css, /--dashboard-max:1240px/);
  assert.match(css, /\.dashboard-navbar-inner,\.dashboard-shell\{width:min\(var\(--dashboard-max\),calc\(100% - 48px\)\)/);
  assert.doesNotMatch(dashboardBase, /page_loader|dashboard-page-enter/);
  assert.doesNotMatch(shopkeeperJs, /data-dashboard-loader|requestAnimationFrame/);
});

test('both shopkeeper queues refresh after the initial paint and while the page stays open', () => {
  assert.match(shopkeeperJs, /data-dashboard-recent-url/);
  assert.match(shopkeeperJs, /setTimeout\(refreshRecentQueue, 0\)/);
  assert.match(shopkeeperJs, /setInterval\(refreshRecentQueue, 7000\)/);
  assert.match(appJs, /setTimeout\(refreshRows, 0\)/);
  assert.match(appJs, /setInterval\(refreshRows, 7000\)/);
});
