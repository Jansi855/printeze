const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../static/js/otp-payment.js'), 'utf8');

function setup(clipboard) {
  const copyButton = { addEventListener(_event, handler) { this.click = handler; } };
  const upiId = {
    value: 'print.shop@bank',
    focus() { this.focused = true; },
    select() { this.selected = true; },
  };
  const status = { textContent: '' };
  const elements = { 'copy-upi-id': copyButton, 'shop-upi-id': upiId, 'copy-upi-status': status };
  const document = {
    addEventListener(_event, handler) { handler(); },
    getElementById(id) { return elements[id]; },
  };
  vm.runInNewContext(source, { document, navigator: { clipboard } });
  return { copyButton, upiId, status };
}

test('copies the UPI ID without opening a payment app', async () => {
  let copied;
  const ui = setup({ async writeText(value) { copied = value; } });
  await ui.copyButton.click();
  assert.equal(copied, 'print.shop@bank');
  assert.equal(ui.status.textContent, 'UPI ID copied.');
});

test('selects the UPI ID when clipboard access is unavailable', async () => {
  const ui = setup(undefined);
  await ui.copyButton.click();
  assert.equal(ui.upiId.focused, true);
  assert.equal(ui.upiId.selected, true);
  assert.match(ui.status.textContent, /select and copy/i);
});
