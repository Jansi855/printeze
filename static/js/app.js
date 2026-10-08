document.addEventListener("DOMContentLoaded", () => {
  const loaderNote = document.getElementById("loader-note");

const loaderMessages = [
  "No paper jam today!",
  "Still faster than the printer 😄",
  "Your PDF is stretching...",
  "Almost there...",
];

if (loaderNote) {
  let messageIndex = 0;

  setInterval(() => {
    messageIndex = (messageIndex + 1) % loaderMessages.length;
    loaderNote.textContent = loaderMessages[messageIndex];
  }, 2200);
}
  const uploadRequest = document.querySelector("#upload-request");
  const fileInput = uploadRequest?.querySelector('input[name="document"]');
  const fileName = document.querySelector("#file-name");
  const fileList = document.querySelector("#selected-files");
  let selectedFiles = [];
  let pendingPdfChecks = 0;
  let pdfChecks = Promise.resolve();

  const addSelectedFile = file => {
    const alreadySelected = selectedFiles.some(existing => (
      existing.name === file.name && existing.size === file.size
      && existing.lastModified === file.lastModified && existing.type === file.type
    ));
    if (!alreadySelected) selectedFiles.push(file);
  };

  const syncFiles = () => {
    const transfer = new DataTransfer();
    selectedFiles.forEach((file) => transfer.items.add(file));
    fileInput.files = transfer.files;
    fileName.textContent = selectedFiles.length
      ? `Selected Files (${selectedFiles.length})`
      : "No files selected";
    fileList.replaceChildren();
    selectedFiles.forEach((file, index) => {
      const row = document.createElement("li");
      const details = document.createElement("span");
      details.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button button-secondary button-small";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Remove ${file.name}`);
      remove.addEventListener("click", () => {
        selectedFiles.splice(index, 1);
        syncFiles();
        const remaining = fileList.querySelectorAll("button");
        (remaining[Math.min(index, remaining.length - 1)] || fileInput).focus();
      });
      row.append(details, remove);
      fileList.append(row);
    });
  };

  if (fileInput && fileName && fileList) {
    selectedFiles = Array.from(fileInput.files);
    fileInput.addEventListener("change", () => {
      const maxFileMb = Number(uploadRequest.dataset?.maxUploadSizeMb);
      const incoming = Array.from(fileInput.files).filter(file => {
        if (maxFileMb > 0 && file.size > maxFileMb * 1024 * 1024) {
          window.PrintezePdfLimits.showError(`File is too large. Choose a file that is ${maxFileMb} MB or smaller.`);
          return false;
        }
        return true;
      });
      fileInput.setCustomValidity("");
      if (!uploadRequest.dataset?.pdfMaxPages) {
        incoming.forEach(addSelectedFile);
        syncFiles();
        return;
      }
      const pdfs = incoming.filter(file => /\.pdf$/i.test(file.name));
      incoming.filter(file => !/\.pdf$/i.test(file.name)).forEach(addSelectedFile);
      syncFiles();
      if (!pdfs.length) return;
      pendingPdfChecks += 1;
      const buttons = [document.querySelector("#review-button"), document.querySelector("#submit-button")];
      buttons.forEach(button => { button.disabled = true; });
      fileName.textContent = "Checking PDF…";
      const limits = {
        maxPages: Number(uploadRequest.dataset.pdfMaxPages),
        maxPixels: Number(uploadRequest.dataset.pdfMaxPixels),
        dpi: Number(uploadRequest.dataset.pdfDpi),
      };
      pdfChecks = pdfChecks.then(async () => {
        for (const file of pdfs) {
          const message = await window.PrintezePdfLimits.validate(file, limits);
          if (message) window.PrintezePdfLimits.showError(message);
          else addSelectedFile(file);
        }
        syncFiles();
      }).finally(() => {
        pendingPdfChecks -= 1;
        buttons.forEach(button => { button.disabled = pendingPdfChecks > 0; });
      });
      return pdfChecks;
    });
    syncFiles();
  }

  document.querySelectorAll("[data-step]").forEach((button) =>
    button.addEventListener("click", () => {
      const input = button.parentElement.querySelector("input");
      input.value = Math.max(
        1,
        Math.min(20, Number(input.value || 1) + Number(button.dataset.step)),
      );
    }),
  );

  const pageWrap = document.querySelector("#page-range-wrap");
  const pageRadios = document.querySelectorAll('input[name="page_choice"]');
  const syncPages = () => {
    if (!pageWrap) return;
    const checked = document.querySelector('input[name="page_choice"]:checked');
    pageWrap.hidden = !checked || checked.value !== "custom";
  };
  pageRadios.forEach((radio) => radio.addEventListener("change", syncPages));
  syncPages();

  const review = document.querySelector("#print-review");
  const reviewButton = document.querySelector("#review-button");
  const editButton = document.querySelector("#edit-request");
  const namedFields = (name) =>
    Array.from(uploadRequest?.querySelectorAll("[name]") || []).filter(
      (field) => field.name === name,
    );
  const requestIsValid = () => {
    for (const field of uploadRequest?.querySelectorAll(
      "input, select, textarea",
    ) || []) {
      if (typeof field.reportValidity === "function" && !field.reportValidity())
        return false;
    }
    return true;
  };
  const fieldValue = (name) => {
    const fields = namedFields(name);
    const field = fields[0];
    if (!field) return "";
    if (fields.length > 1 || field.type === "radio") {
      const checked = fields.find((item) => item.checked);
      return checked?.parentElement?.innerText.trim() || checked?.value || "";
    }
    return field.options
      ? field.options[field.selectedIndex]?.text || field.value
      : field.value;
  };

  if (uploadRequest && review && reviewButton && editButton) {
    reviewButton.addEventListener("click", () => {
      if (pendingPdfChecks) return;
      if (!requestIsValid()) return;
      const files = Array.from(fileInput?.files || []);
      if (!files.length) {
        fileInput?.setCustomValidity("Choose a document to print.");
        fileInput?.reportValidity();
        fileInput?.setCustomValidity("");
        return;
      }
      const pageChoice = fieldValue("page_choice");
      const values = {
        "review-document": files.map((file) => file.name).join("\n"),
        "review-customer": fieldValue("customer_name"),
        "review-colour": fieldValue("color_mode"),
        "review-paper": fieldValue("paper_size"),
        "review-sides": fieldValue("print_side"),
        "review-copies": fieldValue("copies"),
        "review-pages": pageChoice.toLowerCase().includes("custom")
          ? fieldValue("page_range") || "Custom range"
          : "All pages",
        "review-orientation": fieldValue("orientation"),
      };
      Object.entries(values).forEach(([id, value]) => {
        document.getElementById(id).textContent = value;
      });
      review.querySelectorAll("[data-review-field]").forEach((output) => {
        output.textContent = fieldValue(output.dataset.reviewField);
      });
      uploadRequest.hidden = true;
      review.hidden = false;
      review.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    editButton.addEventListener("click", () => {
      review.hidden = true;
      uploadRequest.hidden = false;
      uploadRequest.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;

    if (!(form instanceof HTMLFormElement)) return;
    if (!form.matches("form[data-confirm]")) return;

    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  const rows = document.querySelector("#job-rows");
  if (rows) {
    let latest = rows.querySelector("tr[data-job-id]")?.dataset.jobId || "";
    const refreshRows = async () => {
      if (document.hidden) return;
      try {
        const params = new URLSearchParams(window.location.search);
        const response = await fetch(`${rows.dataset.fragmentUrl}?${params}`, {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) return;
        const incoming = response.headers.get("X-Printeze-Latest") || "";
        const html = await response.text();
        if (incoming && latest && incoming !== latest) {
          document.title = "New request · Printeze";
          setTimeout(() => {
            document.title = "Print jobs · Printeze";
          }, 4000);
        }
        rows.innerHTML = html;
        latest = incoming;
      } catch (error) {
        // The next polling interval will retry.
      }
    };
    window.setTimeout(refreshRows, 0);
    window.setInterval(refreshRows, 7000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshRows();
    });
  }

  const previewImage = document.querySelector("#preview-page-image");
  if (previewImage) {
    const sources = [
      ...document.querySelectorAll("#preview-sources [data-page-url]"),
    ].map((item) => item.dataset.pageUrl);
    const previous = document.querySelector("#preview-previous");
    const next = document.querySelector("#preview-next");
    const currentLabel = document.querySelector("#preview-current");
    let current = 0;
    const show = (page) => {
      current = Math.max(0, Math.min(sources.length - 1, page));
      previewImage.src = sources[current];
      previewImage.alt = `Preview page ${current + 1} of ${sources.length}`;
      currentLabel.textContent = current + 1;
      previous.disabled = current === 0;
      next.disabled = current === sources.length - 1;
    };
    previous.addEventListener("click", () => show(current - 1));
    next.addEventListener("click", () => show(current + 1));
  }
});
document.addEventListener("DOMContentLoaded", () => {
  
  const loader = document.getElementById("page-loader");

  if (!loader) return;

  let loaderTimer = null;

  function showLoader() {
    loader.classList.add("is-active");
    loader.setAttribute("aria-hidden", "false");
  }

  function hideLoader() {
    loader.classList.remove("is-active");
    loader.setAttribute("aria-hidden", "true");
  }

  document.querySelectorAll("a[href]").forEach((link) => {
    link.addEventListener("click", (event) => {
      const href = link.getAttribute("href");

      if (
        !href ||
        href.startsWith("#") ||
        href.startsWith("mailto:") ||
        href.startsWith("tel:") ||
        link.target === "_blank" ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }

      loaderTimer = setTimeout(() => {
        showLoader();
      }, 400);
    });
  });

  window.addEventListener("pageshow", () => {
    clearTimeout(loaderTimer);
    hideLoader();
  });
});