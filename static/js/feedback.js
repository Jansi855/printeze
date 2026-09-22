(() => {
  document.querySelectorAll('.printeze-feedback [data-feedback-stars]').forEach((stars) => {
    const inputs = [...stars.querySelectorAll('input[type="radio"]')];
    const sync = () => {
      const selected = Number(inputs.find((input) => input.checked)?.value || 0);
      inputs.forEach((input) => {
        const active = Number(input.value) <= selected;
        input.closest('label').classList.toggle('is-selected', active);
        input.closest('label').querySelector('[aria-hidden]').textContent = active ? '★' : '☆';
      });
    };
    inputs.forEach((input) => input.addEventListener('change', sync));
    sync();
  });

  document.querySelectorAll('.printeze-feedback [data-feedback-open]').forEach((opener) => {
    const modal = opener.parentElement.querySelector('dialog');
    if (!modal || typeof modal.showModal !== 'function') return;
    opener.addEventListener('click', (event) => {
      event.preventDefault();
      modal.showModal();
    });
    modal.querySelectorAll('[data-feedback-close]').forEach((button) => {
      button.addEventListener('click', () => modal.close());
    });
    // Native dialog provides Escape handling and keeps focus inside the modal.
    modal.addEventListener('close', () => opener.focus());
    const share = modal.querySelector('[data-feedback-share]');
    modal.addEventListener('change', () => {
      const selected = modal.querySelector('input:checked');
      const url = new URL(opener.href, window.location.href);
      if (selected) url.searchParams.set('rating', selected.value);
      share.href = url.href;
    });
  });

  document.querySelectorAll('.printeze-feedback[data-feedback-reminder]').forEach((reminder) => {
    if (typeof reminder.showModal !== 'function') return;
    reminder.querySelectorAll('[data-feedback-reminder-close]').forEach((button) => {
      button.addEventListener('click', () => reminder.close());
    });
    reminder.showModal();
  });

  document.querySelectorAll('.printeze-feedback [data-feedback-form]').forEach((form) => {
    const issue = form.querySelector('[data-feedback-issue]');
    const description = issue.querySelector('textarea');
    const syncIssue = () => {
      const hadIssue = form.querySelector('input[name="had_issue"]:checked')?.value === 'yes';
      issue.hidden = !hadIssue;
      description.required = hadIssue;
      description.disabled = !hadIssue;
    };
    form.querySelectorAll('input[name="had_issue"]').forEach((input) => input.addEventListener('change', syncIssue));
    syncIssue();
    const submit = form.querySelector('button[type="submit"]');
    let submitting = false;
    form.addEventListener('submit', (event) => {
      if (submitting) {
        event.preventDefault();
        return;
      }
      submitting = true;
      submit.disabled = true;
      submit.textContent = 'Submitting…';
    });
    window.addEventListener('pageshow', () => {
      submitting = false;
      submit.disabled = false;
      submit.textContent = 'Submit Feedback';
      syncIssue();
    });
  });
})();
