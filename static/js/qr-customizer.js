document.addEventListener("DOMContentLoaded", () => {
  const root = document.querySelector(".qr-customizer");
  const form = document.getElementById("qr-design-form");
  if (!root || !form) return;

  const panel = document.getElementById("qr-customization-panel");
  const customizeButton = document.getElementById("qr-customize");
  const preview = document.getElementById("qr-live-preview");
  const updating = document.getElementById("qr-updating");
  const saveState = document.getElementById("qr-save-state");
  const actionError = document.getElementById("qr-action-error");
  const downloadButton = document.getElementById("qr-download");
  const printButton = document.getElementById("qr-print");
  const resetButton = document.getElementById("qr-reset");
  const colorInput = document.getElementById("qr-custom-color");
  const colorValue = document.getElementById("qr-color-value");
  const colorWarning = document.getElementById("qr-color-warning");
  const csrfToken = form.querySelector("[name=csrfmiddlewaretoken]").value;
  const defaults = JSON.parse(document.getElementById("qr-default-settings").textContent);
  let savedSettings = JSON.parse(document.getElementById("qr-initial-settings").textContent);
  let revision = 0;
  let debounceTimer;

  const getSettings = () => ({
    qr_foreground_color: colorValue.value.toUpperCase(),
    poster_background_style: form.elements.poster_background_style.value,
    show_center_logo: form.elements.show_center_logo.checked,
    corner_style: form.elements.corner_style.value,
    show_shop_name: form.elements.show_shop_name.checked,
  });

  const endpoint = (base, settings = null) => {
    const url = new URL(base, window.location.href);
    if (settings) Object.entries(settings).forEach(([key, value]) => url.searchParams.set(key, String(value)));
    return url.toString();
  };

  const contrastWithWhite = hex => {
    const rgb = [1, 3, 5].map(index => parseInt(hex.slice(index, index + 2), 16) / 255);
    const linear = rgb.map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    return 1.05 / (0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2] + 0.05);
  };

  const validateColour = () => {
    const colour = colorValue.value.toUpperCase();
    const valid = /^#[0-9A-F]{6}$/.test(colour) && contrastWithWhite(colour) >= 4.5;
    colorWarning.textContent = valid ? "" : "Choose a darker colour so the QR remains easy to scan.";
    colorInput.setAttribute("aria-invalid", String(!valid));
    return valid;
  };

  const applySettings = settings => {
    colorValue.value = settings.qr_foreground_color;
    colorInput.value = settings.qr_foreground_color;
    form.querySelectorAll('[name="qr_foreground_color_preset"]').forEach(input => { input.checked = input.value === settings.qr_foreground_color; });
    form.querySelector(`[name="poster_background_style"][value="${settings.poster_background_style}"]`).checked = true;
    form.elements.show_center_logo.checked = settings.show_center_logo;
    form.querySelector(`[name="corner_style"][value="${settings.corner_style}"]`).checked = true;
    form.elements.show_shop_name.checked = settings.show_shop_name;
    validateColour();
  };

  const showPreview = url => {
    const currentRevision = ++revision;
    updating.hidden = false;
    root.classList.add("is-rendering");
    const image = new Image();
    image.onload = () => {
      if (currentRevision !== revision) return;
      preview.src = url;
      updating.hidden = true;
      root.classList.remove("is-rendering");
      actionError.textContent = "";
    };
    image.onerror = () => {
      if (currentRevision !== revision) return;
      updating.hidden = true;
      root.classList.remove("is-rendering");
      actionError.textContent = "We couldn’t update the preview. Please try again.";
    };
    image.src = url;
  };

  const schedulePreview = () => {
    clearTimeout(debounceTimer);
    if (!validateColour()) return;
    debounceTimer = setTimeout(() => showPreview(endpoint(root.dataset.previewUrl, getSettings())), 220);
  };

  const closeEditor = () => {
    clearTimeout(debounceTimer);
    ++revision;
    applySettings(savedSettings);
    panel.hidden = true;
    root.classList.remove("is-editing", "is-rendering");
    customizeButton.setAttribute("aria-expanded", "false");
    updating.hidden = true;
    if (!preview.dataset.previewSrc) showPreview(endpoint(root.dataset.previewUrl));
    customizeButton.focus();
  };

  customizeButton.addEventListener("click", () => {
    if (!panel.hidden) { closeEditor(); return; }
    panel.hidden = false;
    root.classList.add("is-editing");
    customizeButton.setAttribute("aria-expanded", "true");
    saveState.textContent = "";
    if (preview.dataset.previewSrc) showPreview(endpoint(root.dataset.previewUrl, getSettings()));
    panel.querySelector("input:not([type=hidden])").focus();
  });
  document.getElementById("qr-cancel").addEventListener("click", () => {
    saveState.textContent = "";
    closeEditor();
  });
  resetButton.addEventListener("click", () => {
    applySettings(defaults);
    saveState.textContent = "Default design ready to save";
    schedulePreview();
  });

  form.querySelectorAll('[name="qr_foreground_color_preset"]').forEach(input => {
    input.addEventListener("change", () => {
      if (!input.checked) return;
      colorValue.value = input.value;
      colorInput.value = input.value;
    });
  });
  colorInput.addEventListener("input", () => {
    colorValue.value = colorInput.value.toUpperCase();
    form.querySelectorAll('[name="qr_foreground_color_preset"]').forEach(input => { input.checked = false; });
  });
  const onChange = () => {
    saveState.textContent = "Unsaved changes";
    schedulePreview();
  };
  form.addEventListener("input", onChange);
  form.addEventListener("change", onChange);

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!form.reportValidity() || !validateColour()) return;
    const button = document.getElementById("qr-save");
    button.disabled = true;
    button.textContent = "Saving…";
    try {
      const body = new URLSearchParams(getSettings());
      body.set("csrfmiddlewaretoken", csrfToken);
      const response = await fetch(root.dataset.saveUrl, {
        method: "POST", body,
        headers: {"X-CSRFToken": csrfToken, "X-Requested-With": "XMLHttpRequest"},
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !payload.ok) throw new Error("save");
      savedSettings = payload.settings;
      closeEditor();
      saveState.textContent = "✓ QR design saved";
    } catch (error) {
      saveState.textContent = "We couldn’t save your design. Please try again.";
    } finally {
      button.disabled = false;
      button.textContent = "Save Design";
    }
  });

  downloadButton.addEventListener("click", async () => {
    actionError.textContent = "";
    downloadButton.disabled = true;
    try {
      const response = await fetch(root.dataset.downloadUrl, {headers: {"X-Requested-With": "XMLHttpRequest"}});
      if (!response.ok || !(response.headers.get("Content-Type") || "").startsWith("image/png")) throw new Error("download");
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const match = (response.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/);
      link.href = objectUrl;
      link.download = match ? match[1] : "printeze-qr-poster.png";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (error) {
      actionError.textContent = "We couldn’t prepare your poster. Please try again.";
    } finally {
      downloadButton.disabled = false;
    }
  });
  printButton.addEventListener("click", () => window.open(root.dataset.printUrl, "_blank", "noopener"));
  validateColour();
});
