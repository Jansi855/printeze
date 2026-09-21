const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '../static/js/app.js'), 'utf8');

function setup() {
  class Element {
    constructor() { this.listeners = {}; this.children = []; this.files = []; this.textContent = ''; }
    addEventListener(type, callback) { this.listeners[type] = callback; }
    fire(type) {
      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      this.listeners[type]?.(event);
      return event;
    }
    setAttribute(name, value) { this[name] = value; }
    setCustomValidity(value) { this.validationMessage = value; }
    reportValidity() { return !this.validationMessage; }
    replaceChildren() { this.children = []; }
    append(...items) { this.children.push(...items); }
    querySelectorAll() { return this.children.map(row => row.children[1]); }
    querySelector() { return this.label; }
    scrollIntoView() {}
    focus() { this.focused = true; }
  }
  const ids = ['file-name', 'selected-files', 'upload-form', 'print-review', 'review-button', 'edit-request', 'submit-button',
    'review-document', 'review-customer', 'review-colour', 'review-paper', 'review-sides', 'review-copies', 'review-pages', 'review-orientation'];
  const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
  const input = new Element();
  elements['submit-button'].label = new Element();
  elements['upload-form'].elements = Object.fromEntries(Object.entries({customer_name: 'Ravi', color_mode: 'BW', paper_size: 'A4', print_side: 'SINGLE', copies: '2', page_choice: 'all', page_range: '', orientation: 'AUTO'}).map(([name, value]) => [name, {value}]));
  const context = {
    document: {
      addEventListener: (event, callback) => callback(),
      querySelector: selector => selector === '#upload-form input[name="document"]' ? input : elements[selector.slice(1)],
      querySelectorAll: () => [], getElementById: id => elements[id], createElement: () => new Element(),
    },
    DataTransfer: class { constructor() { this.files = []; this.items = {add: file => this.files.push(file)}; } },
    RadioNodeList: class {},
  };
  vm.runInNewContext(source, context);
  return {input, elements, select(files) { input.files = files; input.fire('change'); }};
}
const file = name => ({name, size: 1024, type: 'application/pdf', lastModified: 1});

test('single and multiple selection, adding more, and deduplication retain native submission files', () => {
  const ui = setup();
  ui.select([file('A.pdf')]);
  assert.equal(ui.input.files.length, 1);
  ui.select([file('B.pdf'), file('C.pdf')]);
  ui.select([file('A.pdf'), file('D.pdf'), file('E.pdf')]);
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'B.pdf', 'C.pdf', 'D.pdf', 'E.pdf']);
  assert.equal(ui.elements['file-name'].textContent, 'Selected Files (5)');
  assert.equal(ui.elements['selected-files'].children[0].children[0].textContent, 'A.pdf · 0.0 MB');
  ui.select([]); // Cancelling/clearing a picker must not clear the accumulated selection.
  assert.equal(ui.input.files.length, 5);
});

test('removing a middle file updates review and actual form payload without removing its neighbours', () => {
  const ui = setup();
  ui.select([file('A.pdf'), file('B.pdf'), file('C.pdf')]);
  const remove = ui.elements['selected-files'].children[1].children[1];
  assert.equal(remove['aria-label'], 'Remove B.pdf');
  remove.fire('click');
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'C.pdf']);
  ui.elements['review-button'].fire('click');
  assert.equal(ui.elements['review-document'].textContent, 'A.pdf\nC.pdf');
  assert.equal(ui.elements['upload-form'].hidden, true);
  ui.elements['edit-request'].fire('click');
  ui.select([file('D.pdf')]);
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'C.pdf', 'D.pdf']);
});

test('removing all files leaves no documents in the native submission and blocks review', () => {
  const ui = setup();
  ui.select([file('A.pdf')]);
  ui.elements['selected-files'].children[0].children[1].fire('click');
  assert.equal(ui.input.files.length, 0);
  assert.equal(ui.elements['file-name'].textContent, 'No files selected');
  ui.elements['review-button'].fire('click');
  assert.notEqual(ui.elements['upload-form'].hidden, true);
  ui.select([file('A.pdf')]);
  assert.equal(ui.input.files.length, 1);
});

test('submit guard prevents duplicate requests and disables editing while uploading', () => {
  const ui = setup();
  ui.select([file('A.pdf'), file('B.pdf')]);
  assert.equal(ui.elements['upload-form'].fire('submit').prevented, false);
  assert.equal(ui.elements['upload-form'].fire('submit').prevented, true);
  assert.equal(ui.elements['submit-button'].disabled, true);
  assert.equal(ui.elements['edit-request'].disabled, true);
  assert.equal(ui.elements['submit-button'].label.textContent, 'Uploading your files…');
});

test('filenames containing markup are rendered as text', () => {
  const ui = setup();
  ui.select([file('<img src=x onerror=alert(1)>.pdf')]);
  assert.match(ui.elements['selected-files'].children[0].children[0].textContent, /^<img/);
  assert.equal(ui.elements['selected-files'].children[0].children[0].children.length, 0);
});
