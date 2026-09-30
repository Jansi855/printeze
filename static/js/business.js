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

// Settings remain one continuous Django form; navigation follows page scrolling.
document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("#shop-settings");
  if (!form) return;
  const sections = [...form.querySelectorAll(".settings-section")];
  const links = [...form.querySelectorAll(".settings-nav a")];
  const navigation = form.querySelector(".settings-nav");
  const sizeNavigation = () => {
    navigation.style.setProperty("--settings-nav-height", `${navigation.getBoundingClientRect().height}px`);
  };
  sizeNavigation();
  new ResizeObserver(sizeNavigation).observe(navigation);
  const markSection = id => {
    const selected = sections.find(section => section.id === id) || sections[0];
    links.forEach(link => {
      if (link.hash === `#${selected.id}`) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  };
  links.forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    history.replaceState(null, "", link.hash);
    const section = document.getElementById(link.hash.slice(1));
    markSection(section.id);
    section.scrollIntoView({block: "start", behavior: "instant"});
    const heading = section.querySelector("h2");
    heading.setAttribute("tabindex", "-1");
    heading.focus({preventScroll: true});
  }));
  window.addEventListener("hashchange", () => markSection(location.hash.slice(1)));
  const firstError = form.querySelector(".settings-section .errorlist, .settings-section .field-error");
  const initialSection = firstError?.closest(".settings-section");
  markSection(initialSection?.id || location.hash.slice(1));
  if (initialSection) initialSection.scrollIntoView({block: "start", behavior: "instant"});
  let scrollPending = false;
  window.addEventListener("scroll", () => {
    if (scrollPending) return;
    scrollPending = true;
    requestAnimationFrame(() => {
      const current = sections.filter(section => section.getBoundingClientRect().top <= 112).at(-1) || sections[0];
      markSection(current.id);
      scrollPending = false;
    });
  }, {passive: true});
  const dirty = () => { form.querySelector("[data-settings-status]").textContent = "Unsaved changes · Save applies to all sections."; };
  form.addEventListener("input", dirty);
  form.addEventListener("change", dirty);

  form.querySelectorAll("[data-records]").forEach(group => {
    const prefix = group.dataset.records;
    const list = group.querySelector("[data-record-list]");
    const empty = group.querySelector("[data-record-empty]");
    const sync = () => {
      const records = [...list.querySelectorAll("[data-record]")];
      let count = 0;
      records.forEach(record => {
        const deleted = record.querySelector('[name$="-DELETE"]')?.checked || false;
        record.classList.toggle("is-removed", deleted);
        record.querySelector(".record-edit").textContent = deleted ? "Removal pending · Undo" : "Edit";
        if (record.dataset.persisted === "true" && !deleted) count++;
        const summary = record.querySelector("[data-record-summary]");
        if (prefix === "pricing") {
          const pages = record.querySelector('[name$="-min_pages"]').value;
          const rate = record.querySelector('[name$="-rate_per_page"]').value;
          const mode = record.querySelector('[name$="-color_mode"]');
          const size = record.querySelector('[name$="-paper_size"]');
          summary.textContent = `${mode.selectedOptions[0].textContent} · ${size.selectedOptions[0].textContent} · ${pages || "New"}+ pages · ₹${rate || "—"}/page`;
        } else {
          const name = record.querySelector('[name$="-label"]').value;
          const hint = record.querySelector('[name$="-placeholder"]').value;
          summary.textContent = (name || "New customer field") + (hint ? ` · Hint: ${hint}` : "");
        }
      });
      empty.hidden = count > 0;
    };
    list.addEventListener("input", sync);
    list.addEventListener("change", sync);
    sync();
  });
});
