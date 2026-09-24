const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '../static/js/app.js'), 'utf8');

function setup() {
  class Element {
    constructor(properties = {}) {
      Object.assign(this, { listeners: {}, children: [], files: [], textContent: '', hidden: false }, properties);
    }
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
    querySelectorAll(selector) {
      if (selector === '[name]' || selector === 'input, select, textarea') return this.controls || [];
      if (selector === 'button') return this.children.map(row => row.children[1]);
      return [];
    }
    querySelector(selector) { return selector === 'input[name="document"]' ? this.fileInput : this.label; }
    scrollIntoView() { }
    focus() { this.focused = true; }
  }

  const ids = ['file-name', 'selected-files', 'upload-request', 'print-review', 'review-button', 'edit-request', 'submit-button',
    'review-document', 'review-customer', 'review-colour', 'review-paper', 'review-sides', 'review-copies', 'review-pages', 'review-orientation'];
  const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
  const input = new Element({ name: 'document', type: 'file' });
  const field = (name, value, extra = {}) => new Element({ name, value, ...extra });
  const controls = [
    input,
    field('customer_name', 'Ravi'),
    field('color_mode', 'BW', { type: 'radio', checked: true, parentElement: { innerText: 'Black & white' } }),
    field('paper_size', 'A4'),
    field('print_side', 'SINGLE'),
    field('copies', '2'),
    field('page_choice', 'all', { type: 'radio', checked: true, parentElement: { innerText: 'All pages' } }),
    field('page_range', ''),
    field('orientation', 'AUTO'),
  ];
  elements['upload-request'].controls = controls;
  elements['upload-request'].fileInput = input;
  elements['submit-button'].label = new Element();

  const document = {
    addEventListener: (event, callback) => {
      if (event === 'DOMContentLoaded') {
        callback();
      }
    },
    querySelector(selector) {
      if (selector === '#upload-request') return elements['upload-request'];
      if (selector === 'input[name="page_choice"]:checked') return controls.find(item => item.name === 'page_choice' && item.checked);
      return selector.startsWith('#') ? elements[selector.slice(1)] : null;
    },
    querySelectorAll(selector) {
      if (selector === 'input[name="page_choice"]') return controls.filter(item => item.name === 'page_choice');
      return [];
    },
    getElementById: id => elements[id],
    createElement: () => new Element(),
  };
  const context = {
    document,
    DataTransfer: class { constructor() { this.files = []; this.items = { add: file => this.files.push(file) }; } },
  };
  vm.runInNewContext(source, context);
  return { input, elements, select(files) { input.files = files; input.fire('change'); } };
}

const file = name => ({ name, size: 1024, type: 'application/pdf', lastModified: 1 });

test('single and multiple selection, adding more, and deduplication retain client upload files', () => {
  const ui = setup();
  ui.select([file('A.pdf')]);
  assert.equal(ui.input.files.length, 1);
  ui.select([file('B.pdf'), file('C.pdf')]);
  ui.select([file('A.pdf'), file('D.pdf'), file('E.pdf')]);
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'B.pdf', 'C.pdf', 'D.pdf', 'E.pdf']);
  assert.equal(ui.elements['file-name'].textContent, 'Selected Files (5)');
  assert.equal(ui.elements['selected-files'].children[0].children[0].textContent, 'A.pdf · 0.0 MB');
  ui.select([]);
  assert.equal(ui.input.files.length, 5);
});

test('removing a middle file updates review and the custom upload selection', () => {
  const ui = setup();
  ui.select([file('A.pdf'), file('B.pdf'), file('C.pdf')]);
  const remove = ui.elements['selected-files'].children[1].children[1];
  assert.equal(remove['aria-label'], 'Remove B.pdf');
  remove.fire('click');
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'C.pdf']);
  ui.elements['review-button'].fire('click');
  assert.equal(ui.elements['review-document'].textContent, 'A.pdf\nC.pdf');
  assert.equal(ui.elements['upload-request'].hidden, true);
  ui.elements['edit-request'].fire('click');
  ui.select([file('D.pdf')]);
  assert.deepEqual(Array.from(ui.input.files, f => f.name), ['A.pdf', 'C.pdf', 'D.pdf']);
});

test('removing all files blocks review', () => {
  const ui = setup();
  ui.select([file('A.pdf')]);
  ui.elements['selected-files'].children[0].children[1].fire('click');
  assert.equal(ui.input.files.length, 0);
  ui.elements['review-button'].fire('click');
  assert.equal(ui.elements['upload-request'].hidden, false);
});

test('filenames containing markup are rendered as text', () => {
  const ui = setup();
  ui.select([file('<img src=x onerror=alert(1)>.pdf')]);
  assert.match(ui.elements['selected-files'].children[0].children[0].textContent, /^<img/);
  assert.equal(ui.elements['selected-files'].children[0].children[0].children.length, 0);
});
