document.addEventListener("DOMContentLoaded", () => {
  const siteMenu = document.querySelector(".site-menu");
  const siteNav = document.querySelector("#site-nav");
  if (siteMenu && siteNav) {
    siteMenu.addEventListener("click", () => {
      const open = siteNav.classList.toggle("open");
      siteMenu.setAttribute("aria-expanded", String(open));
    });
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
