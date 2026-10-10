document.addEventListener("DOMContentLoaded", () => {
  const section = document.querySelector(".about-story");
  const cardsWrap = section?.querySelector(".about-story-cards");
  const cards = section
    ? Array.from(section.querySelectorAll(".about-story-card"))
    : [];

  if (!section || !cardsWrap || cards.length !== 3) return;

  /* =========================================================
     MOBILE CAROUSEL
     <= 600px
     ========================================================= */

  const mobileMedia = window.matchMedia("(max-width: 600px)");
  let destroyMobileCarousel = null;

  function setupMobileCarousel() {
    let activeIndex = 0;
    let touchStartX = null;
    let touchStartY = null;

    section.classList.add("about-mobile-carousel-ready");

    /* Prevent duplicate pagination */
    section
      .querySelector(".about-story-pagination")
      ?.remove();

    const controls = document.createElement("div");
    controls.className = "about-story-pagination";
    controls.setAttribute("role", "group");
    controls.setAttribute(
      "aria-label",
      "About Printeze cards"
    );

    const buttons = [];

    function showCard(index) {
      activeIndex = Math.max(
        0,
        Math.min(cards.length - 1, index)
      );

      cards.forEach((card, cardIndex) => {
        const isActive = cardIndex === activeIndex;

        card.classList.toggle(
          "is-mobile-active",
          isActive
        );

        card.setAttribute(
          "aria-hidden",
          isActive ? "false" : "true"
        );
      });

      buttons.forEach((button, buttonIndex) => {
        const isActive = buttonIndex === activeIndex;

        button.classList.toggle(
          "is-active",
          isActive
        );

        if (isActive) {
          button.setAttribute(
            "aria-current",
            "true"
          );
        } else {
          button.removeAttribute("aria-current");
        }
      });
    }

    cards.forEach((card, index) => {
      const button = document.createElement("button");

      button.type = "button";
      button.className = "about-story-dot";

      button.setAttribute(
        "aria-label",
        `Show card ${index + 1}`
      );

      button.addEventListener("click", () => {
        showCard(index);
      });

      controls.appendChild(button);
      buttons.push(button);
    });

    cardsWrap.insertAdjacentElement(
      "afterend",
      controls
    );

    function handleTouchStart(event) {
      if (event.touches.length !== 1) return;

      touchStartX = event.touches[0].clientX;
      touchStartY = event.touches[0].clientY;
    }

    function handleTouchEnd(event) {
      if (
        touchStartX === null ||
        touchStartY === null ||
        !event.changedTouches.length
      ) {
        return;
      }

      const touchEndX =
        event.changedTouches[0].clientX;

      const touchEndY =
        event.changedTouches[0].clientY;

      const deltaX = touchEndX - touchStartX;
      const deltaY = touchEndY - touchStartY;

      touchStartX = null;
      touchStartY = null;

      /*
       * Ignore:
       * - tiny movements
       * - normal vertical scrolling
       */
      if (
        Math.abs(deltaX) < 45 ||
        Math.abs(deltaX) <= Math.abs(deltaY)
      ) {
        return;
      }

      if (deltaX < 0) {
        showCard(activeIndex + 1);
      } else {
        showCard(activeIndex - 1);
      }
    }

    cardsWrap.addEventListener(
      "touchstart",
      handleTouchStart,
      { passive: true }
    );

    cardsWrap.addEventListener(
      "touchend",
      handleTouchEnd,
      { passive: true }
    );

    /* Start with Card 01 */
    showCard(0);

    return () => {
      cardsWrap.removeEventListener(
        "touchstart",
        handleTouchStart
      );

      cardsWrap.removeEventListener(
        "touchend",
        handleTouchEnd
      );

      controls.remove();

      section.classList.remove(
        "about-mobile-carousel-ready"
      );

      cards.forEach((card) => {
        card.classList.remove(
          "is-mobile-active"
        );

        card.removeAttribute("aria-hidden");
      });
    };
  }

  function syncMobileCarousel() {
    if (mobileMedia.matches) {
      if (!destroyMobileCarousel) {
        destroyMobileCarousel =
          setupMobileCarousel();
      }
    } else if (destroyMobileCarousel) {
      destroyMobileCarousel();
      destroyMobileCarousel = null;
    }
  }

  syncMobileCarousel();

  if (
    typeof mobileMedia.addEventListener ===
    "function"
  ) {
    mobileMedia.addEventListener(
      "change",
      syncMobileCarousel
    );
  } else {
    mobileMedia.addListener(syncMobileCarousel);
  }

  /* =========================================================
     DESKTOP GSAP
     >= 1001px
     Tablet and mobile DO NOT use GSAP
     ========================================================= */

  if (
    typeof gsap === "undefined" ||
    typeof ScrollTrigger === "undefined"
  ) {
    return;
  }

  gsap.registerPlugin(ScrollTrigger);

  const mm = gsap.matchMedia();

  mm.add(
    "(min-width: 1001px) and (prefers-reduced-motion: no-preference)",
    () => {
      section.classList.add("about-gsap-ready");

      gsap.set(cards, {
        clearProps: "all"
      });

      /* Card 01 visible */
      gsap.set(cards[0], {
        yPercent: 0,
        scale: 1,
        autoAlpha: 1,
        zIndex: 3
      });

      /* Card 02 hidden */
      gsap.set(cards[1], {
        yPercent: 18,
        scale: 0.97,
        autoAlpha: 0,
        zIndex: 4
      });

      /* Card 03 hidden */
      gsap.set(cards[2], {
        yPercent: 18,
        scale: 0.97,
        autoAlpha: 0,
        zIndex: 5
      });

      const timeline = gsap.timeline({
        defaults: {
          ease: "none"
        },

        scrollTrigger: {
          trigger: section,
          start: "top top",
          end: "+=1800",

          pin: true,
          pinSpacing: true,

          scrub: 1,

          anticipatePin: 1,
          invalidateOnRefresh: true
        }
      });

      /* CARD 01 HOLD */
      timeline.to({}, {
        duration: 0.35
      });

      /* CARD 01 OUT */
      timeline.to(cards[0], {
        yPercent: -16,
        scale: 0.94,
        autoAlpha: 0,
        duration: 0.72
      });

      /* CARD 02 IN */
      timeline.fromTo(
        cards[1],
        {
          yPercent: 18,
          scale: 0.97,
          autoAlpha: 0
        },
        {
          yPercent: 0,
          scale: 1,
          autoAlpha: 1,
          duration: 0.72
        },
        "<0.18"
      );

      /* CARD 02 HOLD */
      timeline.to({}, {
        duration: 0.45
      });

      /* CARD 02 OUT */
      timeline.to(cards[1], {
        yPercent: -16,
        scale: 0.94,
        autoAlpha: 0,
        duration: 0.72
      });

      /* CARD 03 IN */
      timeline.fromTo(
        cards[2],
        {
          yPercent: 18,
          scale: 0.97,
          autoAlpha: 0
        },
        {
          yPercent: 0,
          scale: 1,
          autoAlpha: 1,
          duration: 0.72
        },
        "<0.18"
      );

      /* CARD 03 HOLD */
      timeline.to({}, {
        duration: 0.7
      });

      return () => {
        timeline.scrollTrigger?.kill();
        timeline.kill();

        section.classList.remove(
          "about-gsap-ready"
        );

        gsap.set(cards, {
          clearProps: "all"
        });
      };
    }
  );

  /* =========================================================
     REDUCED MOTION
     ========================================================= */

  mm.add(
    "(prefers-reduced-motion: reduce)",
    () => {
      section.classList.remove(
        "about-gsap-ready"
      );

      gsap.set(cards, {
        clearProps: "all"
      });
    }
  );

  window.addEventListener("load", () => {
    ScrollTrigger.refresh();
  });
});