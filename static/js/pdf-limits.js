(function () {
  "use strict";

  let library;
  const libraryBase = "https://cdn.jsdelivr.net/npm/pdfjs-dist@5.4.624/build/";
  const pageError = "This PDF has too many pages. Choose a PDF with 500 pages or fewer.";
  const pixelError = "This PDF contains a page that is too large. Choose a PDF with smaller pages.";

  function loadLibrary() {
    if (!library) {
      library = import(`${libraryBase}pdf.mjs`).then(pdfjs => {
        pdfjs.GlobalWorkerOptions.workerSrc = `${libraryBase}pdf.worker.mjs`;
        return pdfjs;
      }).catch(error => {
        library = null;
        throw error;
      });
    }
    return library;
  }

  async function checkDocument(pdf, limits) {
    if (pdf.numPages > limits.maxPages) return pageError;
    for (let number = 1; number <= pdf.numPages; number += 1) {
      const page = await pdf.getPage(number);
      const viewport = page.getViewport({ scale: limits.dpi / 72 });
      page.cleanup();
      const { width, height } = viewport;
      if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0
          // Ignore floating point noise at integer pixel boundaries.
          || Math.ceil(width - 1e-7) * Math.ceil(height - 1e-7) > limits.maxPixels) return pixelError;
    }
    return null;
  }

  async function validate(file, limits) {
    let task;
    try {
      const pdfjs = await loadLibrary();
      task = pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false });
      const pdf = await task.promise;
      return await checkDocument(pdf, limits);
    } catch (error) {
      return "This PDF could not be checked. Please select another PDF.";
    } finally {
      if (task) await task.destroy().catch(() => {});
    }
  }

  function showError(message) {
    const popup = document.querySelector("#pdf-limit-error");
    if (!popup) return;
    popup.querySelector("[data-pdf-error-message]").textContent = message;
    popup.hidden = false;
  }

  window.PrintezePdfLimits = { validate, checkDocument, showError };
  document.addEventListener("DOMContentLoaded", () => {
    const popup = document.querySelector("#pdf-limit-error");
    popup?.querySelector("button").addEventListener("click", () => { popup.hidden = true; });
  });
}());
