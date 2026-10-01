const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '../static/js/app.js'), 'utf8');

function setup(pdfValidator) {
  class Element {
    constructor(properties = {}) {
      Object.assign(this, { listeners: {}, children: [], files: [], textContent: '', hidden: false }, properties);
    }
    addEventListener(type, callback) { this.listeners[type] = callback; }
    fire(type) {
      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      const result = this.listeners[type]?.(event);
      return result?.then ? result : event;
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
  const errors = [];
  if (pdfValidator) {
    elements['upload-request'].dataset = { maxUploadSizeMb: '200', pdfMaxPages: '500', pdfMaxPixels: '40000000', pdfDpi: '300' };
    context.window = { PrintezePdfLimits: { validate: pdfValidator, showError: message => errors.push(message) } };
  }
  vm.runInNewContext(source, context);
  return { input, elements, errors, select(files) { input.files = files; return input.fire('change'); } };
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

test('PDF checks block Review until complete and reject only the failing file', async () => {
  let finish;
  const ui = setup(() => new Promise(resolve => { finish = resolve; }));
  const checking = ui.select([file('too-many-pages.pdf')]);
  assert.equal(ui.elements['review-button'].disabled, true);
  assert.equal(ui.elements['submit-button'].disabled, true);
  ui.elements['review-button'].fire('click');
  assert.equal(ui.elements['upload-request'].hidden, false);
  await Promise.resolve();
  finish('This PDF has too many pages. Choose a PDF with 500 pages or fewer.');
  await checking;
  assert.equal(ui.input.files.length, 0);
  assert.equal(ui.errors.length, 1);
  assert.equal(ui.elements['review-button'].disabled, false);
});

test('overlapping PDF selections retain valid files and show generic rejection messages', async () => {
  const ui = setup(async (selected, limits) => {
    assert.equal(limits.dpi, 300);
    return selected.name === 'large-page.pdf' ? 'This PDF contains a page that is too large.' : null;
  });
  const first = ui.select([file('valid.pdf'), file('large-page.pdf')]);
  const second = ui.select([file('second.pdf')]);
  await Promise.all([first, second]);
  assert.deepEqual(Array.from(ui.input.files, selected => selected.name), ['valid.pdf', 'second.pdf']);
  assert.equal(ui.errors.length, 1);
  assert.equal(ui.elements['submit-button'].disabled, false);
  ui.elements['review-button'].fire('click');
  assert.equal(ui.elements['review-document'].textContent, 'valid.pdf\nsecond.pdf');
});

test('200 MB is inclusive and oversized PDFs are rejected before PDF inspection', async () => {
  const inspected = [];
  const ui = setup(async selected => { inspected.push(selected.name); return null; });
  const limit = 200 * 1024 * 1024;
  await ui.select([
    { ...file('at-limit.pdf'), size: limit },
    { ...file('over-limit.pdf'), size: limit + 1 },
  ]);
  assert.deepEqual(inspected, ['at-limit.pdf']);
  assert.deepEqual(Array.from(ui.input.files, selected => selected.name), ['at-limit.pdf']);
  assert.deepEqual(ui.errors, ['File is too large. Choose a file that is 200 MB or smaller.']);
});

test('local size rejection applies to every supported format and retains existing files', async () => {
  const ui = setup(() => { throw new Error('Oversized PDFs must not be read'); });
  ui.select([{ ...file('existing.png'), type: 'image/png' }]);
  for (const extension of ['pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx', 'ppt', 'pptx']) {
    await ui.select([{ ...file(`oversized.${extension}`), size: 200 * 1024 * 1024 + 1 }]);
    assert.deepEqual(Array.from(ui.input.files, selected => selected.name), ['existing.png']);
  }
  assert.equal(ui.errors.length, 8);
  assert.equal(ui.elements['review-button'].disabled, undefined);
});

test('file size limit applies per file, not to the combined selection', () => {
  const ui = setup(async () => null);
  const limit = 200 * 1024 * 1024;
  ui.select([
    { ...file('first.png'), size: limit, type: 'image/png' },
    { ...file('second.png'), size: limit, type: 'image/png' },
  ]);
  assert.equal(ui.input.files.length, 2);
  assert.equal(ui.errors.length, 0);
});

const pdfLimitWindow = {};
vm.runInNewContext(readFileSync(join(__dirname, '../static/js/pdf-limits.js'), 'utf8'), {
  window: pdfLimitWindow, document: { addEventListener() {} },
});
const pdfLimitConfig = { maxPages: 500, maxPixels: 40000000, dpi: 300 };
const pdfFixture = (numPages, width = 595, height = 842) => ({
  numPages,
  async getPage() {
    return { getViewport: ({ scale }) => ({ width: width * scale, height: height * scale }), cleanup() {} };
  },
});

test('500 pages are accepted and 501 pages are rejected before loading any page', async () => {
  assert.equal(await pdfLimitWindow.PrintezePdfLimits.checkDocument(pdfFixture(500), pdfLimitConfig), null);
  const tooMany = pdfFixture(501);
  tooMany.getPage = () => { throw new Error('Page inspection must not run'); };
  assert.match(await pdfLimitWindow.PrintezePdfLimits.checkDocument(tooMany, pdfLimitConfig), /500 pages or fewer/);
});

test('per-page pixel budget is inclusive and calculated at 300 DPI', async () => {
  assert.equal(await pdfLimitWindow.PrintezePdfLimits.checkDocument(pdfFixture(1, 2400, 960), pdfLimitConfig), null);
  assert.match(await pdfLimitWindow.PrintezePdfLimits.checkDocument(pdfFixture(1, 2401, 960), pdfLimitConfig), /page that is too large/);
});

test('every PDF page is checked and rotated page dimensions use the same budget', async () => {
  const mixed = pdfFixture(2);
  mixed.getPage = number => pdfFixture(1, number === 2 ? 2401 : 595, 960).getPage();
  assert.match(await pdfLimitWindow.PrintezePdfLimits.checkDocument(mixed, pdfLimitConfig), /page that is too large/);
  assert.equal(await pdfLimitWindow.PrintezePdfLimits.checkDocument(pdfFixture(1, 960, 2400), pdfLimitConfig), null);
});
