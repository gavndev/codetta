// The A–Z scrubber: letters down the right edge of a long list (your artists in the Library), like
// Apple Music's. Tap a letter, or slide along them, and the list jumps there; a big letter shows
// where you are while you slide. Letters with nothing under them are dimmed.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h } from "./dom.js";
import { els } from "./state.js";
import { fold } from "./browse.js";

const LETTERS = ["#", ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"];
const MIN_ITEMS = 40; // shorter lists scroll fine on their own
const MIN_HEIGHT = 260; // less room than this (a phone on its side): no scrubber

const bar = { el: null, bubble: null, first: new Map(), observer: null };

/** The letter a name files under: its first letter without accents, "#" for digits and the rest. */
export function letterOf(name) {
  const c = (fold(String(name || "")).trim()[0] || "").toUpperCase();
  return c >= "A" && c <= "Z" ? c : "#";
}

function place() {
  const el = bar.el;
  if (!el || el.hidden) return;
  const r = els.browser.getBoundingClientRect();
  const pad = parseFloat(getComputedStyle(els.browser).paddingBottom) || 0;
  const top = r.top + 8, bottom = Math.min(r.bottom, innerHeight) - Math.max(16, pad - 24);
  const height = bottom - top;
  el.classList.toggle("az-off", height < MIN_HEIGHT);
  el.style.top = `${top}px`;
  el.style.height = `${Math.max(0, height)}px`;
  el.style.right = `${Math.max(0, innerWidth - r.right)}px`;
}

function jump(letter) {
  // A letter with nothing under it goes to the next one that has something (Z with nothing: the last one).
  const from = LETTERS.indexOf(letter);
  const at = [...LETTERS.slice(from), ...LETTERS.slice(0, from).reverse()].find((l) => bar.first.has(l));
  const target = at && bar.first.get(at);
  if (!target) return;
  const row = els.folders.querySelector(`[data-path="${CSS.escape(target)}"]`);
  if (!row) return;
  const top = els.browser.getBoundingClientRect().top;
  els.browser.scrollTop += row.getBoundingClientRect().top - top - 12;
}

function letterAt(y) {
  const r = bar.el.getBoundingClientRect();
  const i = Math.floor(((y - r.top) / r.height) * LETTERS.length);
  return LETTERS[Math.max(0, Math.min(LETTERS.length - 1, i))];
}

function show(letter) {
  bar.bubble.textContent = letter;
  bar.bubble.hidden = false;
  for (const b of bar.el.querySelectorAll("button")) b.classList.toggle("on", b.dataset.letter === letter);
}

function build() {
  bar.bubble = h("div", { class: "az-bubble", "aria-hidden": "true", hidden: true });
  bar.el = h("nav", { class: "az-scrubber", "aria-label": "Jump to a letter", hidden: true },
    LETTERS.map((l) => h("button", { type: "button", dataset: { letter: l }, "aria-label": l === "#" ? "Numbers and symbols" : l,
      onclick: (e) => { if (e.detail === 0) jump(l); } }, l)), // a keyboard press (a pointer goes through the slide below)
    bar.bubble);
  let sliding = null, last = "";
  const move = (e) => {
    const l = letterAt(e.clientY);
    if (l === last) return;
    last = l;
    show(l);
    jump(l);
  };
  bar.el.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    sliding = e.pointerId;
    last = "";
    bar.el.setPointerCapture(e.pointerId);
    bar.el.classList.add("sliding");
    move(e);
  });
  bar.el.addEventListener("pointermove", (e) => { if (e.pointerId === sliding) move(e); });
  const end = (e) => {
    if (e.pointerId !== sliding) return;
    sliding = null;
    bar.el.classList.remove("sliding");
    bar.bubble.hidden = true;
    for (const b of bar.el.querySelectorAll("button.on")) b.classList.remove("on");
  };
  bar.el.addEventListener("pointerup", end);
  bar.el.addEventListener("pointercancel", end);
  document.body.append(bar.el);
  bar.observer = new ResizeObserver(place);
  bar.observer.observe(els.browser);
  addEventListener("resize", place);
}

/** Show the scrubber for ``items`` ({path, name}, in the order they're drawn), or hide it (null, or a
 *  list too short to need one). */
export function scrubber(items) {
  if (!items || items.length < MIN_ITEMS) {
    if (bar.el) bar.el.hidden = true;
    return;
  }
  if (!bar.el) build();
  bar.first = new Map();
  for (const it of items) {
    const l = letterOf(it.name);
    if (!bar.first.has(l)) bar.first.set(l, it.path);
  }
  for (const b of bar.el.querySelectorAll("button")) b.classList.toggle("empty", !bar.first.has(b.dataset.letter));
  bar.el.hidden = false;
  place();
}
