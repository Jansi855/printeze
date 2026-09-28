(() => {
  const form = document.querySelector("[data-print-details]");
  if (!form) return;

  const copiesInput = form.querySelector("[name='actual_copies']");
  const pagesInput = form.querySelector("[name='pages_per_copy']");
  const totalOutput = form.querySelector("[data-total-pages]");
  const chargeOutput = form.querySelector("[data-estimated-charge]");
  const tierData = document.getElementById("print-pricing-tiers");
  const tiers = tierData ? JSON.parse(tierData.textContent) : [];
  const initialCopies = Number(form.dataset.initialCopies);
  const initialPages = Number(form.dataset.initialPages);
  const initialPrice = form.dataset.initialPrice === "" ? null : Number(form.dataset.initialPrice);

  const positiveInteger = (input) => {
    const raw = input?.value.trim() || "";
    return /^\d+$/.test(raw) && Number(raw) >= 1 ? Number(raw) : null;
  };

  const rateForPages = (pageCount) => {
    let rate = null;
    tiers.forEach((tier) => {
      if (Number(tier.min_pages) <= pageCount) rate = Number(tier.rate_per_page);
    });
    return rate;
  };

  const updateTotals = () => {
    const copies = positiveInteger(copiesInput);
    const pages = positiveInteger(pagesInput);
    if (!copies || !pages) {
      totalOutput.textContent = "Unknown";
      chargeOutput.textContent = "Not calculated";
      return;
    }

    const totalPages = copies * pages;
    totalOutput.textContent = String(totalPages);
    if (copies === initialCopies && pages === initialPages && initialPrice !== null) {
      chargeOutput.textContent = `₹${initialPrice.toFixed(2)}`;
      return;
    }
    const rate = rateForPages(totalPages);
    chargeOutput.textContent = rate === null ? "Not calculated" : `₹${(totalPages * rate).toFixed(2)}`;
  };

  form.querySelectorAll("[data-copy-step]").forEach((button) => {
    button.addEventListener("click", () => {
      const current = positiveInteger(copiesInput) || 1;
      const next = Math.min(32767, Math.max(1, current + Number(button.dataset.copyStep)));
      copiesInput.value = String(next);
      copiesInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
  });

  copiesInput?.addEventListener("input", updateTotals);
  pagesInput?.addEventListener("input", updateTotals);
  updateTotals();
})();
