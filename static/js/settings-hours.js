(() => {
  document.querySelectorAll("[data-settings-toast]").forEach(toast => {
    const dismiss = () => toast.remove();
    toast.querySelector("[data-dismiss-toast]").addEventListener("click", dismiss);
    setTimeout(dismiss, 6000);
  });
  const form = document.querySelector("#shop-settings");
  if (!form) return;
  const rows = [...form.querySelectorAll(".settings-hour-row")];
  const control = (row, name) => row.querySelector(`[name$="-${name}"]`);
  rows.forEach(source => {
    source.querySelector("[data-copy-hours]")?.addEventListener("click", () => {
      rows.forEach(row => {
        ["is_closed", "opening_time", "closing_time"].forEach(name => {
          const input = control(row, name);
          const original = control(source, name);
          if (name === "is_closed") input.checked = original.checked;
          else input.value = original.value;
          input.dispatchEvent(new Event("change", {bubbles: true}));
        });
      });
      form.querySelector("[data-settings-status]").textContent = "Hours copied to all days · Save changes to apply.";
    });
  });
})();
