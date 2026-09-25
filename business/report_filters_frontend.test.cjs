const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const { join } = require('node:path');

const source = readFileSync(
  join(__dirname, '../static/js/report-filters.js'),
  'utf8'
);

function setup(initialPeriod) {
  let change;
  let pageShow;
  const period = {
    value: initialPeriod,
    addEventListener: (event, callback) => {
      assert.equal(event, 'change');
      change = callback;
    },
  };
  const dateInput = { disabled: false, required: false };
  const dayField = {
    hidden: false,
    querySelector: (selector) => {
      assert.equal(selector, 'input[type="date"]');
      return dateInput;
    },
  };
  const classes = new Set();
  const form = {
    querySelector: (selector) => ({
      '[data-report-period]': period,
      '[data-report-day-field]': dayField,
    })[selector],
    classList: {
      toggle: (name, force) => force ? classes.add(name) : classes.delete(name),
    },
  };

  vm.runInNewContext(source, {
    document: { querySelectorAll: () => [form] },
    window: {
      addEventListener: (event, callback) => {
        assert.equal(event, 'pageshow');
        pageShow = callback;
      },
    },
  });

  return {
    period,
    dateInput,
    dayField,
    classes,
    change: () => change(),
    pageShow: () => pageShow(),
  };
}

test('report period only enables and requires a date for a specific day', () => {
  const ui = setup('all');
  assert.equal(ui.dayField.hidden, true);
  assert.equal(ui.dateInput.disabled, true);
  assert.equal(ui.dateInput.required, false);
  assert.equal(ui.classes.has('report-filter-history'), true);

  ui.period.value = 'day';
  ui.change();
  assert.equal(ui.dayField.hidden, false);
  assert.equal(ui.dateInput.disabled, false);
  assert.equal(ui.dateInput.required, true);
  assert.equal(ui.classes.has('report-filter-history'), false);

  ui.period.value = 'all';
  ui.pageShow();
  assert.equal(ui.dayField.hidden, true);
  assert.equal(ui.dateInput.disabled, true);
});
