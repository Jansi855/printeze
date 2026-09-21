const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

function loadUploader(online = true) {
  const source = readFileSync(join(__dirname, '../static/js/resumable-upload.js'), 'utf8');
  const window = {
    setTimeout,
    navigator: { onLine: online },
    sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    FormData: class { append() {} },
  };
  vm.runInNewContext(source, {
    window,
    document: { addEventListener() {} },
    JSON,
    Promise,
    Math,
    Map,
    Array,
    Object,
    Error,
  });
  return window.PrintezeResumableUpload;
}

test('queue limits concurrent part uploads to two workers', async () => {
  const uploader = loadUploader();
  let active = 0;
  let maximum = 0;
  const completed = [];
  await uploader.runQueue([1, 2, 3, 4, 5], 2, async item => {
    active += 1;
    maximum = Math.max(maximum, active);
    await new Promise(resolve => setTimeout(resolve, 5));
    completed.push(item);
    active -= 1;
  });
  assert.equal(maximum, 2);
  assert.deepEqual(completed.sort(), [1, 2, 3, 4, 5]);
});

test('resume signature includes print settings and exact file fingerprints', () => {
  const uploader = loadUploader();
  const controls = [
    { name: 'csrfmiddlewaretoken', value: 'secret' },
    { name: 'submission_token', value: 'once' },
    { name: 'customer_name', value: 'Ravi' },
    { name: 'copies', value: '2' },
    { name: 'document', value: { name: 'ignored-native-file' } },
  ];
  const form = { querySelectorAll() { return controls; } };
  const first = uploader.formPayload(form, [{
    name: 'notes.pdf', size: 120, type: 'application/pdf', lastModified: 10,
  }]);
  const second = uploader.formPayload(form, [{
    name: 'notes.pdf', size: 120, type: 'application/pdf', lastModified: 11,
  }]);
  assert.equal(first.csrfmiddlewaretoken, undefined);
  assert.equal(first.document, undefined);
  assert.notEqual(uploader.uploadSignature(first), uploader.uploadSignature(second));
});

test('a refreshed form token does not prevent resuming the same files and settings', () => {
  const uploader = loadUploader();
  const original = { submission_token: 'old', customer_name: 'Ravi', files: [{ name: 'notes.pdf', size: 120 }] };
  const refreshed = { submission_token: 'new', customer_name: 'Ravi', files: [{ name: 'notes.pdf', size: 120 }] };
  assert.equal(uploader.uploadSignature(original), uploader.uploadSignature(refreshed));
});

test('offline state is detected explicitly so active uploads can pause', () => {
  assert.equal(loadUploader().isOffline(), false);
  assert.equal(loadUploader(false).isOffline(), true);
});

test('slow connections are detected from browser network hints', () => {
  const uploader = loadUploader();
  assert.equal(uploader.connectionIsSlow({ effectiveType: '2g', downlink: 2, rtt: 100 }), true);
  assert.equal(uploader.connectionIsSlow({ effectiveType: '4g', downlink: 0.8, rtt: 100 }), true);
  assert.equal(uploader.connectionIsSlow({ effectiveType: '4g', downlink: 10, rtt: 700 }), true);
  assert.equal(uploader.connectionIsSlow({ effectiveType: '4g', downlink: 10, rtt: 50 }), false);
});
