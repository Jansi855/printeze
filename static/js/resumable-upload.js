(function () {
  "use strict";

  const retryDelays = [1000, 2000, 4000, 8000, 15000, 15000, 15000];

  function sleep(milliseconds) {
    return new Promise(resolve => window.setTimeout(resolve, milliseconds));
  }

  function readStored(key) {
    try {
      return JSON.parse(window.sessionStorage.getItem(key));
    } catch (error) {
      return null;
    }
  }

  function saveStored(key, value) {
    try {
      window.sessionStorage.setItem(key, JSON.stringify(value));
    } catch (error) {
      return;
    }
  }

  function removeStored(key) {
    try {
      window.sessionStorage.removeItem(key);
    } catch (error) {
      return;
    }
  }

  async function jsonRequest(url, csrfToken, body) {
    const response = await window.fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
        "X-Requested-With": "XMLHttpRequest",
      },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok) {
      const requestError = new Error(data.error || "The upload request failed.");
      requestError.status = response.status;
      requestError.data = data;
      throw requestError;
    }
    return data;
  }

  function uploadPart(url, blob, onProgress) {
    return new Promise((resolve, reject) => {
      const request = new window.XMLHttpRequest();
      request.open("PUT", url);
      request.timeout = 120000;
      request.upload.addEventListener("progress", event => {
        if (event.lengthComputable) onProgress(event.loaded);
      });
      request.addEventListener("load", () => {
        if (request.status >= 200 && request.status < 300) {
          onProgress(blob.size);
          resolve();
          return;
        }
        const error = new Error(`Storage returned HTTP ${request.status}.`);
        error.status = request.status;
        reject(error);
      });
      request.addEventListener("error", () => reject(new Error("The network connection was interrupted.")));
      request.addEventListener("timeout", () => reject(new Error("The upload timed out.")));
      request.send(blob);
    });
  }

  async function uploadPartWithRetry(task, onProgress, setStatus) {
    let lastError;
    for (let attempt = 0; attempt <= retryDelays.length; attempt += 1) {
      if (attempt > 0) {
        const delay = retryDelays[attempt - 1] + Math.floor(Math.random() * 500);
        setStatus("Connection interrupted. Retrying the unfinished part...");
        await sleep(delay);
      }
      try {
        await uploadPart(task.part.url, task.file.slice(task.part.start, task.part.end), onProgress);
        return;
      } catch (error) {
        lastError = error;
        if (error.status === 401 || error.status === 403) {
          error.expiredUrl = true;
          throw error;
        }
        if (error.status && error.status < 500) throw error;
      }
    }
    throw lastError;
  }

  async function runQueue(tasks, concurrency, worker) {
    let next = 0;
    async function run() {
      while (next < tasks.length) {
        const task = tasks[next];
        next += 1;
        await worker(task);
      }
    }
    await Promise.all(Array.from({ length: Math.min(concurrency, tasks.length) }, run));
  }

  function formPayload(form, files) {
    const payload = {};
    new window.FormData(form).forEach((value, key) => {
      if (key !== "document" && key !== "csrfmiddlewaretoken") payload[key] = value;
    });
    payload.files = files.map(file => ({
      name: file.name,
      size: file.size,
      type: file.type,
      last_modified: file.lastModified,
    }));
    return payload;
  }

  function uploadSignature(payload) {
    const resumableFields = { ...payload };
    delete resumableFields.submission_token;
    return JSON.stringify(resumableFields);
  }

  function firstValidationError(error) {
    const fields = error.data && error.data.fields;
    if (!fields) return error.message;
    const messages = Object.values(fields).flat();
    return messages[0] || error.message;
  }

  function restoreSavedFields(form, saved) {
    if (!saved || !saved.signature) return;
    try {
      const payload = JSON.parse(saved.signature);
      Object.entries(payload).forEach(([name, value]) => {
        if (name === "files") return;
        const field = form.elements[name];
        if (!field) return;
        if (typeof field.length === "number" && !field.tagName) {
          Array.from(field).forEach(option => { option.checked = option.value === value; });
        } else {
          field.value = value;
        }
        if (field.dispatchEvent && window.Event) {
          field.dispatchEvent(new window.Event("change", { bubbles: true }));
        }
      });
      const fileLabel = document.querySelector("#file-name");
      if (fileLabel) fileLabel.textContent = "Previous upload found; select the same files to resume";
    } catch (error) {
      return;
    }
  }

  function install() {
    const form = document.querySelector("#upload-form[data-resumable-init-url]");
    if (!form) return;
    const fileInput = form.querySelector('input[name="document"]');
    const submitButton = document.querySelector("#submit-button");
    const buttonLabel = submitButton.querySelector(".button-label");
    const editButton = document.querySelector("#edit-request");
    const progressWrap = document.querySelector("#upload-progress");
    const progressBar = document.querySelector("#upload-progress-bar");
    const progressStatus = document.querySelector("#upload-progress-status");
    const progressError = document.querySelector("#upload-progress-error");
    const csrfToken = form.querySelector('input[name="csrfmiddlewaretoken"]').value;
    const storageKey = form.dataset.uploadStorageKey;
    let busy = false;
    restoreSavedFields(form, readStored(storageKey));

    function setStatus(message) {
      progressStatus.textContent = message;
    }

    async function abortSaved(saved) {
      if (!saved || !saved.abort_url) return;
      try {
        await jsonRequest(saved.abort_url, csrfToken, {});
      } catch (error) {
        return;
      }
    }

    form.addEventListener("submit", async event => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (busy || !form.reportValidity()) return;
      const files = Array.from(fileInput.files || []);
      if (!files.length) return;

      busy = true;
      submitButton.disabled = true;
      editButton.disabled = true;
      buttonLabel.textContent = "Uploading your files...";
      progressWrap.hidden = false;
      progressError.hidden = true;
      progressBar.value = 0;
      setStatus("Preparing a resumable upload...");

      const payload = formPayload(form, files);
      const signature = uploadSignature(payload);
      let saved = readStored(storageKey);
      try {
        let session;
        if (saved && saved.signature === signature) {
          try {
            session = await jsonRequest(saved.parts_url, csrfToken, {});
          } catch (error) {
            if (error.status === 409) throw error;
            removeStored(storageKey);
            saved = null;
          }
        }
        if (!session) {
          if (saved) await abortSaved(saved);
          session = await jsonRequest(form.dataset.resumableInitUrl, csrfToken, payload);
          saved = {
            signature,
            id: session.id,
            parts_url: session.parts_url,
            complete_url: session.complete_url,
            abort_url: session.abort_url,
          };
          saveStored(storageKey, saved);
        }
        if (session.redirect_url) {
          removeStored(storageKey);
          window.location.assign(session.redirect_url);
          return;
        }

        for (let refresh = 0; refresh < 5; refresh += 1) {
          const taskProgress = new Map();
          let completedBytes = 0;
          const tasks = [];
          session.files.forEach((serverFile, index) => {
            const file = files[index];
            if (!file || file.name !== serverFile.name || file.size !== serverFile.size) {
              throw new Error("Select the same files to resume this upload.");
            }
            serverFile.uploaded_parts.forEach(number => {
              const start = (number - 1) * serverFile.part_size;
              completedBytes += Math.min(serverFile.part_size, serverFile.size - start);
            });
            serverFile.parts.forEach(part => tasks.push({ file, part, key: `${index}:${part.number}` }));
          });
          const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
          const updateProgress = () => {
            const loaded = completedBytes + Array.from(taskProgress.values()).reduce((sum, value) => sum + value, 0);
            progressBar.value = Math.min(100, Math.round((loaded / totalBytes) * 100));
            setStatus(`Uploading files... ${progressBar.value}%`);
          };
          updateProgress();
          try {
            await runQueue(tasks, 2, async task => {
              await uploadPartWithRetry(task, loaded => {
                taskProgress.set(task.key, loaded);
                updateProgress();
              }, setStatus);
              completedBytes += task.part.end - task.part.start;
              taskProgress.delete(task.key);
              updateProgress();
            });
          } catch (error) {
            if (!error.expiredUrl) throw error;
            setStatus("Refreshing secure upload links...");
            session = await jsonRequest(saved.parts_url, csrfToken, {});
            continue;
          }

          setStatus("Verifying uploaded files...");
          try {
            const completed = await jsonRequest(saved.complete_url, csrfToken, {});
            removeStored(storageKey);
            window.location.assign(completed.redirect_url);
            return;
          } catch (error) {
            if (error.status !== 409 || refresh === 4) throw error;
            session = await jsonRequest(saved.parts_url, csrfToken, {});
          }
        }
        throw new Error("The upload could not be completed.");
      } catch (error) {
        busy = false;
        submitButton.disabled = false;
        editButton.disabled = false;
        buttonLabel.textContent = "Retry upload";
        progressError.textContent = firstValidationError(error);
        progressError.hidden = false;
        setStatus("Your uploaded parts are saved. Retry to continue.");
      }
    }, true);
  }

  window.PrintezeResumableUpload = {
    formPayload,
    runQueue,
    uploadSignature,
  };
  document.addEventListener("DOMContentLoaded", install);
}());
