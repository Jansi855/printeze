document.addEventListener("DOMContentLoaded", () => {
  const navbar = document.querySelector("[data-dashboard-navbar]");
  const menuButton = document.querySelector(".dashboard-menu-button");
  const navigation = document.querySelector("#dashboard-navigation");

  menuButton?.addEventListener("click", () => {
    const open = navigation.classList.toggle("is-open");
    menuButton.setAttribute("aria-expanded", String(open));
  });

  const popovers = [...document.querySelectorAll(".dashboard-popover")];
  popovers.forEach(popover => popover.addEventListener("toggle", () => {
    if (!popover.open) return;
    popovers.filter(other => other !== popover).forEach(other => { other.open = false; });
  }));
  document.addEventListener("click", event => {
    popovers.forEach(popover => { if (popover.open && !popover.contains(event.target)) popover.open = false; });
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      popovers.forEach(popover => { popover.open = false; });
      navigation?.classList.remove("is-open");
      menuButton?.setAttribute("aria-expanded", "false");
    }
  });

  const recentQueue = document.querySelector("[data-dashboard-recent-url]");
  let recentQueueHtml = recentQueue?.innerHTML || "";
  const refreshRecentQueue = async () => {
    if (!recentQueue || document.visibilityState === "hidden") return;
    try {
      const response = await fetch(recentQueue.dataset.dashboardRecentUrl, {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        credentials: "same-origin",
      });
      if (!response.ok) return;
      const html = await response.text();
      if (html !== recentQueueHtml) {
        recentQueue.innerHTML = html;
        recentQueueHtml = html;
      }
    } catch (_) {
      // Keep the current queue visible; the next poll retries automatically.
    }
  };
  if (recentQueue) {
    window.setTimeout(refreshRecentQueue, 0);
    window.setInterval(refreshRecentQueue, 7000);
  }

  if (!navbar?.dataset.updatesUrl || !navbar.dataset.shopId) return;

  const storage = {
    get(key, fallback = "") { try { return localStorage.getItem(key) ?? fallback; } catch (_) { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch (_) {} },
  };
  const shopKey = navbar.dataset.shopId;
  const watermarkKey = `printeze:${shopKey}:notification-watermark`;
  const historyKey = `printeze:${shopKey}:notification-history`;
  const unreadKey = `printeze:${shopKey}:notification-unread`;
  const unreadIdsKey = `printeze:${shopKey}:notification-unread-ids`;
  const soundKey = `printeze:${shopKey}:notification-sound`;
  let watermark = storage.get(watermarkKey);
  let history = [];
  try {
    const savedHistory = JSON.parse(storage.get(historyKey, "[]"));
    history = Array.isArray(savedHistory) ? savedHistory : [];
  } catch (_) { history = []; }
  let unreadIds = new Set();
  const savedUnreadIds = storage.get(unreadIdsKey);
  if (savedUnreadIds) {
    try {
      const parsedUnreadIds = JSON.parse(savedUnreadIds);
      if (Array.isArray(parsedUnreadIds)) unreadIds = new Set(parsedUnreadIds);
    } catch (_) {}
  } else {
    const legacyUnread = Number(storage.get(unreadKey, "0")) || 0;
    unreadIds = new Set(history.slice(0, legacyUnread).map(item => item.id).filter(Boolean));
  }
  let unread = unreadIds.size;
  let soundEnabled = storage.get(soundKey, "on") !== "off";
  let audioContext = null;
  let titleResetTimer = null;
  const baseTitle = document.title;
  const notified = new Set(history.map(item => item.id));
  const badge = document.querySelector("[data-notification-badge]");
  const list = document.querySelector("[data-notification-list]");
  const toasts = document.querySelector("[data-notification-toasts]");
  const itemTemplate = document.querySelector("#notification-item-template");
  const toastTemplate = document.querySelector("#notification-toast-template");
  const soundToggle = document.querySelector("[data-sound-toggle]");
  const notificationPopover = document.querySelector(".notification-popover");

  const updateBadge = () => {
    if (!badge) return;
    badge.textContent = unread > 99 ? "99+" : String(unread);
    badge.hidden = unread < 1;
  };
  const persistUnread = () => {
    unread = unreadIds.size;
    storage.set(unreadKey, String(unread));
    storage.set(unreadIdsKey, JSON.stringify([...unreadIds]));
  };
  const persistHistory = () => {
    history = history.slice(0, 8);
    storage.set(historyKey, JSON.stringify(history));
  };
  const renderHistory = () => {
    if (!list || !itemTemplate) return;
    list.replaceChildren();
    if (!history.length) {
      const empty = document.createElement("p");
      empty.className = "notification-empty";
      empty.textContent = "New print requests will appear here.";
      list.append(empty);
      return;
    }
    history.forEach(job => {
      const item = itemTemplate.content.firstElementChild.cloneNode(true);
      const link = item.querySelector("[data-notification-link]");
      link.href = job.url;
      link.textContent = job.request_code;
      item.querySelector("[data-notification-file]").textContent = job.filename;
      item.querySelector("[data-notification-meta]").textContent = job.summary;
      list.append(item);
    });
  };
  const syncSoundToggle = () => {
    if (!soundToggle) return;
    soundToggle.textContent = soundEnabled ? "Sound on" : "Sound off";
    soundToggle.setAttribute("aria-pressed", String(soundEnabled));
  };
  const unlockAudio = () => {
    if (!soundEnabled) return;
    if (audioContext) {
      if (audioContext.state === "suspended") audioContext.resume().catch(() => {});
      return;
    }
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;
    try { audioContext = new AudioContext(); } catch (_) {}
  };
  const playSound = () => {
    if (!soundEnabled || !audioContext || audioContext.state !== "running") return;
    try {
      const start = audioContext.currentTime;
      [660, 880].forEach((frequency, index) => {
        const oscillator = audioContext.createOscillator();
        const gain = audioContext.createGain();
        oscillator.type = "sine";
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, start + index * 0.12);
        gain.gain.exponentialRampToValueAtTime(0.075, start + index * 0.12 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + index * 0.12 + 0.16);
        oscillator.connect(gain).connect(audioContext.destination);
        oscillator.start(start + index * 0.12);
        oscillator.stop(start + index * 0.12 + 0.18);
      });
    } catch (_) {}
  };
  const showToast = job => {
    if (!toasts || !toastTemplate) return;
    const toast = toastTemplate.content.firstElementChild.cloneNode(true);
    toast.dataset.jobId = job.id;
    const link = toast.querySelector("[data-toast-link]");
    link.href = job.url;
    link.textContent = job.request_code;
    toast.querySelector("[data-toast-action]").href = job.url;
    toast.querySelector("[data-toast-file]").textContent = job.filename;
    toast.querySelector("[data-toast-meta]").textContent = `${job.summary} • ${job.source}`;
    const dismiss = () => {
      toast.classList.add("is-leaving");
      window.setTimeout(() => toast.remove(), 220);
    };
    toast.querySelector(".toast-close").addEventListener("click", dismiss);
    toasts.prepend(toast);
    window.setTimeout(dismiss, 7000);
  };
  const acceptJobs = jobs => {
    const fresh = jobs.filter(job => !notified.has(job.id));
    if (!fresh.length) return;
    fresh.forEach(job => {
      notified.add(job.id);
      if (!notificationPopover?.open) unreadIds.add(job.id);
      showToast(job);
    });
    persistUnread();
    updateBadge();
    playSound();
    document.title = `${fresh.length} new request${fresh.length === 1 ? "" : "s"} · Printeze`;
    window.clearTimeout(titleResetTimer);
    titleResetTimer = window.setTimeout(() => { document.title = baseTitle; }, 5000);
  };
  const reconcilePendingJobs = jobs => {
    const pendingJobs = Array.isArray(jobs) ? jobs : [];
    const pendingIds = new Set(pendingJobs.map(job => String(job.id)));
    history = pendingJobs.slice(0, 8);
    notified.clear();
    pendingIds.forEach(id => notified.add(id));
    unreadIds.forEach(id => { if (!pendingIds.has(String(id))) unreadIds.delete(id); });
    toasts?.querySelectorAll("[data-job-id]").forEach(toast => {
      if (!pendingIds.has(toast.dataset.jobId)) toast.remove();
    });
    persistHistory();
    persistUnread();
    renderHistory();
    updateBadge();
  };
  const poll = async () => {
    if (document.visibilityState === "hidden") return;
    const url = new URL(navbar.dataset.updatesUrl, window.location.origin);
    if (watermark) url.searchParams.set("since", watermark);
    try {
      const response = await fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" });
      if (!response.ok) return;
      const payload = await response.json();
      if (!Array.isArray(payload.pending_jobs)) return;
      if (watermark) acceptJobs(payload.new_jobs || []);
      reconcilePendingJobs(payload.pending_jobs);
      const nextWatermark = payload.cursor || payload.latest_created_at;
      if (nextWatermark) {
        watermark = nextWatermark;
        storage.set(watermarkKey, watermark);
      }
    } catch (_) {}
  };

  ["pointerdown", "keydown"].forEach(type => document.addEventListener(type, unlockAudio, { once: true, passive: true }));
  soundToggle?.addEventListener("click", event => {
    event.preventDefault();
    soundEnabled = !soundEnabled;
    storage.set(soundKey, soundEnabled ? "on" : "off");
    syncSoundToggle();
    if (soundEnabled) unlockAudio();
  });
  notificationPopover?.addEventListener("toggle", () => {
    if (!notificationPopover.open) return;
    unreadIds.clear();
    persistUnread();
    updateBadge();
  });
  if (window.location.pathname.startsWith("/staff/dashboard") || window.location.pathname.startsWith("/staff/jobs") || window.location.pathname.startsWith("/staff/job/")) {
    unreadIds.clear();
    persistUnread();
  }
  syncSoundToggle();
  poll();
  window.setInterval(poll, 7000);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") poll(); });
});
