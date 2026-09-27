document.addEventListener("DOMContentLoaded", () => {
  const filters = document.querySelector("[data-platform-report-filters]");
  if (!filters) return;

  const period = filters.querySelector('[name="period"]');
  const fields = Array.from(filters.querySelectorAll("[data-period-field]"));
  let preserveErrors = true;
  const updateFields = () => {
    fields.forEach(field => {
      const relevant = field.dataset.periodField.split(" ").includes(period.value);
      const hasError = preserveErrors && Boolean(field.querySelector(".errorlist"));
      field.hidden = !relevant && !hasError;
      field.querySelectorAll("input, select").forEach(input => {
        input.disabled = !relevant && !hasError;
      });
    });
  };

  period.addEventListener("change", () => {
    preserveErrors = false;
    updateFields();
  });
  updateFields();
});
