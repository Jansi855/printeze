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

  function connectionIsSlow(connection) {
    if (!connection) return false;
    const type = String(connection.effectiveType || "").toLowerCase();
    return Boolean(
      connection.saveData
      || type === "slow-2g"
      || type === "2g"
      || (Number(connection.downlink) > 0 && Number(connection.downlink) < 1.5)
      || Number(connection.rtt) > 600
    );
  }

  function namedControls(container, name) {
    return Array.from(container.querySelectorAll("[name]")).filter(field => field.name === name);
  }

  function controlsAreValid(container) {
    for (const field of container.querySelectorAll("input, select, textarea")) {
      if (typeof field.reportValidity === "function" && !field.reportValidity()) return false;
    }
    return true;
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

  function timingHeaders(response) {
    const read = name => response.getResponseHeader ? response.getResponseHeader(name) : response.headers && response.headers.get ? response.headers.get(name) : null;
    return { ticket: read('X-Analytics-Attempt'), url: read('X-Analytics-Timing-URL') };
  }

  function recordUploadTiming(metadata, elapsed, csrfToken) {
    if (window.PrintezeAnalytics && metadata) window.PrintezeAnalytics.recordUpload(metadata.url, metadata.ticket, elapsed, csrfToken);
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
    data.analyticsTiming = timingHeaders(response);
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

  function formPayload(container, files) {
    const payload = {};
    Array.from(container.querySelectorAll("[name]")).forEach(field => {
      if (field.disabled || field.name === "document" || field.name === "csrfmiddlewaretoken") return;
      if ((field.type === "radio" || field.type === "checkbox") && !field.checked) return;
      payload[field.name] = field.value;
    });
    payload.files = files.map(file => ({
      name: file.name,
      size: file.size,
      type: file.type,
      last_modified: file.lastModified,
    }));
    return payload;
  }

  function multipartPayload(container, files) {
    const body = new window.FormData();
    Array.from(container.querySelectorAll("[name]")).forEach(field => {
      if (field.disabled || field.name === "document") return;
      if ((field.type === "radio" || field.type === "checkbox") && !field.checked) return;
      body.append(field.name, field.value);
    });
    files.forEach(file => body.append("document", file, file.name));
    return body;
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

  function restoreSavedFields(container, saved) {
    if (!saved || !saved.signature) return;
    try {
      const payload = JSON.parse(saved.signature);
      Object.entries(payload).forEach(([name, value]) => {
        if (name === "files") return;
        const fields = namedControls(container, name);
        if (!fields.length) return;
        if (fields.length > 1 || fields[0].type === "radio") {
          fields.forEach(option => { option.checked = option.value === value; });
        } else {
          fields[0].value = value;
        }
        if (fields[0].dispatchEvent && window.Event) {
          fields[0].dispatchEvent(new window.Event("change", { bubbles: true }));
        }
      });
      const fileLabel = document.querySelector("#file-name");
      if (fileLabel) fileLabel.textContent = "Previous upload found; select the same files to resume";
    } catch (error) {
      // Ignore corrupt browser storage and let the user start again.
    }
  }

  function uploadStandardOnce(url, csrfToken, body, onProgress, onSlow, transferStartedAt) {
    return new Promise((resolve, reject) => {
      const request = new window.XMLHttpRequest();
      const startedAt = Date.now();
      let uploadElapsed = null;
      let settled = false;
      let abortedOffline = false;
      const cleanup = () => {
        if (window.removeEventListener) window.removeEventListener("offline", handleOffline);
      };
      const finish = callback => value => {
        if (settled) return;
        settled = true;
        cleanup();
        callback(value);
      };
      const succeed = finish(resolve);
      const fail = finish(reject);
      const handleOffline = () => {
        abortedOffline = true;
        request.abort();
      };
      request.open("POST", url);
      request.timeout = 180000;
      request.setRequestHeader("X-CSRFToken", csrfToken);
      request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
      request.upload.addEventListener("progress", event => {
        if (!event.lengthComputable) return;
        onProgress(event.loaded / event.total * 100);
        const elapsed = (Date.now() - startedAt) / 1000;
        if (elapsed >= 4 && event.loaded / elapsed < 192 * 1024) onSlow();
      });
      request.upload.addEventListener("load", () => { uploadElapsed = Date.now() - transferStartedAt; });
      request.addEventListener("load", () => {
        let data = {};
        try { data = JSON.parse(request.responseText || "{}"); } catch (error) {}
        recordUploadTiming(timingHeaders(request), uploadElapsed, csrfToken);
        if (request.status >= 200 && request.status < 300) {
          onProgress(100);
          succeed(data);
          return;
        }
        const error = new Error(data.error || `The upload server returned HTTP ${request.status}.`);
        error.status = request.status;
        error.data = data;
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
      request.send(body);
    });
  }

  async function uploadStandard(container, files, csrfToken, setProgress, setStatus, showSlowConnection) {
    let attempt = 0;
    const transferStartedAt = Date.now();
    while (true) {
      await waitUntilOnline(setStatus);
      try {
        return await uploadStandardOnce(
          container.dataset.submitUrl,
          csrfToken,
          multipartPayload(container, files),
          percent => {
            setProgress(percent);
            if (!isOffline()) setStatus(`Uploading files… ${Math.round(percent)}%`, "uploading");
          },
          showSlowConnection,
          transferStartedAt,
        );
      } catch (error) {
        if (error.status && error.status < 500 && error.status !== 429) throw error;
        if (error.offline || isOffline()) {
          setProgress(0);
          await waitUntilOnline(setStatus);
          continue;
        }
        attempt += 1;
        if (attempt > 3) throw error;
        setProgress(0);
        await waitBeforeRetry(attempt - 1, setStatus, "Connection interrupted. Retrying your upload…");
      }
    }
  }

  function install() {
    const container = document.querySelector("#upload-request[data-submit-url]");
    if (!container) return;
    const fileInput = container.querySelector('input[name="document"]');
    const submitButton = document.querySelector("#submit-button");
    const buttonLabel = submitButton.querySelector(".button-label");
    const editButton = document.querySelector("#edit-request");
    const progressWrap = document.querySelector("#upload-progress");
    const progressBar = document.querySelector("#upload-progress-bar");
    const progressPercent = document.querySelector("#upload-progress-percent");
    const progressStatus = document.querySelector("#upload-progress-status");
    const progressError = document.querySelector("#upload-progress-error");
    const networkStatus = document.querySelector("#network-status");
    const csrfToken = container.querySelector('input[name="csrfmiddlewaretoken"]').value;
    const storageKey = container.dataset.uploadStorageKey;
    let busy = false;
    const connection = window.navigator && (window.navigator.connection || window.navigator.mozConnection || window.navigator.webkitConnection);
    let measuredSlow = false;
    restoreSavedFields(container, storageKey ? readStored(storageKey) : null);

    function syncConnectionStatus() {
      if (!networkStatus) return;
      networkStatus.hidden = !(measuredSlow || connectionIsSlow(connection));
    }

    function showSlowConnection() {
      measuredSlow = true;
      syncConnectionStatus();
    }

    syncConnectionStatus();
    if (connection && connection.addEventListener) connection.addEventListener("change", syncConnectionStatus);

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

    submitButton.addEventListener("click", async event => {
      event.preventDefault();
      if (busy || !controlsAreValid(container)) return;
      const files = Array.from(fileInput.files || []);
      if (!files.length) {
        fileInput.setCustomValidity("Choose a document to print.");
        fileInput.reportValidity();
        fileInput.setCustomValidity("");
        return;
      }

      busy = true;
      submitButton.disabled = true;
      editButton.disabled = true;
      buttonLabel.textContent = isOffline() ? "Paused — waiting for connection" : "Uploading your files…";
      progressWrap.hidden = false;
      progressError.hidden = true;
      setProgress(0);
      setStatus(container.dataset.resumableInitUrl ? "Preparing a resumable upload…" : "Preparing your upload…", "preparing");

      const payload = formPayload(container, files);
      const signature = uploadSignature(payload);
      let saved = storageKey ? readStored(storageKey) : null;
      try {
        if (!container.dataset.resumableInitUrl) {
          const completed = await uploadStandard(container, files, csrfToken, setProgress, setStatus, showSlowConnection);
          busy = false;
          window.location.assign(completed.redirect_url);
          return;
        }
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
          session = await retryJsonRequest(container.dataset.resumableInitUrl, csrfToken, payload, setStatus);
          saved = {
            signature,
            transferStartedAt: Date.now(),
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
          const speedStartedAt = Date.now();
          const updateProgress = () => {
            const activeBytes = Array.from(taskProgress.values()).reduce((sum, value) => sum + value, 0);
            const uploadedBytes = completedBytes + activeBytes;
            const percent = uploadedBytes / totalBytes * 100;
            setProgress(percent);
            const elapsed = (Date.now() - speedStartedAt) / 1000;
            if (elapsed >= 4 && uploadedBytes / elapsed < 192 * 1024) showSlowConnection();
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
          const uploadElapsed = saved.transferStartedAt ? Date.now() - saved.transferStartedAt : null;
          try {
            const completed = await retryJsonRequest(saved.complete_url, csrfToken, {}, setStatus, { maxAttempts: 2 });
            recordUploadTiming(completed.analyticsTiming, uploadElapsed, csrfToken);
            removeStored(storageKey);
            busy = false;
            window.location.assign(completed.redirect_url);
            return;
          } catch (error) {
            recordUploadTiming(error.data && error.data.analyticsTiming, uploadElapsed, csrfToken);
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
        const resumable = Boolean(saved && ![400, 404, 410].includes(error.status));
        if (!resumable && storageKey) removeStored(storageKey);
        setStatus(
          resumable ? "Upload stopped. Your completed parts are saved; select Retry upload to continue." : "The upload could not start.",
          "error",
        );
      }
    });
  }

  window.PrintezeResumableUpload = {
    formPayload,
    connectionIsSlow,
    controlsAreValid,
    isOffline,
    runQueue,
    uploadSignature,
  };
  document.addEventListener("DOMContentLoaded", install);
}());
