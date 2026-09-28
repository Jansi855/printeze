document.addEventListener("DOMContentLoaded", () => {
  if (
    typeof gsap === "undefined" ||
    typeof ScrollTrigger === "undefined"
  ) {
    console.error("GSAP or ScrollTrigger failed to load.");
    return;
  }

  gsap.registerPlugin(ScrollTrigger);

  const section = document.querySelector(".about-story");
  const layout = document.querySelector(".about-story-layout");
  const cards = gsap.utils.toArray(".about-story-card");

  if (!section || !layout || cards.length !== 3) {
    return;
  }

  const mm = gsap.matchMedia();

  mm.add("(min-width: 901px)", () => {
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

  mm.add("(max-width: 900px)", () => {
    section.classList.remove("about-gsap-ready");

    gsap.set(cards, {
      clearProps: "all"
    });
  });

  window.addEventListener("load", () => {
    ScrollTrigger.refresh();
  });
});
