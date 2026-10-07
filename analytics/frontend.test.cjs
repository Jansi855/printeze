const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function load(page = null, visibility = 'visible') {
  const calls = [], events = new Map();
  const window = { location: { href: 'https://printeze.in/s/counter/' } };
  const document = {
    visibilityState: visibility, querySelector: () => page,
    addEventListener: (name, fn) => events.set(name, fn),
    removeEventListener: name => events.delete(name),
  };
  vm.runInNewContext(fs.readFileSync('static/js/analytics.js', 'utf8'), {
    window, document, URL, JSON, Number,
    fetch: (url, options) => { calls.push({ url, options }); return Promise.resolve({}); },
  });
  return { window, document, calls, events };
}

test('timing is sent with CSRF to a same-origin shop endpoint', () => {
  const { window, calls } = load();
  window.PrintezeAnalytics.recordUpload('/s/counter/uploads/timing/', 'signed-ticket', 1200, 'csrf');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].options.keepalive, true);
  assert.equal(calls[0].options.headers['X-CSRFToken'], 'csrf');
  assert.deepEqual(JSON.parse(calls[0].options.body), { ticket: 'signed-ticket', upload_ms: 1200 });
});

test('missing timing and external endpoints send nothing', () => {
  const { window, calls } = load();
  window.PrintezeAnalytics.recordUpload('/s/counter/uploads/timing/', 'ticket', null, 'csrf');
  window.PrintezeAnalytics.recordUpload('https://other.example/s/counter/uploads/timing/', 'ticket', 1200, 'csrf');
  window.PrintezeAnalytics.recordUpload('/s/counter/uploads/timing/', 'ticket', Infinity, 'csrf');
  assert.equal(calls.length, 0);
});

test('a background page waits until visible and confirms once', () => {
  const fixture = load({ dataset: { analyticsConfirm: '/analytics/confirm/', analyticsTicket: 'ticket', analyticsCsrf: 'csrf' } }, 'hidden');
  assert.equal(fixture.calls.length, 0);
  fixture.document.visibilityState = 'visible';
  fixture.events.get('visibilitychange')();
  assert.equal(fixture.calls.length, 1);
  assert.equal(fixture.events.has('visibilitychange'), false);
});
