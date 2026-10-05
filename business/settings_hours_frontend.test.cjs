const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const file = require('node:path').join(__dirname, '../static/js/settings-hours.js');
const source = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';

function setup() {
  const rows = Array.from({length: 7}, (_, index) => {
    const controls = {
      opening_time: {value: index === 0 ? '09:00' : '10:00'},
      closing_time: {value: index === 0 ? '18:00' : '19:00'},
      day_of_week: {value: String(index)}, id: {value: String(index + 100)}
    };
    for (const control of Object.values(controls)) control.dispatchEvent = event => { assert.equal(event.bubbles, true); };
    let click;
    const button = {addEventListener: (event, callback) => { click = callback; }};
    return {controls, querySelector: selector => selector === '[data-copy-hours]' ? button : controls[selector.match(/-([^"\]]+)"?\]$/)?.[1]], click: () => click?.()};
  });
  const status = {textContent: ''};
  let preset;
  const form = {querySelectorAll: () => rows, querySelector: selector => selector === '[data-default-hours]' ? {addEventListener: (_, callback) => { preset = callback; }} : status};
  vm.runInNewContext(source, {document: {querySelector: () => form, querySelectorAll: () => []}, Event: class {constructor(type, options) {Object.assign(this, options);}}});
  return {rows, status, preset: () => preset()};
}

test('copy hours to all preserves weekday and row identity', () => {
  const ui = setup();
  ui.rows[0].click();
  ui.rows.forEach((row, index) => {
    assert.equal(row.controls.opening_time.value, '09:00');
    assert.equal(row.controls.closing_time.value, '18:00');
    assert.equal(row.controls.day_of_week.value, String(index));
    assert.equal(row.controls.id.value, String(index + 100));
  });
  assert.match(ui.status.textContent, /copied.*Save/i);
});

test('save toast can be dismissed and expires after six seconds', () => {
  let click, expire, removed = 0;
  const toast = {remove: () => removed++, querySelector: () => ({addEventListener: (_, callback) => {click = callback;}})};
  vm.runInNewContext(source, {
    document: {querySelectorAll: () => [toast], querySelector: () => null},
    setTimeout: (callback, delay) => {assert.equal(delay, 6000); expire = callback;}
  });
  click();
  assert.equal(removed, 1);
  expire();
  assert.equal(removed, 2);
});


test('9–5 preset fills every day without changing row identity', () => {
  const ui = setup();
  ui.preset();
  ui.rows.forEach((row, index) => {
    assert.equal(row.controls.opening_time.value, '09:00');
    assert.equal(row.controls.closing_time.value, '17:00');
    assert.equal(row.controls.day_of_week.value, String(index));
  });
});
