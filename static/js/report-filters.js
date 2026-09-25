document.querySelectorAll("[data-report-filter]").forEach((form) => {
  const period = form.querySelector("[data-report-period]");
  const dayField = form.querySelector("[data-report-day-field]");
  const dateInput = dayField?.querySelector('input[type="date"]');
  if (!period || !dayField || !dateInput) return;

  const syncPeriod = () => {
    const showDay = period.value === "day";
    dayField.hidden = !showDay;
    dateInput.disabled = !showDay;
    dateInput.required = showDay;
    form.classList.toggle("report-filter-history", !showDay);
  };

  period.addEventListener("change", syncPeriod);
  window.addEventListener("pageshow", syncPeriod);
  syncPeriod();
});
