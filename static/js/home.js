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

  if (!section || !layout || cards.length < 2) {
    return;
  }

  const mm = gsap.matchMedia();

  /* =====================================================
     DESKTOP — SOHUB STYLE SCROLL STORY
     ===================================================== */

  mm.add("(min-width: 901px)", () => {

    /*
      Reset the conflicting sticky/height rules that
      we added during our earlier experiments.
    */

    gsap.set(section, {
      position: "relative",
      minHeight: "100vh",
      height: "100vh",
      overflow: "visible"
    });

    gsap.set(layout, {
      position: "relative",
      top: "auto",
      height: "100vh",
      minHeight: "100vh",
      display: "grid",
      alignItems: "center"
    });


    /* ===================================================
       RIGHT CARD STAGE
       =================================================== */

    const cardStage =
      document.querySelector(".about-story-cards");

    gsap.set(cardStage, {
      position: "relative",
      height: 430,
      minHeight: 430,
      display: "block"
    });


    /* Put every card in exactly the same location */

    gsap.set(cards, {
      position: "absolute",
      top: 0,
      left: 0,
      right: 0,

      width: "100%",
      height: 430,

      margin: 0,

      transformOrigin: "center center",

      force3D: true
    });


    /* ===================================================
       INITIAL CARD STATES
       =================================================== */

    cards.forEach((card, index) => {

      if (index === 0) {

        gsap.set(card, {
          y: 0,
          scale: 1,
          autoAlpha: 1,
          filter: "blur(0px)",
          zIndex: 10
        });

      } else {

        gsap.set(card, {
          y: 130,
          scale: 0.96,
          autoAlpha: 0,
          filter: "blur(2px)",
          zIndex: 5 + index
        });

      }

    });


    cards[0].classList.add("is-active");


    /* ===================================================
       SCROLL TIMELINE
       =================================================== */

    const timeline = gsap.timeline({

      defaults: {
        ease: "none"
      },

      scrollTrigger: {

        trigger: section,

        start: "top top",

        /*
          This determines how much scrolling the entire
          animation gets.

          Larger = slower / more cinematic.
        */

        end: "+=2200",

        pin: true,

        scrub: 1,

        anticipatePin: 1,

        invalidateOnRefresh: true,


        /* Update active card */

        onUpdate: (self) => {

          const index = Math.min(
            cards.length - 1,

            Math.round(
              self.progress *
              (cards.length - 1)
            )
          );

          cards.forEach((card, i) => {
            card.classList.toggle(
              "is-active",
              i === index
            );
          });

        }

      }

    });


    /* ===================================================
       CARD 01 -> CARD 02
       =================================================== */

    timeline

      .to(
        cards[0],
        {
          y: -95,
          scale: 0.92,
          autoAlpha: 0,
          filter: "blur(2px)",
          duration: 1
        },
        0
      )

      .fromTo(
        cards[1],

        {
          y: 130,
          scale: 0.96,
          autoAlpha: 0,
          filter: "blur(2px)"
        },

        {
          y: 0,
          scale: 1,
          autoAlpha: 1,
          filter: "blur(0px)",
          duration: 1
        },

        0
      );


    /* ===================================================
       Small pause on Card 02
       =================================================== */

    timeline.to(
      {},
      {
        duration: 0.22
      }
    );


    /* ===================================================
   CARD 01 -> CARD 02
   =================================================== */

timeline

  /* Card 01 leaves first */
  .to(
    cards[0],
    {
      y: -110,
      scale: 0.94,
      autoAlpha: 0,
      duration: 0.75,
      ease: "power1.inOut"
    },
    0
  )

  /* Card 02 rises in slightly after */
  .fromTo(
    cards[1],
    {
      y: 100,
      scale: 0.97,
      autoAlpha: 0
    },
    {
      y: 0,
      scale: 1,
      autoAlpha: 1,
      duration: 0.8,
      ease: "power1.out"
    },
    0.35
  )


  /* Hold card 02 */

  .to(
    {},
    {
      duration: 0.35
    }
  )


  /* ===================================================
     CARD 02 -> CARD 03
     =================================================== */

  .to(
    cards[1],
    {
      y: -110,
      scale: 0.94,
      autoAlpha: 0,
      duration: 0.75,
      ease: "power1.inOut"
    }
  )

  .fromTo(
    cards[2],
    {
      y: 100,
      scale: 0.97,
      autoAlpha: 0
    },
    {
      y: 0,
      scale: 1,
      autoAlpha: 1,
      duration: 0.8,
      ease: "power1.out"
    },
    "-=0.4"
  )


  /* Hold card 03 */

  .to(
    {},
    {
      duration: 0.35
    }
  );

    


    /* ===================================================
       CLEANUP
       =================================================== */

    return () => {
      timeline.scrollTrigger?.kill();
      timeline.kill();
    };

  });


  /* =====================================================
     MOBILE — NORMAL STACK
     ===================================================== */

  mm.add("(max-width: 900px)", () => {

    gsap.set(section, {
      clearProps:
        "height,minHeight,position,overflow"
    });

    gsap.set(layout, {
      clearProps:
        "height,minHeight,position,top"
    });

    gsap.set(".about-story-cards", {
      clearProps:
        "height,minHeight,display,position"
    });

    gsap.set(cards, {
      clearProps:
        "position,top,left,right,width,height,margin,y,scale,opacity,visibility,filter,zIndex,transform"
    });

  });


  /* Recalculate after fonts/images are loaded */

  window.addEventListener("load", () => {
    ScrollTrigger.refresh();
  });

});