const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class ClassList {
  constructor(value = "") {
    this.names = new Set(value.split(/\s+/).filter(Boolean));
  }

  add(...names) {
    names.forEach((name) => this.names.add(name));
  }

  remove(...names) {
    names.forEach((name) => this.names.delete(name));
  }

  toggle(name, force) {
    if (force === undefined) {
      force = !this.names.has(name);
    }
    if (force) this.names.add(name);
    else this.names.delete(name);
    return force;
  }

  contains(name) {
    return this.names.has(name);
  }
}

class Element {
  constructor(className = "") {
    this.classList = new ClassList(className);
    this.attributes = new Map();
    this.listeners = new Map();
    this.children = [];
    this.styleValues = new Map();
    this.style = {
      setProperty: (name, value) => this.styleValues.set(name, value),
      getPropertyValue: (name) => this.styleValues.get(name) || "",
      removeProperty: (name) => this.styleValues.delete(name)
    };
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  addEventListener(name, callback) {
    this.listeners.set(name, callback);
  }

  removeEventListener(name) {
    this.listeners.delete(name);
  }

  dispatch(name, event) {
    this.listeners.get(name)?.(event);
  }

  append(...elements) {
    this.children.push(...elements);
  }

  insertAdjacentElement(_position, element) {
    this.after = element;
  }

  remove() {
    this.removed = true;
  }
}

function bootMobileHome() {
  const cards = [1, 2, 3].map((index) => new Element(`about-story-card about-card-${index}`));
  const stage = new Element("about-story-cards");
  const section = new Element("about-story");
  section.querySelector = () => stage;
  section.querySelectorAll = () => cards;

  let ready;
  const document = {
    addEventListener: (_name, callback) => { ready = callback; },
    querySelector: () => section,
    createElement: () => new Element()
  };
  const window = {
    matchMedia: (query) => ({
      matches: query.includes("max-width: 600px"),
      addEventListener() {},
      addListener() {}
    }),
    setTimeout,
    clearTimeout
  };

  const sourcePath = path.join(__dirname, "..", "static", "js", "home.js");
  vm.runInNewContext(fs.readFileSync(sourcePath, "utf8"), { document, window, console: { error() {} } });
  ready();
  return { cards, stage, section, dots: stage.after.children };
}

test("mobile About cards swipe across a clipped 100% flex track", async () => {
  const { cards, stage, dots } = bootMobileHome();
  const delay = () => new Promise((resolve) => setTimeout(resolve, 200));

  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "0%");
  assert.equal(cards[0].getAttribute("aria-hidden"), "false");
  assert.equal(cards[1].getAttribute("aria-hidden"), "true");
  assert.equal(dots[0].getAttribute("aria-label"), "Show card 1");
  assert.equal(dots[0].getAttribute("aria-current"), "true");

  const swipe = async (fromX, fromY, toX, toY) => {
    stage.dispatch("touchstart", { touches: [{ clientX: fromX, clientY: fromY }] });
    stage.dispatch("touchend", { changedTouches: [{ clientX: toX, clientY: toY }] });
    await delay();
  };

  await swipe(120, 100, 60, 101);
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "-100%");
  assert.equal(cards[1].getAttribute("aria-hidden"), "false");
  assert.equal(dots[1].getAttribute("aria-current"), "true");

  await swipe(120, 100, 60, 101);
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "-200%");
  assert.equal(dots[2].getAttribute("aria-current"), "true");

  await swipe(60, 100, 120, 101);
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "-100%");

  await swipe(60, 100, 120, 101);
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "0%");

  await swipe(100, 100, 90, 180);
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "0%");

  dots[2].dispatch("click");
  assert.equal(stage.style.getPropertyValue("--about-card-offset"), "-200%");
  assert.equal(dots[2].getAttribute("aria-current"), "true");
});

test("mobile About cards are clipped into equal-width flex slides", () => {
  const cssPath = path.join(__dirname, "..", "static", "css", "home.css");
  const source = fs.readFileSync(cssPath, "utf8");
  const start = source.indexOf("/* Unpinned About carousel track for mobile only. */");
  const mobileRules = source.slice(start);

  assert.notEqual(start, -1);
  assert.match(mobileRules, /\.about-story \.about-story-cards\s*\{[^}]*display:\s*flex;[^}]*overflow:\s*hidden;/s);
  assert.match(mobileRules, /\.about-story \.about-story-card\s*\{[^}]*flex:\s*0 0 100%;[^}]*transform:\s*translateX\(var\(--about-card-offset, 0%\)\);/s);
});

test("mobile track overrides the legacy hidden-card fallback", () => {
  const cssPath = path.join(__dirname, "..", "static", "css", "home.css");
  const source = fs.readFileSync(cssPath, "utf8");
  const start = source.indexOf("/* Unpinned About carousel track for mobile only. */");
  const mobileRules = source.slice(start);

  assert.ok(
    /\.about-story\.about-mobile-carousel-ready\s+\.about-story-card\s*\{[^}]*opacity:\s*1;[^}]*visibility:\s*visible;/s.test(mobileRules),
    "the mobile-ready rule must reveal every track slide over the older fallback"
  );
});

test("responsive GSAP positioning remains tablet-only", () => {
  const cssPath = path.join(__dirname, "..", "static", "css", "home.css");
  const source = fs.readFileSync(cssPath, "utf8");

  assert.ok(
    /@media\s*\(min-width:\s*601px\)\s*and\s*\(max-width:\s*1000px\)\s*and\s*\(prefers-reduced-motion:\s*no-preference\)\s*\{\s*\.about-story\.about-responsive-gsap-ready\s+\.about-story-cards/.test(source),
    "the responsive GSAP card stage should remain scoped to tablet widths"
  );
  assert.ok(
    !/@media\s*\(max-width:\s*600px\)[\s\S]*?\.about-story\.about-responsive-gsap-ready\.about-story-cards\s*\{[^}]*position:\s*relative\s*!important;[^}]*height:\s*min\(68vh/.test(source),
    "mobile should not retain the pinned stage's fixed height and absolute cards"
  );
});
