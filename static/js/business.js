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
