document.addEventListener("DOMContentLoaded", () => {
  const section = document.querySelector(".about-story");
  const cardsWrap = section?.querySelector(".about-story-cards");
  const cards = section
    ? Array.from(section.querySelectorAll(".about-story-card"))
    : [];

  if (!section || !cardsWrap || cards.length !== 3) {
    return;
  }

  const mobileMedia = window.matchMedia("(max-width: 600px)");
  let removeMobileCarousel = null;

  const setupMobileCarousel = () => {
    let activeIndex = 0;
    let touchStart = null;
    const controls = document.createElement("div");
    const buttons = cards.map((card, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("aria-label", `Show card ${index + 1}`);
      if (index === activeIndex) {
        button.setAttribute("aria-current", "true");
      }
      button.addEventListener("click", () => showCard(index));
      return button;
    });

    controls.className = "about-story-pagination";
    controls.setAttribute("role", "group");
    controls.setAttribute("aria-label", "About Printeze cards");
    controls.append(...buttons);
    cardsWrap.insertAdjacentElement("afterend", controls);
    cardsWrap.style.setProperty("--about-card-offset", "0%");
    section.classList.add("about-mobile-carousel-ready");

    cards.forEach((card, index) => {
      card.setAttribute("aria-hidden", index === activeIndex ? "false" : "true");
    });

    const showCard = (nextIndex) => {
      const next = Math.max(0, Math.min(cards.length - 1, nextIndex));
      if (next === activeIndex) {
        return;
      }

      activeIndex = next;
      cardsWrap.style.setProperty("--about-card-offset", `${activeIndex * -100}%`);

      cards.forEach((card, index) => {
        card.setAttribute("aria-hidden", index === activeIndex ? "false" : "true");
      });

      buttons.forEach((button, index) => {
        if (index === activeIndex) {
          button.setAttribute("aria-current", "true");
        } else {
          button.removeAttribute("aria-current");
        }
      });
    };

    const handleTouchStart = (event) => {
      if (event.touches.length !== 1) {
        touchStart = null;
        return;
      }

      touchStart = {
        x: event.touches[0].clientX,
        y: event.touches[0].clientY
      };
    };

    const handleTouchEnd = (event) => {
      if (!touchStart || !event.changedTouches.length) {
        return;
      }

      const deltaX = event.changedTouches[0].clientX - touchStart.x;
      const deltaY = event.changedTouches[0].clientY - touchStart.y;
      touchStart = null;

      if (Math.abs(deltaX) < 45 || Math.abs(deltaX) <= Math.abs(deltaY)) {
        return;
      }

      showCard(activeIndex + (deltaX < 0 ? 1 : -1));
    };

    cardsWrap.addEventListener("touchstart", handleTouchStart, { passive: true });
    cardsWrap.addEventListener("touchend", handleTouchEnd, { passive: true });

    return () => {
      cardsWrap.removeEventListener("touchstart", handleTouchStart);
      cardsWrap.removeEventListener("touchend", handleTouchEnd);
      cardsWrap.style.removeProperty("--about-card-offset");
      controls.remove();
      section.classList.remove("about-mobile-carousel-ready");

      cards.forEach((card) => {
        card.removeAttribute("aria-hidden");
      });
    };
  };

  const syncMobileCarousel = () => {
    if (mobileMedia.matches && !removeMobileCarousel) {
      removeMobileCarousel = setupMobileCarousel();
    } else if (!mobileMedia.matches && removeMobileCarousel) {
      removeMobileCarousel();
      removeMobileCarousel = null;
    }
  };

  syncMobileCarousel();
  if (typeof mobileMedia.addEventListener === "function") {
    mobileMedia.addEventListener("change", syncMobileCarousel);
  } else {
    mobileMedia.addListener(syncMobileCarousel);
  }

  if (
    typeof gsap === "undefined" ||
    typeof ScrollTrigger === "undefined"
  ) {
    console.error("GSAP or ScrollTrigger failed to load.");
    return;
  }

  gsap.registerPlugin(ScrollTrigger);

  const mm = gsap.matchMedia();

  mm.add("(min-width: 1001px) and (prefers-reduced-motion: no-preference)", () => {
    gsap.set(cards, {
      clearProps: "all"
    });

    gsap.set(cards[0], {
      yPercent: 0,
      scale: 1,
      autoAlpha: 1,
      zIndex: 3
    });

    gsap.set(cards[1], {
      yPercent: 18,
      scale: 0.97,
      autoAlpha: 0,
      zIndex: 4
    });

    gsap.set(cards[2], {
      yPercent: 18,
      scale: 0.97,
      autoAlpha: 0,
      zIndex: 5
    });

    const tl = gsap.timeline({
      defaults: {
        ease: "none"
      },

      scrollTrigger: {
        trigger: section,
        start: "top top",
        end: "+=1800",
        pin: true,
        scrub: 1,
        anticipatePin: 1,
        invalidateOnRefresh: true
      }
    });

    /* CARD 01 HOLD */
    tl.to({}, {
      duration: 0.35
    });

    /* CARD 01 OUT */
    tl.to(cards[0], {
      yPercent: -16,
      scale: 0.94,
      autoAlpha: 0,
      duration: 0.72
    });

    /* CARD 02 IN */
    tl.fromTo(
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
    tl.to({}, {
      duration: 0.45
    });

    /* CARD 02 OUT */
    tl.to(cards[1], {
      yPercent: -16,
      scale: 0.94,
      autoAlpha: 0,
      duration: 0.72
    });

    /* CARD 03 IN */
    tl.fromTo(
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

    /* FINAL HOLD */
    tl.to({}, {
      duration: 0.7
    });

    section.classList.add("about-gsap-ready");

    return () => {
      tl.scrollTrigger?.kill();
      tl.kill();

      section.classList.remove("about-gsap-ready");

      gsap.set(cards, {
        clearProps: "all"
      });
    };
  });

  mm.add("(min-width: 601px) and (max-width: 1000px) and (prefers-reduced-motion: no-preference)", () => {
    gsap.set(cards, {
      yPercent: -38,
      scale: 0.98,
      autoAlpha: 0,
      zIndex: 1,
      "--about-card-y": "-38%",
      "--about-card-scale": 0.98,
      "--about-card-opacity": 0,
      "--about-card-layer": 1
    });

    gsap.set(cards[0], {
      yPercent: -50,
      scale: 1,
      autoAlpha: 1,
      zIndex: 3,
      "--about-card-y": "-50%",
      "--about-card-scale": 1,
      "--about-card-opacity": 1,
      "--about-card-layer": 3
    });

    gsap.set(cards[1], {
      zIndex: 4,
      "--about-card-layer": 4
    });

    gsap.set(cards[2], {
      zIndex: 5,
      "--about-card-layer": 5
    });

    section.classList.add("about-responsive-gsap-ready");
    section.classList.add("about-gsap-ready");

    const tl = gsap.timeline({
      defaults: {
        ease: "none"
      },

      scrollTrigger: {
        trigger: cardsWrap,
        start: "top 15%",
        end: "+=1350",
        pin: cardsWrap,
        pinSpacing: true,
        scrub: 1.5,
        anticipatePin: 1,
        invalidateOnRefresh: true
      }
    });

    /* CARD 01 HOLD */
    tl.to({}, {
      duration: 0.9
    });

    /* CARD 01 OUT */
    tl.to(cards[0], {
      yPercent: -62,
      scale: 0.96,
      autoAlpha: 0,
      "--about-card-y": "-62%",
      "--about-card-scale": 0.96,
      "--about-card-opacity": 0,
      duration: 0.72
    });

    /* CARD 02 IN */
    tl.fromTo(
      cards[1],
      {
        yPercent: -38,
        scale: 0.98,
        autoAlpha: 0,
        "--about-card-y": "-38%",
        "--about-card-scale": 0.98,
        "--about-card-opacity": 0
      },
      {
        yPercent: -50,
        scale: 1,
        autoAlpha: 1,
        "--about-card-y": "-50%",
        "--about-card-scale": 1,
        "--about-card-opacity": 1,
        duration: 0.72
      },
      "<"
    );

    /* CARD 02 HOLD */
    tl.to({}, {
      duration: 0.7
    });

    /* CARD 02 OUT */
    tl.to(cards[1], {
      yPercent: -62,
      scale: 0.96,
      autoAlpha: 0,
      "--about-card-y": "-62%",
      "--about-card-scale": 0.96,
      "--about-card-opacity": 0,
      duration: 0.72
    });

    /* CARD 03 IN */
    tl.fromTo(
      cards[2],
      {
        yPercent: -38,
        scale: 0.98,
        autoAlpha: 0,
        "--about-card-y": "-38%",
        "--about-card-scale": 0.98,
        "--about-card-opacity": 0
      },
      {
        yPercent: -50,
        scale: 1,
        autoAlpha: 1,
        "--about-card-y": "-50%",
        "--about-card-scale": 1,
        "--about-card-opacity": 1,
        duration: 0.72
      },
      "<"
    );

    /* FINAL HOLD */
    tl.to({}, {
      duration: 0.9
    });

    return () => {
      tl.scrollTrigger?.kill();
      tl.kill();

      section.classList.remove("about-responsive-gsap-ready");
      section.classList.remove("about-gsap-ready");
      cardsWrap.style.removeProperty("--about-card-stage-height");

      gsap.set(cards, {
        clearProps: "all"
      });
    };
  });

  mm.add("(prefers-reduced-motion: reduce)", () => {
    section.classList.remove("about-responsive-gsap-ready");
    section.classList.remove("about-gsap-ready");

    gsap.set(cards, {
      clearProps: "all"
    });
  });

  window.addEventListener("load", () => {
    ScrollTrigger.refresh();
  });
});
