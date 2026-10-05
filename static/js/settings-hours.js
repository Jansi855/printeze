(() => {
  document.querySelectorAll('[data-settings-toast]').forEach(toast => {
    const dismiss = () => toast.remove();
    toast.querySelector('[data-dismiss-toast]').addEventListener('click', dismiss);
    setTimeout(dismiss, 6000);
  });
  const form = document.querySelector('#shop-settings');
  if (!form) return;
  const rows = [...form.querySelectorAll('.settings-hour-row')];
  const control = (row, name) => row.querySelector(`[name$="-${name}"]`);
  const applyHours = (opens, closes) => {
    rows.forEach(row => {
      [['opening_time', opens], ['closing_time', closes]].forEach(([name, value]) => {
        const input = control(row, name);
        input.value = value;
        input.dispatchEvent(new Event('change', {bubbles: true}));
      });
    });
  };
  rows.forEach(source => {
    source.querySelector('[data-copy-hours]')?.addEventListener('click', () => {
      const opens = control(source, 'opening_time');
      const closes = control(source, 'closing_time');
      if (!opens.value || !closes.value) {
        form.querySelector('[data-settings-status]').textContent = 'Enter opening and closing times before copying.';
        (!opens.value ? opens : closes).focus();
        return;
      }
      applyHours(opens.value, closes.value);
      form.querySelector('[data-settings-status]').textContent = 'Hours copied to all days · Save changes to apply.';
    });
  });
  form.querySelector('[data-default-hours]')?.addEventListener('click', () => {
    applyHours('09:00', '17:00');
    form.querySelector('[data-settings-status]').textContent = '9 am–5 pm applied to every day · Save changes to apply.';
  });
})();
