const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

const css = readFileSync(join(__dirname, '../static/css/app.css'), 'utf8');
const shopkeeperJs = readFileSync(join(__dirname, '../static/js/shopkeeper.js'), 'utf8');
const appJs = readFileSync(join(__dirname, '../static/js/app.js'), 'utf8');
const dashboardBase = readFileSync(
  join(__dirname, '../templates/shopkeeper/base_dashboard.html'),
  'utf8'
);

test('public navigation collapses at 900px before its links can wrap', () => {
  assert.match(
    css,
    /@media\s*\(max-width:\s*900px\)\s*\{[\s\S]{0,300}?\.site-menu\s*\{\s*display:\s*block/
  );

  assert.match(
    css,
    /\.site-header\s*>\s*nav\s*\{\s*display:\s*none;[\s\S]*?max-height:\s*calc\(100vh\s*-\s*84px\);[\s\S]*?overflow-y:\s*auto/
  );
});

test('dropdown hover styling never replaces the register button background', () => {
  assert.match(
    css,
    /\.site-header\s*>\s*nav\.open\s+a:not\(\.button\):hover\s*\{\s*background:\s*#f1f4ed/
  );

  assert.doesNotMatch(
    css,
    /\.site-header\s*>\s*nav\.open\s+a:hover\s*\{/
  );
});

test('shopkeeper workspace uses one responsive content grid without a blocking loader', () => {
  assert.match(
    css,
    /--dashboard-max:\s*1240px/
  );

  assert.match(
    css,
    /\.dashboard-navbar-inner\s*,\s*\.dashboard-shell\s*\{\s*width:\s*min\(var\(--dashboard-max\),\s*calc\(100%\s*-\s*48px\)\)/
  );

  assert.doesNotMatch(
    dashboardBase,
    /page_loader|dashboard-page-enter/
  );

  assert.doesNotMatch(
    shopkeeperJs,
    /data-dashboard-loader|requestAnimationFrame/
  );
});

test('both shopkeeper job surfaces refresh after the initial paint and while the page stays open', () => {
  assert.match(
    shopkeeperJs,
    /data-dashboard-recent-url/
  );

  assert.match(
    shopkeeperJs,
    /setTimeout\(refreshRecentQueue,\s*0\)/
  );

  assert.match(
    shopkeeperJs,
    /setInterval\(refreshRecentQueue,\s*7000\)/
  );

  assert.match(
    appJs,
    /setTimeout\(refreshRows,\s*0\)/
  );

  assert.match(
    appJs,
    /setInterval\(refreshRows,\s*7000\)/
  );
});

test('confirmation handling supports dynamically refreshed job forms', () => {
  assert.match(
    appJs,
    /document\.addEventListener\(\s*["']submit["']/
  );

  assert.match(
    appJs,
    /form\.matches\(\s*["']form\[data-confirm\]["']\s*\)/
  );

  assert.doesNotMatch(
    appJs,
    /querySelectorAll\(\s*["']form\[data-confirm\]["']\s*\)\.forEach/
  );
});

test('jobs refresh preserves the active search filter and sort query', () => {
  assert.match(
    appJs,
    /new\s+URLSearchParams\(window\.location\.search\)/
  );

  assert.match(
    appJs,
    /rows\.dataset\.fragmentUrl/
  );

  assert.match(
    appJs,
    /rows\.innerHTML\s*=\s*html/
  );
});

test('job actions provide touch-sized responsive controls', () => {
  assert.match(
    css,
    /\.job-row-actions\s*\{[\s\S]*?display:\s*flex;[\s\S]*?flex-wrap:\s*wrap;[\s\S]*?min-width:\s*250px;/
  );

  assert.match(
    css,
    /\.job-row-actions\s+\.button\s*,\s*\.job-row-cancel\s*,\s*\.dashboard-job-actions\s+\.button\s*,\s*\.dashboard-cancel-button\s*\{\s*min-height:\s*44px;/
  );

  assert.match(
    css,
    /@media\s*\(max-width:\s*600px\)\s*\{[\s\S]*?\.job-row-actions\s*\{\s*display:\s*grid;\s*grid-template-columns:\s*repeat\(2,\s*minmax\(90px,\s*1fr\)\)/
  );

  assert.match(
    css,
    /\.job-row-actions\s*>\s*a\s*,\s*\.job-row-actions\s*>\s*form\s*,\s*\.job-row-actions\s*>\s*form\s*>\s*button\s*\{\s*width:\s*100%/
  );
});
