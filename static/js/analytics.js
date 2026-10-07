(function () {
  'use strict';
  window.PrintezeAnalytics = {
    recordUpload(url, ticket, duration, csrf) {
      if (!url || !ticket || typeof duration !== 'number' || !Number.isFinite(duration) || duration < 0 || duration > 86400000) return;
      try {
        const target = new URL(url, window.location.href);
        if (target.origin !== new URL(window.location.href).origin || !/^\/s\/[-a-zA-Z0-9_]+\/uploads\/timing\/$/.test(target.pathname)) return;
        fetch(target.href, {
          method: 'POST', credentials: 'same-origin', keepalive: true,
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
          body: JSON.stringify({ ticket, upload_ms: duration })
        }).catch(() => {});
      } catch (_) { /* Collection is optional and never blocks navigation. */ }
    }
  };
  const page = document.querySelector('[data-analytics-ticket]');
  if (!page) return;
  const confirm = () => {
    if (document.visibilityState === 'hidden') return;
    document.removeEventListener('visibilitychange', confirm);
    fetch(page.dataset.analyticsConfirm, {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': page.dataset.analyticsCsrf },
      body: JSON.stringify({ ticket: page.dataset.analyticsTicket })
    }).catch(() => {});
  };
  if (document.visibilityState === 'hidden') document.addEventListener('visibilitychange', confirm);
  else confirm();
}());
