(function () {
  "use strict";

  const retryDelays = [1000, 2000, 4000, 8000, 15000, 15000, 15000];

  function sleep(milliseconds) {
    return new Promise(resolve => window.setTimeout(resolve, milliseconds));
  }

  function storageOptions() {
    const storages = [];
    ["localStorage", "sessionStorage"].forEach(name => {
      try {
        if (window[name]) storages.push(window[name]);
      } catch (error) {
        // Access itself can be blocked by a browser privacy mode.
      }
    });
    return storages;
  }

  function readStored(key) {
    for (const storage of storageOptions()) {
      try {
        const value = storage.getItem(key);
        if (value) return JSON.parse(value);
      } catch (error) {
        // Storage may be blocked in private browsing; try the next option.
      }
    }
    return null;
  }

  function saveStored(key, value) {
    for (const storage of storageOptions()) {
      try {
        storage.setItem(key, JSON.stringify(value));
        return;
      } catch (error) {
        // Try the next storage mechanism.
      }
    }
  }

  function removeStored(key) {
    storageOptions().forEach(storage => {
      try {
        storage.removeItem(key);
      } catch (error) {
        // There is nothing else to clean up when storage is unavailable.
      }
    });
  }

  function isOffline() {
    return Boolean(window.navigator && window.navigator.onLine === false);
  }

  async function waitUntilOnline(setStatus) {
    if (!isOffline()) return;
    setStatus("Upload paused — you’re offline. It will resume automatically when your connection returns.", "paused");
    await new Promise(resolve => {
      const handleOnline = () => {
        if (isOffline()) return;
        window.removeEventListener("online", handleOnline);
        resolve();
      };
      window.addEventListener("online", handleOnline);
    });
    setStatus("Connection restored. Resuming upload…", "uploading");
  }

  async function waitBeforeRetry(attempt, setStatus, message) {
    await waitUntilOnline(setStatus);
    const delay = retryDelays[Math.min(attempt, retryDelays.length - 1)] + Math.floor(Math.random() * 500);
    setStatus(message, "retrying");
    await sleep(delay);
    await waitUntilOnline(setStatus);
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

  async function retryJsonRequest(url, csrfToken, body, setStatus, options) {
    const settings = options || {};
    const maxAttempts = settings.maxAttempts || 4;
    let attempt = 0;
    while (true) {
      await waitUntilOnline(setStatus);
      try {
        return await jsonRequest(url, csrfToken, body);
      } catch (error) {
        const retryable = !error.status || error.status === 429 || error.status >= 500;
        if (!retryable || attempt >= maxAttempts) throw error;
        if (!isOffline()) attempt += 1;
        await waitBeforeRetry(
          Math.max(0, attempt - 1),
          setStatus,
          settings.message || "Connection interrupted. Retrying safely…",
        );
      }
    }
  }

  function uploadPart(url, blob, onProgress) {
    return new Promise((resolve, reject) => {
      const request = new window.XMLHttpRequest();
      let settled = false;
      let abortedOffline = false;
      const cleanup = () => {
        if (window.removeEventListener) window.removeEventListener("offline", handleOffline);
      };
      const succeed = () => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve();
      };
      const fail = error => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      };
      const handleOffline = () => {
        abortedOffline = true;
        request.abort();
      };

      request.open("PUT", url);
      request.timeout = 120000;
      request.upload.addEventListener("progress", event => {
        if (event.lengthComputable) onProgress(event.loaded);
      });
      request.addEventListener("load", () => {
        if (request.status >= 200 && request.status < 300) {
          onProgress(blob.size);
          succeed();
          return;
        }
        const error = new Error(`Storage returned HTTP ${request.status}.`);
        error.status = request.status;
        fail(error);
      });
      request.addEventListener("error", () => fail(new Error("The network connection was interrupted.")));
      request.addEventListener("timeout", () => fail(new Error("The upload timed out.")));
      request.addEventListener("abort", () => {
        const error = new Error(abortedOffline ? "The upload paused because the device went offline." : "The upload was interrupted.");
        error.offline = abortedOffline;
        fail(error);
      });
      if (window.addEventListener) window.addEventListener("offline", handleOffline);
      request.send(blob);
    });
  }

  async function uploadPartWithRetry(task, onProgress, setStatus) {
    let attempt = 0;
    while (true) {
      await waitUntilOnline(setStatus);
      if (attempt > 0) {
        onProgress(0);
        await waitBeforeRetry(attempt - 1, setStatus, "Connection interrupted. Retrying the unfinished part…");
      }
      try {
        await uploadPart(task.part.url, task.file.slice(task.part.start, task.part.end), onProgress);
        return;
      } catch (error) {
        if (error.status === 401 || error.status === 403) {
          error.expiredUrl = true;
          throw error;
        }
        if (error.status && error.status < 500) throw error;
        if (error.offline || isOffline()) {
          onProgress(0);
          await waitUntilOnline(setStatus);
          continue;
        }
        attempt += 1;
        if (attempt > retryDelays.length) throw error;
      }
    }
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
      // Ignore corrupt browser storage and let the user start again.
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
    const progressPercent = document.querySelector("#upload-progress-percent");
    const progressStatus = document.querySelector("#upload-progress-status");
    const progressError = document.querySelector("#upload-progress-error");
    const csrfToken = form.querySelector('input[name="csrfmiddlewaretoken"]').value;
    const storageKey = form.dataset.uploadStorageKey;
    let busy = false;
    restoreSavedFields(form, readStored(storageKey));

    function setStatus(message, state) {
      progressStatus.textContent = message;
      progressWrap.dataset.state = state || "uploading";
    }

    function setProgress(value) {
      const percent = Math.min(100, Math.max(0, Math.round(value)));
      progressBar.value = percent;
      progressBar.textContent = `${percent}%`;
      progressPercent.textContent = `${percent}%`;
    }

    async function abortSaved(saved) {
      if (!saved || !saved.abort_url) return;
      try {
        await retryJsonRequest(saved.abort_url, csrfToken, {}, setStatus, { maxAttempts: 1 });
      } catch (error) {
        // Starting with the same token lets the server resolve a stale session.
      }
    }

    if (window.addEventListener) {
      window.addEventListener("offline", () => {
        if (!busy) return;
        buttonLabel.textContent = "Paused — waiting for connection";
        setStatus("Upload paused — you’re offline. It will resume automatically when your connection returns.", "paused");
      });
      window.addEventListener("online", () => {
        if (!busy) return;
        buttonLabel.textContent = "Uploading your files…";
        setStatus("Connection restored. Resuming upload…", "uploading");
      });
      window.addEventListener("beforeunload", event => {
        if (!busy) return;
        event.preventDefault();
        event.returnValue = "";
      });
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
      buttonLabel.textContent = isOffline() ? "Paused — waiting for connection" : "Uploading your files…";
      progressWrap.hidden = false;
      progressError.hidden = true;
      setProgress(0);
      setStatus("Preparing a resumable upload…", "preparing");

      const payload = formPayload(form, files);
      const signature = uploadSignature(payload);
      let saved = readStored(storageKey);
      try {
        let session;
        if (saved && saved.signature === signature) {
          try {
            session = await retryJsonRequest(saved.parts_url, csrfToken, {}, setStatus);
          } catch (error) {
            if (error.status !== 404 && error.status !== 410) throw error;
            removeStored(storageKey);
            saved = null;
          }
        }
        if (!session) {
          if (saved) await abortSaved(saved);
          session = await retryJsonRequest(form.dataset.resumableInitUrl, csrfToken, payload, setStatus);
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
          busy = false;
          window.location.assign(session.redirect_url);
          return;
        }

        for (let refresh = 0; refresh < 8; refresh += 1) {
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
            const activeBytes = Array.from(taskProgress.values()).reduce((sum, value) => sum + value, 0);
            const percent = (completedBytes + activeBytes) / totalBytes * 100;
            setProgress(percent);
            if (!isOffline()) setStatus(`Uploading files… ${Math.round(percent)}%`, "uploading");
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
            setStatus("Refreshing secure upload links…", "preparing");
            session = await retryJsonRequest(saved.parts_url, csrfToken, {}, setStatus);
            continue;
          }

          setProgress(100);
          setStatus("Upload complete. Verifying your files…", "complete");
          try {
            const completed = await retryJsonRequest(saved.complete_url, csrfToken, {}, setStatus, { maxAttempts: 2 });
            removeStored(storageKey);
            busy = false;
            window.location.assign(completed.redirect_url);
            return;
          } catch (error) {
            if (error.status !== 409 || refresh === 7) throw error;
            session = await retryJsonRequest(saved.parts_url, csrfToken, {}, setStatus);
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
        const resumable = saved && ![400, 404, 410].includes(error.status);
        if (!resumable) removeStored(storageKey);
        setStatus(
          resumable ? "Upload stopped. Your completed parts are saved; select Retry upload to continue." : "The upload could not start.",
          "error",
        );
      }
    }, true);
  }

  window.PrintezeResumableUpload = {
    formPayload,
    isOffline,
    runQueue,
    uploadSignature,
  };
  document.addEventListener("DOMContentLoaded", install);
}());
