document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("report-controls");
  if (!form) return;
  const period = form.elements.period;
  const start = form.elements.start_date;
  const end = form.elements.end_date;
  const button = form.querySelector('button[type="submit"]');
  let submitting = false;
  const validateRange = () => {
    end.setCustomValidity(period.value === "range" && start.value && end.value && start.value > end.value
      ? "The start date cannot be later than the end date." : "");
  };
  const switchPeriod = () => {
    form.querySelectorAll("[data-report-periods]").forEach(group => {
      const active = group.dataset.reportPeriods.split(" ").includes(period.value);
      group.hidden = !active;
      group.querySelectorAll("input, select").forEach(input => {
        input.disabled = !active;
        input.required = active;
      });
    });
    validateRange();
  };
  period.addEventListener("change", () => {
    // Defaults are supplied only when changing modes, preserving invalid input on reload.
    const today = form.dataset.today;
    for (const name of ["date", "start_date", "end_date"]) {
      if (!form.elements[name].value) form.elements[name].value = today;
    }
    if (!form.elements.year.value) form.elements.year.value = today.slice(0, 4);
    if (!form.elements.month.value) form.elements.month.value = String(Number(today.slice(5, 7)));
    switchPeriod();
  });
  start.addEventListener("input", validateRange);
  end.addEventListener("input", validateRange);
  form.addEventListener("submit", event => {
    validateRange();
    if (submitting || !form.reportValidity()) { event.preventDefault(); return; }
    submitting = true;
    button.disabled = true;
    button.textContent = "Loading report…";
    form.setAttribute("aria-busy", "true");
  });
  window.addEventListener("pageshow", () => {
    submitting = false;
    button.disabled = false;
    button.textContent = "Show report";
    form.removeAttribute("aria-busy");
  });
  switchPeriod();
});

document.addEventListener("DOMContentLoaded", () => {
  const siteMenu = document.querySelector(".site-menu");
  const siteNav = document.querySelector("#site-nav");
  if (siteMenu && siteNav) {
    const closeSiteMenu = () => {
      siteNav.classList.remove("open");
      siteMenu.setAttribute("aria-expanded", "false");
    };
    siteMenu.addEventListener("click", () => {
      const open = siteNav.classList.toggle("open");
      siteMenu.setAttribute("aria-expanded", String(open));
    });
    siteNav.querySelectorAll("a").forEach(link => link.addEventListener("click", closeSiteMenu));
    document.addEventListener("click", event => {
      const clickedInsideHeader = event.target instanceof Element && event.target.closest(".site-header");
      if (siteNav.classList.contains("open") && !clickedInsideHeader) closeSiteMenu();
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && siteNav.classList.contains("open")) {
        closeSiteMenu();
        siteMenu.focus();
      }
    });
    const desktopQuery = window.matchMedia("(min-width: 901px)");
    const handleDesktop = event => { if (event.matches) closeSiteMenu(); };
    if (desktopQuery.addEventListener) desktopQuery.addEventListener("change", handleDesktop);
    else desktopQuery.addListener(handleDesktop);
  }
  const menu = document.querySelector(".business-menu");
  const nav = document.querySelector("#business-nav");
  if (menu && nav) {
    menu.addEventListener("click", () => {
      const open = nav.classList.toggle("open");
      menu.setAttribute("aria-expanded", String(open));
    });
  }
  const platformMenu = document.querySelector(".platform-menu");
  const platformNav = document.querySelector("#platform-nav");
  if (platformMenu && platformNav) {
    platformMenu.addEventListener("click", () => {
      const open = platformNav.classList.toggle("open");
      platformMenu.setAttribute("aria-expanded", String(open));
    });
  }
  document.querySelectorAll("[data-copy-target]").forEach((button) => {
    button.addEventListener("click", async () => {
      const input = document.getElementById(button.dataset.copyTarget);
      if (!input) return;
      try {
        await navigator.clipboard.writeText(input.value);
      } catch (error) {
        input.select();
        document.execCommand("copy");
      }
      button.textContent = "Copied";
    });
  });
});

document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("signup-form");
  if (!form) return;
  const consent = document.getElementById("signup-consent");
  const checkbox = form.elements.accept_terms;
  const errors = document.getElementById("consent-errors");
  const showError = () => {
    consent.classList.add("consent-invalid");
    checkbox.setAttribute("aria-invalid", "true");
    errors.textContent = "You must accept the Terms and Privacy Policy to continue.";
    checkbox.focus({ preventScroll: true });
    consent.scrollIntoView({ block: "center", behavior: "auto" });
  };
  form.addEventListener("submit", event => {
    if (!checkbox.checked) { event.preventDefault(); showError(); }
  });
  checkbox.addEventListener("invalid", event => {
    event.preventDefault();
    showError();
  });
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) {
      consent.classList.remove("consent-invalid");
      checkbox.removeAttribute("aria-invalid");
      errors.textContent = "";
    }
  });
  if (consent.classList.contains("consent-invalid")) showError();
});
