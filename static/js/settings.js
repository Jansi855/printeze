const settingsForm = document.querySelector("[data-settings-form]");

if (settingsForm) {
  const status = settingsForm.querySelector("[data-settings-status]");

  const markUnsaved = (message = "You have unsaved changes.") => {
    settingsForm.classList.add("has-unsaved-changes");
    if (status) status.textContent = `${message} Select Save settings to apply them.`;
  };

  settingsForm.addEventListener("input", () => markUnsaved());
  settingsForm.addEventListener("change", () => markUnsaved());

  settingsForm.querySelectorAll("[data-dynamic-formset]").forEach((formset) => {
    const prefix = formset.dataset.prefix;
    const totalInput = formset.querySelector(`[name="${prefix}-TOTAL_FORMS"]`);
    const maxInput = formset.querySelector(`[name="${prefix}-MAX_NUM_FORMS"]`);
    const list = formset.querySelector("[data-formset-list]");
    const template = formset.querySelector("[data-formset-template]");
    const addButton = formset.querySelector("[data-formset-add]");
    const emptyState = formset.querySelector("[data-formset-empty]");
    if (!totalInput || !list || !template || !addButton) return;

    const activeRows = () => [...list.querySelectorAll("[data-formset-row]")]
      .filter((row) => !row.hidden);

    const syncState = () => {
      const activeCount = activeRows().length;
      const max = Number.parseInt(maxInput?.value || "0", 10);
      if (emptyState) emptyState.hidden = activeCount > 0;
      addButton.disabled = max > 0 && activeCount >= max;
    };

    addButton.addEventListener("click", () => {
      const index = Number.parseInt(totalInput.value, 10);
      list.insertAdjacentHTML(
        "beforeend",
        template.innerHTML.replaceAll("__prefix__", String(index)).trim()
      );
      totalInput.value = String(index + 1);
      const row = list.lastElementChild;
      row?.querySelector("input:not([type='hidden']), select, textarea")?.focus();
      syncState();
      markUnsaved(prefix === "pricing" ? "Pricing tier added." : "Request field added.");
    });

    list.addEventListener("click", (event) => {
      const removeButton = event.target.closest("[data-formset-remove]");
      if (!removeButton) return;
      const row = removeButton.closest("[data-formset-row]");
      const deleteInput = row?.querySelector("input[name$='-DELETE']");
      if (!row || !deleteInput) return;
      deleteInput.checked = true;
      row.hidden = true;
      syncState();
      markUnsaved(prefix === "pricing" ? "Pricing tier removed." : "Request field removed.");
    });

    syncState();
  });

  const hoursSection = settingsForm.querySelector("[data-hours-section]");
  if (hoursSection) {
    const rows = [...hoursSection.querySelectorAll("[data-hours-row]")];

    const syncClosedState = (row) => {
      const closed = row.querySelector("input[name$='-is_closed']");
      const timeInputs = row.querySelectorAll("input[type='time']");
      if (!closed) return;
      row.classList.toggle("is-closed", closed.checked);
      timeInputs.forEach((input) => { input.disabled = closed.checked; });
    };

    rows.forEach((row) => {
      const closed = row.querySelector("input[name$='-is_closed']");
      closed?.addEventListener("change", () => syncClosedState(row));
      syncClosedState(row);

      row.querySelector("[data-copy-hours]")?.addEventListener("click", () => {
        const sourceClosed = row.querySelector("input[name$='-is_closed']");
        const sourceTimes = [...row.querySelectorAll("input[type='time']")];
        rows.forEach((target) => {
          const targetClosed = target.querySelector("input[name$='-is_closed']");
          const targetTimes = [...target.querySelectorAll("input[type='time']")];
          if (sourceClosed && targetClosed) targetClosed.checked = sourceClosed.checked;
          targetTimes.forEach((input, index) => { input.value = sourceTimes[index]?.value || ""; });
          syncClosedState(target);
        });
        const day = row.querySelector(".hour-day")?.textContent.trim() || "Selected day";
        markUnsaved(`${day} timings copied to all days.`);
      });
    });
  }
}
