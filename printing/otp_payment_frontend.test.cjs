const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../static/js/otp-payment.js'), 'utf8');

function setup(clipboard, device = {}) {
  const payLink = {
    href: 'upi://pay?pa=print.shop%40bank',
    addEventListener(_event, handler) { this.handler = handler; },
    click() {
      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      this.handler?.(event);
      return event;
    },
  };
  const paymentDetails = {
    open: false,
    scrollIntoView() { this.scrolled = true; },
  };
  const copyButton = { addEventListener(_event, handler) { this.click = handler; } };
  const upiId = {
    value: 'print.shop@bank',
    focus() { this.focused = true; },
    select() { this.selected = true; },
  };
  const status = { textContent: '' };
  const elements = {
    'pay-with-upi': payLink,
    'payment-details': paymentDetails,
    'copy-upi-id': copyButton,
    'shop-upi-id': upiId,
    'copy-upi-status': status,
  };
  const document = {
    addEventListener(_event, handler) { handler(); },
    getElementById(id) { return elements[id]; },
  };
  vm.runInNewContext(source, { document, navigator: { clipboard, ...device } });
  return { payLink, paymentDetails, copyButton, upiId, status };
}

test('payment link keeps its direct action on Android', () => {
  const ui = setup(undefined, { userAgent: 'Mozilla/5.0 (Linux; Android 14)' });
  assert.equal(ui.payLink.click().prevented, false);
  assert.equal(ui.paymentDetails.open, false);
});

test('payment link reveals the UPI ID before handing off on iPhone', () => {
  const ui = setup(undefined, { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)' });
  assert.equal(ui.payLink.click().prevented, true);
  assert.equal(ui.paymentDetails.open, true);
  assert.equal(ui.paymentDetails.scrolled, true);
});

test('payment link also reveals the UPI ID on desktop-mode iPad', () => {
  const ui = setup(undefined, { userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X)', platform: 'MacIntel', maxTouchPoints: 5 });
  assert.equal(ui.payLink.click().prevented, true);
  assert.equal(ui.paymentDetails.open, true);
});

test('copies the UPI ID', async () => {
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
