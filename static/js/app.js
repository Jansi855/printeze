document.addEventListener("DOMContentLoaded", () => {
  const fileInput = document.querySelector('#upload-form input[name="document"]');
  const fileName = document.querySelector("#file-name");
  const fileList = document.querySelector("#selected-files");
  let selectedFiles = [];

  const syncFiles = () => {
    const transfer = new DataTransfer();
    selectedFiles.forEach(file => transfer.items.add(file));
    fileInput.files = transfer.files;
    fileName.textContent = selectedFiles.length ? `Selected Files (${selectedFiles.length})` : "No files selected";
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
      Array.from(fileInput.files).forEach(file => {
        const alreadySelected = selectedFiles.some(existing => (
          existing.name === file.name
          && existing.size === file.size
          && existing.lastModified === file.lastModified
          && existing.type === file.type
        ));
        if (!alreadySelected) selectedFiles.push(file);
      });
      fileInput.setCustomValidity("");
      syncFiles();
    });
    syncFiles();
  }

  document.querySelectorAll("[data-step]").forEach(button => button.addEventListener("click", () => {
    const input = button.parentElement.querySelector("input");
    input.value = Math.max(1, Math.min(20, Number(input.value || 1) + Number(button.dataset.step)));
  }));

  const pageWrap = document.querySelector("#page-range-wrap");
  const pageRadios = document.querySelectorAll('input[name="page_choice"]');
  const syncPages = () => {
    if (!pageWrap) return;
    const checked = document.querySelector('input[name="page_choice"]:checked');
    pageWrap.hidden = !checked || checked.value !== "custom";
  };
  pageRadios.forEach(radio => radio.addEventListener("change", syncPages));
  syncPages();

  const uploadForm = document.querySelector("#upload-form");
  const review = document.querySelector("#print-review");
  const reviewButton = document.querySelector("#review-button");
  const editButton = document.querySelector("#edit-request");
  const fieldValue = name => {
    const field = uploadForm?.elements[name];
    if (!field) return "";
    if (field instanceof RadioNodeList) {
      const checked = [...field].find(item => item.checked);
      return checked?.parentElement?.innerText.trim() || checked?.value || "";
    }
    return field.options ? field.options[field.selectedIndex]?.text || field.value : field.value;
  };

  if (uploadForm && review && reviewButton && editButton) {
    reviewButton.addEventListener("click", () => {
      if (!uploadForm.reportValidity()) return;
      const files = Array.from(fileInput?.files || []);
      if (!files.length) {
        fileInput?.setCustomValidity("Choose a document to print.");
        fileInput?.reportValidity();
        fileInput?.setCustomValidity("");
        return;
      }
      const pageChoice = fieldValue("page_choice");
      const values = {
        "review-document": files.map(file => file.name).join("\n"),
        "review-customer": fieldValue("customer_name"),
        "review-colour": fieldValue("color_mode"),
        "review-paper": fieldValue("paper_size"),
        "review-sides": fieldValue("print_side"),
        "review-copies": fieldValue("copies"),
        "review-pages": pageChoice.toLowerCase().includes("custom") ? fieldValue("page_range") || "Custom range" : "All pages",
        "review-orientation": fieldValue("orientation"),
      };
      Object.entries(values).forEach(([id, value]) => { document.getElementById(id).textContent = value; });
      uploadForm.hidden = true;
      review.hidden = false;
      review.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    editButton.addEventListener("click", () => {
      review.hidden = true;
      uploadForm.hidden = false;
      uploadForm.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    // The resumable uploader owns its submit state and retry lifecycle.
    if (!uploadForm.dataset?.resumableInitUrl) {
      let submitting = false;
      uploadForm.addEventListener("submit", event => {
        if (submitting || !uploadForm.reportValidity()) {
          event.preventDefault();
          return;
        }
        submitting = true;
        editButton.disabled = true;
        const button = document.querySelector("#submit-button");
        button.disabled = true;
        button.querySelector(".button-label").textContent = "Uploading your files…";
      });
    }
  }

  document.querySelectorAll("form[data-confirm]").forEach(form => form.addEventListener("submit", event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  }));

  const rows = document.querySelector("#job-rows");
  if (rows) {
    let latest = rows.querySelector("tr[data-job-id]")?.dataset.jobId || "";
    setInterval(async () => {
      if (document.hidden) return;
      try {
        const params = new URLSearchParams(window.location.search);
        const response = await fetch(`${rows.dataset.fragmentUrl}?${params}`, { headers: { "X-Requested-With": "XMLHttpRequest" } });
        if (!response.ok) return;
        const incoming = response.headers.get("X-Printeze-Latest") || "";
        const html = await response.text();
        if (incoming && latest && incoming !== latest) {
          document.title = "New request · Printeze";
          setTimeout(() => { document.title = "Print queue · Printeze"; }, 4000);
        }
        rows.innerHTML = html;
        latest = incoming;
      } catch (error) {
        // The next polling interval will retry.
      }
    }, 7000);
  }

  const previewImage = document.querySelector("#preview-page-image");
  if (previewImage) {
    const sources = [...document.querySelectorAll("#preview-sources [data-page-url]")].map(item => item.dataset.pageUrl);
    const previous = document.querySelector("#preview-previous");
    const next = document.querySelector("#preview-next");
    const currentLabel = document.querySelector("#preview-current");
    let current = 0;
    const show = page => {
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
