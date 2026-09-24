document.addEventListener("DOMContentLoaded", () => {
  const root = document.querySelector(".qr-customizer");
  const form = document.getElementById("qr-design-form");
  if (!root || !form) return;

  const livePreview = document.getElementById("qr-live-preview");
  const miniPreview = document.getElementById("qr-mini-preview");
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
  let savedSettings = JSON.parse(document.getElementById("qr-initial-settings").textContent);
  let revision = 0;
  let debounceTimer = null;
  let rendering = Promise.resolve(true);
  let dirtyPreview = false;

  const getSettings = () => ({
    qr_foreground_color: colorValue.value.toUpperCase(),
    poster_background_style: form.elements.poster_background_style.value,
    show_center_logo: form.elements.show_center_logo.checked,
    corner_style: form.elements.corner_style.value,
    show_shop_name: form.elements.show_shop_name.checked,
    instruction_text: form.elements.instruction_text.value.trim() || "Scan to upload your documents",
    bottom_tagline: form.elements.bottom_tagline.value.trim() || "Scan. Upload. Print. Deleted.",
  });

  const settingsQuery = () => {
    const params = new URLSearchParams();
    Object.entries(getSettings()).forEach(([key, value]) => params.set(key, String(value)));
    return params;
  };

  const endpoint = (base, params = settingsQuery()) => {
    const url = new URL(base, window.location.href);
    params.forEach((value, key) => url.searchParams.set(key, value));
    return url.toString();
  };

  const contrastWithWhite = (hex) => {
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

  const syncCounts = () => {
    document.querySelectorAll("[data-count-for]").forEach(counter => {
      counter.textContent = String(document.getElementById(counter.dataset.countFor).value.length);
    });
  };

  const markUnsaved = () => {
    const changed = JSON.stringify(getSettings()) !== JSON.stringify(savedSettings);
    saveState.textContent = changed ? "Unsaved changes" : "Saved design";
    saveState.classList.toggle("is-unsaved", changed);
  };

  const renderPreview = () => {
    clearTimeout(debounceTimer);
    if (!validateColour()) return Promise.resolve(false);
    dirtyPreview = false;
    const currentRevision = ++revision;
    const url = endpoint(root.dataset.previewUrl);
    updating.hidden = false;
    root.classList.add("is-rendering");
    rendering = new Promise(resolve => {
      const image = new Image();
      image.onload = () => {
        if (currentRevision !== revision) return resolve(false);
        livePreview.src = url;
        miniPreview.src = url;
        updating.hidden = true;
        root.classList.remove("is-rendering");
        actionError.textContent = "";
        resolve(true);
      };
      image.onerror = () => {
        if (currentRevision === revision) {
          updating.hidden = true;
          root.classList.remove("is-rendering");
          actionError.textContent = "We couldn’t update the preview. Please check your choices and try again.";
        }
        resolve(false);
      };
      image.src = url;
    });
    return rendering;
  };

  const schedulePreview = () => {
    dirtyPreview = true;
    clearTimeout(debounceTimer);
    updating.hidden = false;
    debounceTimer = setTimeout(renderPreview, 260);
  };

  const postSettings = async (url) => {
    const body = settingsQuery();
    body.set("csrfmiddlewaretoken", csrfToken);
    const response = await fetch(url, {
      method: "POST",
      body,
      headers: {"X-CSRFToken": csrfToken, "X-Requested-With": "XMLHttpRequest"},
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !payload.ok) throw new Error("settings");
    return payload;
  };

  const applySettings = settings => {
    colorValue.value = settings.qr_foreground_color;
    colorInput.value = settings.qr_foreground_color;
    form.querySelectorAll('[name="qr_foreground_color_preset"]').forEach(input => { input.checked = input.value === settings.qr_foreground_color; });
    form.querySelector(`[name="poster_background_style"][value="${settings.poster_background_style}"]`).checked = true;
    form.elements.show_center_logo.checked = settings.show_center_logo;
    form.querySelector(`[name="corner_style"][value="${settings.corner_style}"]`).checked = true;
    form.elements.show_shop_name.checked = settings.show_shop_name;
    form.elements.instruction_text.value = settings.instruction_text;
    form.elements.bottom_tagline.value = settings.bottom_tagline;
    syncCounts();
    validateColour();
  };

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

  form.addEventListener("input", event => {
    if (event.target.matches("textarea")) syncCounts();
    markUnsaved();
    schedulePreview();
  });
  form.addEventListener("change", () => {
    markUnsaved();
    schedulePreview();
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!form.reportValidity() || !validateColour()) return;
    const button = document.getElementById("qr-save");
    button.disabled = true;
    button.textContent = "Saving…";
    try {
      const payload = await postSettings(root.dataset.saveUrl);
      savedSettings = payload.settings;
      applySettings(savedSettings);
      markUnsaved();
      saveState.textContent = "Design saved";
    } catch (error) {
      saveState.textContent = "We couldn’t save your design. Please try again.";
    } finally {
      button.disabled = false;
      button.textContent = "Save Design";
    }
  });

  resetButton.addEventListener("click", async () => {
    resetButton.disabled = true;
    try {
      const response = await fetch(root.dataset.resetUrl, {
        method: "POST",
        body: new URLSearchParams({csrfmiddlewaretoken: csrfToken}),
        headers: {"X-CSRFToken": csrfToken, "X-Requested-With": "XMLHttpRequest"},
      });
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error("reset");
      savedSettings = payload.settings;
      applySettings(savedSettings);
      markUnsaved();
      await renderPreview();
      saveState.textContent = "Default design restored";
    } catch (error) {
      saveState.textContent = "We couldn’t reset your design. Please try again.";
    } finally {
      resetButton.disabled = false;
    }
  });

  downloadButton.addEventListener("click", async () => {
    actionError.textContent = "";
    downloadButton.disabled = true;
    const original = downloadButton.querySelector("strong").textContent;
    downloadButton.querySelector("strong").textContent = "Preparing poster…";
    try {
      if (dirtyPreview) await renderPreview();
      const previewReady = await rendering;
      if (!previewReady || !validateColour()) throw new Error("preview");
      const response = await fetch(endpoint(root.dataset.downloadUrl), {headers: {"X-Requested-With": "XMLHttpRequest"}});
      if (!response.ok || !(response.headers.get("Content-Type") || "").startsWith("image/png")) throw new Error("download");
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename="([^"]+)"/);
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
      downloadButton.querySelector("strong").textContent = original;
    }
  });

  printButton.addEventListener("click", async () => {
    if (dirtyPreview) await renderPreview();
    if (!validateColour()) return;
    window.open(endpoint(root.dataset.printUrl), "_blank", "noopener");
  });

  syncCounts();
  validateColour();
  markUnsaved();
});
