(() => {
  const editor = document.querySelector('[data-pricing-editor]');
  if (!editor) return;
  const list = editor.querySelector('[data-pricing-list]');
  const total = editor.querySelector('[name="pricing-TOTAL_FORMS"]');
  const max = Number(editor.querySelector('[name="pricing-MAX_NUM_FORMS"]').value);
  const add = editor.querySelector('[data-add-tier]');
  const sync = () => {
    const rows = [...list.querySelectorAll('[data-pricing-row]')];
    let active = 0;
    rows.forEach(row => {
      const removed = row.querySelector('[name$="-DELETE"]').checked;
      row.classList.toggle('is-removed', removed);
      row.querySelector('[data-remove-tier]').textContent = removed ? 'Undo removal' : 'Remove';
      row.querySelector('.pricing-tier-fields').hidden = removed;
      const modes = [...row.querySelectorAll('[name$="-color_modes"]:checked')].map(i => i.value === 'BW' ? 'B/W' : 'Colour');
      const sizes = [...row.querySelectorAll('[name$="-paper_sizes"]:checked')].map(i => i.value);
      row.querySelector('[data-pricing-note]').textContent = removed ? 'This tier will be removed when you save.' : modes.length === 2 && sizes.length === 2 ? 'Default rate for all prints. Specific rates override this.' : modes.length && sizes.length ? `Applies to ${modes.join(' and ')} on ${sizes.join(' and ')}.` : 'Select at least one print mode and one paper size.';
      if (!removed) active++;
    });
    editor.querySelector('[data-pricing-empty]').hidden = active > 0;
    add.disabled = Number(total.value) >= max;
  };
  add.addEventListener('click', () => {
    const index = Number(total.value);
    if (index >= max) return;
    list.insertAdjacentHTML('beforeend', editor.querySelector('[data-pricing-template]').innerHTML.replaceAll('__prefix__', String(index)));
    total.value = String(index + 1);
    const row = list.lastElementChild;
    row.querySelector('[name$="-min_pages"]').value = '1';
    row.querySelector('[name$="-color_modes"]').focus();
    row.dispatchEvent(new Event('change', {bubbles: true}));
    sync();
  });
  list.addEventListener('click', event => {
    const button = event.target.closest('[data-remove-tier]');
    if (!button) return;
    const field = button.closest('[data-pricing-row]').querySelector('[name$="-DELETE"]');
    field.checked = !field.checked;
    field.dispatchEvent(new Event('change', {bubbles: true}));
  });
  list.addEventListener('change', sync);
  sync();
})();
