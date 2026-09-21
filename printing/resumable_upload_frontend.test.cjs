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
    FormData: class {
      constructor(form) { this.values = form.values; }
      forEach(callback) { this.values.forEach(([key, value]) => callback(value, key)); }
    },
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
  const form = { values: [
    ['csrfmiddlewaretoken', 'secret'],
    ['submission_token', 'once'],
    ['customer_name', 'Ravi'],
    ['copies', '2'],
    ['document', { name: 'ignored-native-file' }],
  ] };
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
