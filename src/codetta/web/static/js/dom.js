// Tiny DOM helpers (h, $, icons) and motion helpers.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

// ---- Tiny DOM helpers ----------------------------------------------------------

export const $ = (sel, root = document) => root.querySelector(sel);

/** Create an element: h("div", {class: "x", onclick: fn}, child, "text", ...) */
/** Sentences side by side, each its own text (a translation matches whole sentences). */
export const sentences = (list) => list.flatMap((s, i) => (i ? [" ", h("span", {}, s)] : [h("span", {}, s)]));

/** A quiet line saying what's being looked up online ("Looking for a bio on Wikipedia…"), shown only
 *  if the answer takes a moment, so a quick (already kept) answer never flashes it. */
export function lookingFor(text, delay = 500) {
  const el = h("p", { class: "looking-for", role: "status", hidden: true }, text);
  setTimeout(() => { el.hidden = false; }, delay);
  return el;
}

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (["value", "checked", "disabled", "indeterminate", "open"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  // dir="auto" marks the user's own text (titles, artists, folder names): never translated.
  if (attrs?.dir === "auto" && !("translate" in attrs) && tag !== "input" && tag !== "textarea") el.setAttribute("translate", "no");
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}

/** Like el.replaceChildren(...), but skips null/false (which would render as "null"). */
// Actions still waiting for an answer, by the button's data-act name (such as "skip:<album>").
const inFlight = new Set();

function markWorking(el) {
  if (el.classList.contains("working")) return;
  el.classList.add("working");
  el.setAttribute("aria-busy", "true");
  el.prepend(h("span", { class: "spinner working-spin", "aria-hidden": "true" }));
}

function unmarkWorking(el) {
  el.classList.remove("working");
  el.removeAttribute("aria-busy");
  el.querySelector(":scope > .working-spin")?.remove();
}

/** While fn runs, show it on the button that started it: a spinner inside, and a second press does nothing.
 *  For actions that wait on the server (or on slskd), so a tap never looks ignored. A button with a
 *  data-act name keeps its spinner when its window redraws: see restoreWorking. */
export async function working(el, fn) {
  if (!el?.classList) return fn();
  const key = el.dataset.act || null;
  if (el.classList.contains("working") || (key && inFlight.has(key))) return undefined;
  if (key) inFlight.add(key);
  markWorking(el);
  try { return await fn(); } finally {
    if (key) {
      inFlight.delete(key);
      for (const b of document.querySelectorAll(`[data-act="${CSS.escape(key)}"]`)) unmarkWorking(b);
    }
    unmarkWorking(el);
  }
}

/** After a window redraws: put the spinner back on buttons whose action is still running. */
export function restoreWorking(...roots) {
  if (!inFlight.size) return;
  for (const root of roots) {
    for (const el of root.querySelectorAll("[data-act]")) if (inFlight.has(el.dataset.act)) markWorking(el);
  }
}

export function setKids(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

// ---- Motion helpers ------------------------------------------------------------------

export const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Play an exit animation (CSS class ``cls``), then call ``done``. Instant with reduced motion.
    ``done(true)``: it was called back meanwhile (someone took the class off), so it shouldn't be hidden now. */
export function playOut(el, cls, done) {
  if (reducedMotion() || el.hidden) { done(); return; }
  let finished = false;
  const finish = () => {
    if (finished) return;
    finished = true;
    const back = !el.classList.contains(cls);
    el.classList.remove(cls);
    done(back);
  };
  el.classList.add(cls);
  el.addEventListener("animationend", finish, { once: true });
  setTimeout(finish, 400); // safety net if the animation doesn't run
}

/** Restart an entrance animation class on an element. */
export function replay(el, cls) {
  el.classList.remove("nav-forward", "nav-back", "nav-fade", cls);
  void el.offsetWidth; // force reflow so the animation starts again
  el.classList.add(cls);
}

/**
 * Codetta's own confirmation sheet. Resolves true (confirmed) or false.
 * ask({ title, message, details, confirmLabel, cancelLabel, danger })
 */
export function ask({ title, message = "", details = null, confirmLabel = "OK", cancelLabel = "Cancel", danger = false, cls = "" }) {
  return new Promise((resolve) => {
    const d = $("#confirm-dialog");
    if (d.extraCls?.length) d.classList.remove(...d.extraCls); // from the last ask()
    d.extraCls = cls ? cls.split(" ") : [];
    if (d.extraCls.length) d.classList.add(...d.extraCls);
    const ok = $("#confirm-ok");
    const cancel = $("#confirm-cancel");
    $("#confirm-title").textContent = title;
    setKids($("#confirm-body"), message ? h("p", { class: "confirm-msg" }, message) : null, details);
    ok.textContent = confirmLabel;
    ok.className = `btn ${danger ? "danger-fill" : "primary"}`;
    cancel.hidden = cancelLabel == null;
    cancel.textContent = cancelLabel ?? "";
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      closeDialog(d);
      resolve(value);
    };
    ok.onclick = () => finish(true);
    cancel.onclick = () => finish(false);
    // Escape or a tap outside: dismissed, not the second button. It answers null (falsy, so "if (!ok)" still
    // reads it as no), and a dialog whose second button does something (Import and match) can tell it apart.
    d.oncancel = (e) => { e.preventDefault(); finish(null); }; // Escape
    d.onclick = (e) => { if (e.target === d) finish(null); }; // backdrop
    openDialog(d);
    setTimeout(() => (danger ? cancel : ok).focus(), 60); // safe default for destructive actions
  });
}

/** Covers come in every shape: CD and vinyl squares, a Japanese CD with its obi (taller), a cassette
 *  J-card, a long soundtrack sleeve. In a square spot, a cover that isn't square keeps its own shape:
 *  it's as wide (or as tall) as the spot, the rest of the spot is left empty, and the rounded corners
 *  and shadow are the cover's own, so it lines up with the squares around it without anything added
 *  or cut. Returns the image (for chaining). */
export function fitCover(img) { // for the square spots: grids, rows, small tiles
  const check = () => {
    const r = img.naturalWidth && img.naturalHeight ? img.naturalWidth / img.naturalHeight : 1;
    const box = img.parentElement;
    if (!box || box.querySelectorAll(":scope > img").length > 1) return; // a row of several isn't one cover's spot
    if (Math.abs(r - 1) < 0.04) { box.classList.remove("cover-shaped", "cover-wide", "cover-tall"); return; }
    box.style.setProperty("--ar", r.toFixed(4));
    box.classList.add("cover-shaped", r > 1 ? "cover-wide" : "cover-tall");
  };
  if (img.complete && img.naturalWidth) setTimeout(check, 0); else img.addEventListener("load", check, { once: true });
  return img;
}

/** Put a floating menu on the page. Opened from inside a window (a <dialog>, such as the player), it
 *  joins the browser's top layer beside it; left in the page, the window would cover it. */
export function floatMenu(menu, from = null) {
  const win = from?.closest?.("dialog[open]") || null;
  (win || document.body).append(menu); // inside the window: while it's open, the page outside it can't be touched
  if (win && typeof menu.showPopover === "function") {
    menu.popover = "manual"; // and in the top layer, so the window's own edges don't cut it off
    menu.showPopover();
  }
}

/** A big cover in a box of its own (an album's page, the player): the box takes the cover's shape
 *  instead of a square, so the whole cover shows with nothing added around it. ``--ar`` on the box is
 *  width / height; the stylesheet sizes the box from it. Returns the image (for chaining). */
export function ownShape(img) {
  const apply = () => {
    const box = img.parentElement;
    if (!box || !img.naturalWidth || !img.naturalHeight) return;
    box.style.setProperty("--ar", String(coverRatio({ width: img.naturalWidth, height: img.naturalHeight })));
    box.classList.add("cover-shape");
  };
  if (img.complete && img.naturalWidth) queueMicrotask(apply); else img.addEventListener("load", apply, { once: true });
  return img;
}

/** The shape of a cover (width / height) from what the server knows, kept within shapes worth drawing. */
export const coverRatio = (art) => (art?.width && art?.height ? Math.min(3.2, Math.max(0.45, art.width / art.height)) : 1);

/** The open windows, oldest first: one with another over it is blurred like the page is (``under`` in app.css). */
let windows = [];
export function stackWindow(dialog, open) {
  windows = windows.filter((d) => d !== dialog && d.open);
  dialog.classList.remove("under");
  if (open) windows.push(dialog);
  windows.forEach((d, i) => d.classList.toggle("under", i < windows.length - 1));
}
document.addEventListener("close", (e) => { if (e.target instanceof HTMLDialogElement) stackWindow(e.target, false); }, true);

export function closeDialog(dialog) {
  if (!dialog.open || dialog.classList.contains("closing")) return;
  stackWindow(dialog, false);
  dialog.cancelClose = false;
  playOut(dialog, "closing", () => { if (!dialog.cancelClose) dialog.close(); });
}

/** One finger dragged across ``el``. ``take(s)`` says whether this drag is ours once its direction is
 *  known (``s.axis`` is "x" or "y", ``s.dx``/``s.dy`` how far); if not, the page scrolls as usual.
 *  ``move`` follows the finger, ``end`` gets how fast it left (px/ms) and whether it was cut short.
 *  Sliders and text fields keep their own touches. */
export function onSwipe(el, { take, move, end }) {
  let s = null;
  el.addEventListener("touchstart", (ev) => {
    s = null;
    if (ev.touches.length !== 1 || ev.target.closest?.("input, textarea, select, .ps-grip")) return; // a grip drags its song, not the player
    const p = ev.touches[0];
    s = { x: p.clientX, y: p.clientY, at: ev.timeStamp, axis: "", dx: 0, dy: 0, target: ev.target };
  }, { passive: true });
  el.addEventListener("touchmove", (ev) => {
    if (!s) return;
    const p = ev.touches[0];
    s.dx = p.clientX - s.x; s.dy = p.clientY - s.y;
    if (!s.axis) {
      if (ev.touches.length !== 1) { s = null; return; }
      if (Math.abs(s.dx) < 10 && Math.abs(s.dy) < 10) return;
      s.axis = Math.abs(s.dx) > Math.abs(s.dy) ? "x" : "y";
      if (!take(s)) { s = null; return; }
    }
    if (ev.cancelable) ev.preventDefault(); // ours: the page stays put
    move?.(s);
  }, { passive: false });
  const done = (cancelled) => (ev) => {
    const was = s;
    s = null;
    if (!was?.axis) return;
    const ms = Math.max(1, ev.timeStamp - was.at);
    end(was, { speed: Math.hypot(was.dx, was.dy) / ms, cancelled });
  };
  el.addEventListener("touchend", done(false));
  el.addEventListener("touchcancel", done(true));
}

// ---- Sheets you can drag down to close (a phone) ------------------------------------------------------
//
// On a phone a sheet rises from the bottom; like an iPhone's, it can be dragged back down. It follows the
// finger, and past 120 px (or with a flick) it goes; anything less springs back. Only once whatever was
// touched is scrolled to its top, so scrolling inside a sheet still scrolls. Going is the sheet's own
// "cancel", as Escape: a sheet that asks first (unsaved changes) still asks, and a choice of two answers
// "dismissed". The full player has its own drag (player.js); a sheet in the middle of the screen has none.

const phoneSheets = window.matchMedia("(max-width: 760px)");
const DRAG_AWAY = 120; // px down that closes a sheet
const DRAG_FLICK = 0.5; // px per ms: a quick flick closes it from less far

function scrolledInside(target, sheet) {
  for (let el = target; el && el !== sheet; el = el.parentElement) {
    if (el.scrollTop > 0 && /auto|scroll/.test(getComputedStyle(el).overflowY)) return true;
  }
  return sheet.scrollTop > 0;
}

function sheetDrag(sheet) {
  if (sheet.dataset.drag) return;
  sheet.dataset.drag = "1";
  const rest = () => { sheet.style.removeProperty("translate"); sheet.style.removeProperty("transition"); };
  sheet.addEventListener("close", rest);
  onSwipe(sheet, {
    take: (s) => phoneSheets.matches && s.axis === "y" && s.dy > 0 && !sheet.classList.contains("player-sheet")
      && !sheet.classList.contains("confirm-center") && !sheet.classList.contains("closing") && !scrolledInside(s.target, sheet),
    move: (s) => {
      sheet.style.transition = "none";
      sheet.style.translate = `0 ${Math.max(0, s.dy)}px`;
    },
    end: (s, { speed, cancelled }) => {
      const away = !cancelled && (s.dy > DRAG_AWAY || (s.dy > 30 && speed > DRAG_FLICK));
      const back = () => { sheet.style.transition = reducedMotion() ? "none" : "translate 220ms cubic-bezier(0.2, 0.8, 0.2, 1)"; sheet.style.translate = "0 0"; setTimeout(rest, 230); };
      if (!away) { back(); return; }
      const go = () => {
        const ev = new Event("cancel", { cancelable: true });
        sheet.dispatchEvent(ev);
        if (!ev.defaultPrevented) sheet.close();
        // It asked first (unsaved changes) and is still here: back where it was.
        setTimeout(() => { if (sheet.open && !sheet.classList.contains("closing")) back(); }, 60);
      };
      if (reducedMotion()) { go(); return; }
      sheet.style.transition = "translate 200ms cubic-bezier(0.3, 0.7, 0.4, 1)";
      sheet.style.translate = `0 ${sheet.offsetHeight}px`;
      setTimeout(go, 200);
    },
  });
}

export function openDialog(dialog) {
  if (dialog.open) {
    // Reopened while its close animation was still playing: keep it open.
    dialog.cancelClose = true;
    dialog.classList.remove("closing");
    stackWindow(dialog, true);
    return;
  }
  dialog.showModal();
  stackWindow(dialog, true);
  if (dialog.classList.contains("sheet")) sheetDrag(dialog);
  // The browser focuses the first control, usually the close button, and Safari then draws a
  // focus ring around it even after a tap. Focus the sheet itself instead (Tab still goes
  // straight to the first control); a field meant to get focus (autofocus) keeps it.
  if (document.activeElement?.matches("[data-close], .sheet-head .icon-btn, .cc-toggle, .cc-links a, .cc-links-add")) {
    dialog.tabIndex = -1;
    dialog.focus({ preventScroll: true });
  }
}

const ICONS = {
  eyeoff: '<svg viewBox="0 0 20 20"><path d="M13.2 5.5A7.4 7.4 0 0 0 10 4.8C4.8 4.8 2 10 2 10s1.5 2.7 4.3 4.2M15.6 7.4A12.6 12.6 0 0 1 18 10s-2.8 5.2-8 5.2l-1.3-.1M11.4 7.6a2.7 2.7 0 0 0-3.5 4M16.6 2.4 3.6 17.8"/></svg>',
  up: '<svg viewBox="0 0 20 20"><path d="M10 16V4.5M5.5 9 10 4.5 14.5 9"/></svg>',
  down: '<svg viewBox="0 0 20 20"><path d="M10 4v11.5M5.5 11l4.5 4.5 4.5-4.5"/></svg>',
  eye: '<svg viewBox="0 0 20 20"><path d="M2.5 10S5.2 4.8 10 4.8 17.5 10 17.5 10 14.8 15.2 10 15.2 2.5 10 2.5 10z"/><circle cx="10" cy="10" r="2.4"/></svg>',
  surround: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="2.6" fill="currentColor" stroke="none"/><path d="M7.6 7.6a6.2 6.2 0 0 0 0 8.8M16.4 7.6a6.2 6.2 0 0 1 0 8.8M4.4 4.4a10.7 10.7 0 0 0 0 15.2M19.6 4.4a10.7 10.7 0 0 1 0 15.2"/></svg>', // our own sign for surround sound: not Dolby's
  takeout: '<svg viewBox="0 0 20 20"><path d="M3.5 5.5h13M3.5 10h13M3.5 14.5h6M12.5 14.5h4.5"/></svg>', // a list, and a minus: out of it
  credits: '<svg viewBox="0 0 20 20"><rect x="4" y="3" width="12" height="14" rx="2"/><path d="M7 7h6M7 10h6M7 13h3.5"/></svg>',
  // Profiles on other sites (js/profilelinks.js): their own marks; Rate Your Music's is a one-colour tracing of its record and waves.
  "link-musicbrainz": '<svg viewBox="0 0 24 24"><path d="M11.582 0L1.418 5.832v12.336L11.582 24V10.01L7.1 12.668v3.664c.01.111.01.225 0 .336-.103.435-.54.804-1 1.111-.802.537-1.752.509-2.166-.111-.413-.62-.141-1.631.666-2.168.384-.28.863-.399 1.334-.332V6.619c0-.154.134-.252.226-.308L11.582 3zm.836 0v6.162c.574.03 1.14.16 1.668.387a2.225 2.225 0 0 0 1.656-.717 1.02 1.02 0 1 1 1.832-.803l.004.006a1.022 1.022 0 0 1-1.295 1.197c-.34.403-.792.698-1.297.85.34.263.641.576.891.928a1.04 1.04 0 0 1 .777.125c.768.486.568 1.657-.318 1.857-.886.2-1.574-.77-1.09-1.539.02-.03.042-.06.065-.09a3.598 3.598 0 0 0-1.436-1.166 4.142 4.142 0 0 0-1.457-.369v4.01c.855.06 1.256.493 1.555.834.227.256.356.39.578.402.323.018.568.008.806 0a5.44 5.44 0 0 1 .895.022c.94-.017 1.272-.226 1.605-.446a2.533 2.533 0 0 1 1.131-.463 1.027 1.027 0 0 1 .12-.263 1.04 1.04 0 0 1 .105-.137c.023-.025.047-.044.07-.066a4.775 4.775 0 0 1 0-2.405l-.012-.01a1.02 1.02 0 1 1 .692.272h-.057a4.288 4.288 0 0 0 0 1.877h.063a1.02 1.02 0 1 1-.545 1.883l-.047-.033a1 1 0 0 1-.352-.442 1.885 1.885 0 0 0-.814.354 3.03 3.03 0 0 1-.703.365c.757.555 1.772 1.6 2.199 2.299a1.03 1.03 0 0 1 .256-.033 1.02 1.02 0 1 1-.545 1.88l-.047-.03a1.017 1.017 0 0 1-.27-1.376.72.72 0 0 1 .051-.072c-.445-.775-2.026-2.28-2.46-2.387a4.037 4.037 0 0 0-1.31-.117c-.24.008-.513.018-.866 0-.515-.027-.783-.333-1.043-.629-.26-.296-.51-.56-1.055-.611V18.5a1.877 1.877 0 0 0 .426-.135.333.333 0 0 1 .058-.027c.56-.267 1.421-.91 2.096-2.447a1.02 1.02 0 0 1-.27-1.344 1.02 1.02 0 1 1 .915 1.54 6.273 6.273 0 0 1-1.432 2.136 1.785 1.785 0 0 1 .691.306.667.667 0 0 0 .37.168 3.31 3.31 0 0 0 .888-.222 1.02 1.02 0 0 1 1.787-.79v-.005a1.02 1.02 0 0 1-.773 1.683 1.022 1.022 0 0 1-.719-.287 3.935 3.935 0 0 1-1.168.287h-.05a1.313 1.313 0 0 1-.71-.275c-.262-.177-.51-.345-1.402-.12a2.098 2.098 0 0 1-.707.2V24l10.164-5.832V5.832zm4.154 4.904a.352.352 0 0 0-.197.639l.018.01c.163.1.378.053.484-.108v-.002a.352.352 0 0 0-.303-.539zm-4.99 1.928L7.082 9.5v2l4.5-2.668zm8.385.38a.352.352 0 0 0-.295.165v.002a.35.35 0 0 0 .096.473l.013.01a.357.357 0 0 0 .487-.108.352.352 0 0 0-.301-.541zM16.09 8.647a.352.352 0 0 0-.277.163.355.355 0 0 0 .296.54c.482 0 .463-.73-.02-.703zm3.877 2.477a.352.352 0 0 0-.295.164.35.35 0 0 0 .094.475l.015.01a.357.357 0 0 0 .485-.11.352.352 0 0 0-.3-.539zm-4.375 3.594a.352.352 0 0 0-.291.172.35.35 0 0 0-.04.265.352.352 0 1 0 .33-.437zm4.375.789a.352.352 0 0 0-.295.164v.002a.352.352 0 0 0 .094.473l.015.01a.357.357 0 0 0 .485-.108.352.352 0 0 0-.3-.54zm-2.803 2.488v.002a.347.347 0 0 0-.223.084.352.352 0 0 0 .23.62.347.347 0 0 0 .23-.085.348.348 0 0 0 .12-.24.353.353 0 0 0-.35-.38.347.347 0 0 0-.007 0Z"/></svg>',
  "link-listenbrainz": '<svg viewBox="0 0 27 30"><path d="M13 1 1 8v14l12 7z"/><path opacity=".5" d="m14 1 12 7v14l-12 7z"/></svg>',
  "link-rym": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" opacity=".28"/><path opacity=".42" d="M1.94 9.11C2.63 8.17 3.29 6.42 3.97 5.54C4.71 4.56 5.46 3.97 6.21 3.51C6.95 3.06 7.7 2.72 8.45 2.82C9.19 2.92 9.94 3.55 10.69 4.12C11.43 4.68 12.18 5.66 12.93 6.21C13.67 6.76 14.42 7.17 15.17 7.42C15.91 7.67 16.66 7.67 17.41 7.73C18.15 7.78 18.9 7.58 19.65 7.75C20.34 7.9 20.98 8.44 21.73 8.69A10.37 10.37 0 1 1 1.94 9.11Z"/><path opacity=".58" d="M1.84 14.54C1.91 14.51 1.96 14.49 2.02 14.47C2.82 14.14 3.49 13.49 4.22 12.95C4.96 12.41 5.7 11.63 6.43 11.22C7.17 10.82 7.9 10.79 8.64 10.52C9.38 10.25 10.11 9.76 10.85 9.62C11.58 9.47 12.32 9.49 13.06 9.65C13.79 9.81 14.53 10.3 15.26 10.59C16 10.87 16.74 11.23 17.47 11.36C18.21 11.48 18.94 11.41 19.68 11.33C20.42 11.24 21.07 10.94 21.89 10.83C21.99 10.82 22.09 10.81 22.2 10.8A10.37 10.37 0 0 1 1.84 14.54Z"/><path d="M3.06 17.42C3.56 17.39 4 17.35 4.32 17.29C5.5 17.09 5.78 16.58 6.52 16.34C7.25 16.1 7.98 15.86 8.71 15.85C9.44 15.85 10.18 16.05 10.91 16.31C11.64 16.58 12.37 17.21 13.1 17.45C13.84 17.68 14.57 17.79 15.3 17.72C16.03 17.65 16.76 17.36 17.5 17.03C18.23 16.7 18.96 16.22 19.69 15.76C20.42 15.31 21.07 14.63 21.89 14.32C21.93 14.3 21.97 14.29 22.02 14.27A10.37 10.37 0 0 1 3.06 17.42Z"/><circle cx="14.5" cy="14.59" r="1.92"/></svg>',
  "link-aoty": '<svg class="wide" viewBox="0 0 24 24"><path class="bold" d="M2.598 7.849a.4.4 0 0 0-.182.188c-.034.074-.593 1.852-1.237 3.96L0 15.827l.142.142c.149.154.576.233.718.142.04-.028.194-.45.342-.929l.262-.877h3.009l.25.855c.143.467.297.888.348.923.245.193.81-.023.81-.308 0-.142-2.086-7.026-2.308-7.63-.057-.142-.143-.256-.234-.302-.17-.08-.575-.074-.74.006m1.009 3.539.61 2.062-1.231.017c-.673.006-1.237.006-1.248-.005-.029-.029 1.196-4.143 1.236-4.143.017 0 .302.929.633 2.069m4.826-3.442c-.7.182-1.19.621-1.447 1.288-.103.262-.109.467-.109 2.792s.006 2.53.109 2.792c.342.9 1.15 1.396 2.273 1.396 1.34 0 2.217-.638 2.433-1.767.074-.393.074-4.45 0-4.843-.216-1.145-1.105-1.772-2.473-1.76-.222 0-.575.045-.786.102m1.584.906c.32.165.57.467.678.82.126.433.126 4.274 0 4.707-.228.77-1.054 1.151-1.926.9-.427-.125-.69-.359-.837-.752-.109-.296-.114-.433-.114-2.501 0-2.052.005-2.211.114-2.496.142-.382.364-.593.752-.735.393-.137 1.003-.114 1.333.057m2.57-.912c-.131.148-.125.536.006.655.09.08.256.097 1.082.097h.98v7.288l.126.086c.216.153.666.096.797-.103.023-.034.046-1.687.046-3.67v-3.6h.991c.963 0 .998-.006 1.083-.126a.6.6 0 0 0 .091-.302.6.6 0 0 0-.091-.302l-.085-.125h-2.468c-2.319 0-2.473.005-2.558.102m5.829-.028a.7.7 0 0 0-.222.216c-.08.143-.04.222 1.15 2.45l1.237 2.302v1.51c0 .832.023 1.539.046 1.573.142.21.627.262.809.08.108-.108.114-.188.114-1.641V12.88l1.225-2.279C23.447 9.348 24 8.288 24 8.248c0-.046-.074-.154-.165-.245-.211-.21-.502-.228-.673-.04-.062.074-.547.974-1.07 2.011-.525 1.032-.975 1.904-.998 1.926-.023.029-.484-.82-1.026-1.88-.54-1.06-1.037-1.983-1.1-2.057-.13-.137-.336-.16-.552-.051"/></svg>',
  "link-discogs": '<svg viewBox="0 0 24 24"><path d="M1.7422 11.982c0-5.6682 4.61-10.2782 10.2758-10.2782 1.8238 0 3.5372.48 5.0251 1.3175l.8135-1.4879C16.1768.588 14.2474.036 12.1908.0024h-.1944C5.4091.0144.072 5.3107 0 11.886v.1152c.0072 3.4389 1.4567 6.5345 3.7748 8.7207l1.1855-1.2814c-1.9798-1.8743-3.218-4.526-3.218-7.4585zM20.362 3.4053l-1.1543 1.2406c1.903 1.867 3.0885 4.4636 3.0885 7.3361 0 5.6658-4.61 10.2758-10.2758 10.2758-1.783 0-3.4605-.456-4.922-1.2575l-.8542 1.5214c1.7086.9384 3.6692 1.4735 5.7546 1.4759C18.6245 23.9976 24 18.6246 24 11.9988c-.0048-3.3717-1.399-6.4146-3.638-8.5935zM1.963 11.982c0 2.8701 1.2119 5.4619 3.146 7.2953l1.1808-1.2767c-1.591-1.5166-2.587-3.6524-2.587-6.0186 0-4.586 3.7293-8.3152 8.3152-8.3152 1.483 0 2.875.3912 4.082 1.0751l.8351-1.5262C15.481 2.395 13.8034 1.927 12.018 1.927 6.4746 1.9246 1.963 6.4362 1.963 11.982zm18.3702 0c0 4.586-3.7293 8.3152-8.3152 8.3152-1.4327 0-2.7837-.3648-3.962-1.0055l-.852 1.5166c1.4303.7823 3.0718 1.2287 4.814 1.2287 5.5434 0 10.055-4.5116 10.055-10.055 0-2.8077-1.1567-5.3467-3.0165-7.1729l-1.183 1.2743c1.519 1.507 2.4597 3.5924 2.4597 5.8986zm-1.9486 0c0 3.5109-2.8558 6.3642-6.3642 6.3642a6.3286 6.3286 0 01-3.0069-.756l-.8471 1.507c1.147.624 2.4597.9768 3.854.9768 4.4636 0 8.0944-3.6308 8.0944-8.0944 0-2.239-.9143-4.2692-2.3902-5.7378l-1.1783 1.267c1.1351 1.152 1.8383 2.731 1.8383 4.4732zm-14.4586 0c0 2.3014.9671 4.382 2.515 5.8578l1.1734-1.2695c-1.207-1.159-1.9606-2.786-1.9606-4.5883 0-3.5108 2.8557-6.3642 6.3642-6.3642 1.1423 0 2.215.3048 3.1437.8352l.8303-1.5167c-1.1759-.6647-2.5317-1.0487-3.974-1.0487-4.4612 0-8.092 3.6308-8.092 8.0944zm12.5292 0c0 2.4502-1.987 4.4372-4.4372 4.4372a4.4192 4.4192 0 01-2.0614-.5088l-.8351 1.4879a6.1135 6.1135 0 002.8965.727c3.3885 0 6.1434-2.7548 6.1434-6.1433 0-1.6774-.6767-3.1989-1.7686-4.3076l-1.1615 1.2503c.7559.7967 1.2239 1.8718 1.2239 3.0573zm-10.5806 0c0 1.7374.7247 3.3069 1.8886 4.4252L8.92 15.1569l.0144.0144c-.8351-.8063-1.3559-1.9366-1.3559-3.1869 0-2.4502 1.9846-4.4372 4.4372-4.4372.8087 0 1.5646.2184 2.2174.5976l.8207-1.4975a6.097 6.097 0 00-3.0381-.8063c-3.3837-.0048-6.141 2.7525-6.141 6.141zm6.681 0c0 .2952-.2424.5351-.5376.5351-.2952 0-.5375-.24-.5375-.5351 0-.2976.24-.5375.5375-.5375.2952 0 .5375.24.5375.5375zm-3.9405 0c0-1.879 1.5239-3.4029 3.4005-3.4029 1.879 0 3.4005 1.5215 3.4005 3.4029 0 1.879-1.5239 3.4005-3.4005 3.4005S8.6151 13.861 8.6151 11.982zm.1488 0c.0048 1.7974 1.4567 3.2493 3.2517 3.2517 1.795 0 3.254-1.4567 3.254-3.2517-.0023-1.7974-1.4566-3.2517-3.254-3.254-1.795 0-3.2517 1.4566-3.2517 3.254Z"/></svg>',
  discogs: '<svg class="brand-logo" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M10 1a9 9 0 1 1 0 18 9 9 0 0 1 0-18zm0 3.2a5.8 5.8 0 1 0 0 11.6 5.8 5.8 0 0 0 0-11.6zm0 4.3a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3z"/><path d="M10 6.4a3.6 3.6 0 0 0-3.6 3.6" fill="none" stroke="currentColor" stroke-width=".9" opacity=".55"/></svg>',
  people: '<svg viewBox="0 0 20 20"><circle cx="7.5" cy="7" r="2.7"/><path d="M2.5 16a5 5 0 0 1 10 0"/><path d="M12.6 4.6a2.7 2.7 0 0 1 0 4.8M14.6 11.6A5 5 0 0 1 17.5 16"/></svg>',
  lock: '<svg viewBox="0 0 20 20"><rect x="4.5" y="9" width="11" height="7.5" rx="1.8"/><path d="M7 9V6.8a3 3 0 0 1 6 0V9"/></svg>',
  volume: '<svg viewBox="0 0 20 20"><path d="M3.5 8v4h3l4 3.5v-11l-4 3.5z"/><path d="M13.5 7.5a3.5 3.5 0 0 1 0 5M15.5 5.5a6.3 6.3 0 0 1 0 9"/></svg>',
  downloaded: '<svg viewBox="0 0 20 20"><path d="M9 4.5V13M5.2 9.2 9 13l3.8-3.8M2.5 12.5v2A1.5 1.5 0 0 0 4 16h10a1.5 1.5 0 0 0 1.5-1.5v-2"/><circle cx="15.2" cy="4.8" r="4.1" fill="currentColor" stroke="none"/><path class="tick" d="m13.3 4.9 1.4 1.4 2.4-2.7"/></svg>',
  download: '<svg viewBox="0 0 20 20"><path d="M10 3.5V13M6 9l4 4 4-4M3.5 12.5v2A1.5 1.5 0 0 0 5 16h10a1.5 1.5 0 0 0 1.5-1.5v-2"/></svg>',
  upload: '<svg viewBox="0 0 20 20"><path d="M10 13V3.5M6 7.5l4-4 4 4M3.5 12.5v2A1.5 1.5 0 0 0 5 16h10a1.5 1.5 0 0 0 1.5-1.5v-2"/></svg>',
  globe: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M3 10h14M10 3c2.4 2 3.4 4.300 3.400 7s-1 5-3.400 7c-2.400-2-3.400-4.300-3.400-7s1-5 3.400-7z"/></svg>',
  tag: '<svg viewBox="0 0 20 20"><path d="M3.5 4.5v4.8l7.2 7.2a1.4 1.4 0 0 0 2 0l3.8-3.8a1.4 1.4 0 0 0 0-2L9.3 3.5H4.5a1 1 0 0 0-1 1Z"/><circle cx="6.8" cy="6.8" r="1.1"/></svg>',
  info: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v5M10 6.2v.1"/></svg>',
  trash: '<svg viewBox="0 0 20 20"><path d="M3.5 5.5h13M8 5.5V4h4v1.5M5.5 5.5l.8 10.5h7.4l.8-10.5M8.5 8.5v5M11.5 8.5v5"/></svg>',
  move: '<svg viewBox="0 0 20 20"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h3.6l1.8 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5z"/><path d="M8 11h5m-2-2 2 2-2 2"/></svg>',
  folder: '<svg viewBox="0 0 20 20"><path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h3.6l1.8 2H16a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  close: '<svg viewBox="0 0 20 20"><path d="m5 5 10 10M15 5 5 15"/></svg>',
  clear: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="m7.5 7.5 5 5m0-5-5 5"/></svg>',
  sun: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="3.5"/><path d="M10 2v2m0 12v2M2 10h2m12 0h2M4.3 4.3l1.4 1.4m8.6 8.6 1.4 1.4M4.3 15.7l1.4-1.4m8.6-8.6 1.4-1.4"/></svg>',
  moon: '<svg viewBox="0 0 20 20"><path d="M16 12.5A6.5 6.5 0 0 1 7.5 4a6.5 6.5 0 1 0 8.5 8.5z"/></svg>',
  auto: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="M10 3a7 7 0 0 1 0 14z" fill="currentColor" stroke="none"/></svg>',
  plus: '<svg viewBox="0 0 20 20"><path d="M10 4v12M4 10h12"/></svg>',
  grip: '<svg viewBox="0 0 20 20"><path d="M4.5 7h11M4.5 10h11M4.5 13h11"/></svg>',
  star: '<svg viewBox="0 0 20 20"><path d="m10 2.8 2.2 4.6 5 .7-3.6 3.5.9 5L10 14.2l-4.5 2.4.9-5L2.8 8.1l5-.7z" stroke-linejoin="round"/></svg>',
  heart: '<svg viewBox="0 0 20 20"><path d="M10 16.5s-6.5-3.9-6.5-8.6A3.6 3.6 0 0 1 10 6a3.6 3.6 0 0 1 6.5 1.9c0 4.7-6.5 8.6-6.5 8.6z"/></svg>',
  pencil: '<svg viewBox="0 0 20 20"><path d="m13.2 3.8 3 3-8.9 8.9-3.8.8.8-3.8z"/><path d="m11.4 5.6 3 3"/></svg>',
  compare: '<svg viewBox="0 0 20 20"><rect x="2.8" y="4" width="6" height="12" rx="1.5"/><rect x="11.2" y="4" width="6" height="12" rx="1.5"/><path d="M5 8h1.6M5 11h1.6M13.4 8h1.6M13.4 11h1.6"/></svg>',
  copy: '<svg viewBox="0 0 20 20"><rect x="7" y="7" width="9.5" height="9.5" rx="2"/><path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5h-6A1.5 1.5 0 0 0 4 5v6A1.5 1.5 0 0 0 5.5 12.5H7"/></svg>',
  chevron: '<svg viewBox="0 0 20 20"><path d="m8 5 5 5-5 5"/></svg>',
  rows: '<svg viewBox="0 0 20 20"><path d="M4 5.5h12M4 10h12M4 14.5h12"/></svg>',
  grid: '<svg viewBox="0 0 20 20"><rect x="3.5" y="3.5" width="5" height="5" rx="1"/><rect x="11.5" y="3.5" width="5" height="5" rx="1"/><rect x="3.5" y="11.5" width="5" height="5" rx="1"/><rect x="11.5" y="11.5" width="5" height="5" rx="1"/></svg>',
  note: '<svg viewBox="0 0 20 20"><path d="M8 15.5V5l8-1.5v10"/><circle cx="6" cy="15.5" r="2"/><circle cx="14" cy="13.5" r="2"/></svg>',
  search: '<svg viewBox="0 0 20 20"><circle cx="8.5" cy="8.5" r="5.5"/><path d="m13 13 4 4"/></svg>',
  check: '<svg viewBox="0 0 20 20"><path d="m5 10.5 3.2 3.2L15 7"/></svg>',
  alert: '<svg viewBox="0 0 20 20"><path d="M10 5v6.5M10 15v.01"/></svg>',
  user: '<svg viewBox="0 0 20 20"><circle cx="10" cy="7" r="3.2"/><path d="M3.8 16.5a6.2 6.2 0 0 1 12.4 0"/></svg>',
  history: '<svg viewBox="0 0 20 20"><path d="M3.4 8.2A7 7 0 1 1 3 10.5"/><path d="M3 4.2v4.2h4.2"/><path d="M10 6.4V10l2.6 1.6"/></svg>',
  undo: '<svg viewBox="0 0 20 20"><path d="M7.5 5 4 8.5 7.5 12"/><path d="M4.5 8.5h7a4.5 4.5 0 0 1 0 9H9"/></svg>',
  refresh: '<svg viewBox="0 0 20 20"><path d="M16 10a6 6 0 1 1-1.76-4.24"/><path d="M16.2 3.2v3.6h-3.6"/></svg>',
  sparkle: '<svg viewBox="0 0 20 20"><path d="M10 0C10.7 6.2 13.8 9.3 20 10 13.8 10.7 10.7 13.8 10 20 9.3 13.8 6.2 10.7 0 10 6.2 9.3 9.3 6.2 10 0z"/></svg>', // smart shuffle's, filled
  spark: '<svg viewBox="0 0 20 20"><path d="M10 3.5 11.4 8.6 16.5 10l-5.1 1.4L10 16.5l-1.4-5.1L3.5 10l5.1-1.4z"/></svg>',
  // A disc (drawn for Codetta): rim, label ring, spindle hole and two shine arcs.
  inbox: '<svg viewBox="0 0 20 20"><path d="M3.5 11.5 5.6 5a1.5 1.5 0 0 1 1.4-1h6a1.5 1.5 0 0 1 1.4 1l2.1 6.5v3A1.5 1.5 0 0 1 15 16H5a1.5 1.5 0 0 1-1.5-1.5z"/><path d="M3.5 11.5h3.5l1 2h4l1-2h3.5"/></svg>',
  disc: '<svg class="disc-icon" viewBox="0 0 20 20"><circle cx="10" cy="10" r="7.5"/><circle cx="10" cy="10" r="2.6"/><circle cx="10" cy="10" r=".6" fill="currentColor" stroke="none"/><path d="M5.4 8.05A5 5 0 0 1 7.97 5.43"/><path d="M14.6 11.95a5 5 0 0 1-2.57 2.62"/></svg>',
  play: '<svg viewBox="0 0 20 20"><path d="M7 5.2v9.6a.6.6 0 0 0 .9.5l7.6-4.8a.6.6 0 0 0 0-1L7.9 4.7a.6.6 0 0 0-.9.5z" fill="currentColor" stroke="none"/></svg>',
  stop: '<svg viewBox="0 0 20 20"><rect x="5.5" y="5.5" width="9" height="9" rx="1.5" fill="currentColor" stroke="none"/></svg>',
  pause: '<svg viewBox="0 0 20 20"><rect x="5.5" y="4.5" width="3" height="11" rx="1" fill="currentColor" stroke="none"/><rect x="11.5" y="4.5" width="3" height="11" rx="1" fill="currentColor" stroke="none"/></svg>',
  // MusicBrainz's two-tone mark (drawn here: the page loads nothing from other sites).
  musicbrainz: '<svg class="mb-logo" viewBox="0 0 32 32"><path class="mb-l" d="M15.3 3.2 5.5 8.8v14.4l9.8 5.6z"/><path class="mb-r" d="M16.7 3.2l9.8 5.6v14.4l-9.8 5.6z"/><path class="mb-cut" d="M11.5 11.2c-1.8 0-3.2 1.4-3.2 3.2 0 1.2.7 2.3 1.7 2.8-.2.5-.3 1-.3 1.6 0 2.1 1.7 3.8 3.8 3.8h1.8V11.2z"/><path class="mb-cut" d="M20.5 11.2c1.8 0 3.2 1.4 3.2 3.2 0 1.2-.7 2.3-1.7 2.8.2.5.3 1 .3 1.6 0 2.1-1.7 3.8-3.8 3.8h-1.8V11.2z"/></svg>',
  deezer: '<svg class="brand-logo" viewBox="0 0 20 20"><ellipse cx="1.40" cy="9.20" rx="1.05" ry="2.20"/><ellipse cx="3.55" cy="8.30" rx="1.2" ry="4.70"/><ellipse cx="5.70" cy="8.20" rx="1.2" ry="6.60"/><ellipse cx="7.85" cy="9.80" rx="1.2" ry="6.90"/><ellipse cx="10.00" cy="12.00" rx="1.2" ry="6.60"/><ellipse cx="12.15" cy="9.80" rx="1.2" ry="6.90"/><ellipse cx="14.30" cy="8.20" rx="1.2" ry="6.60"/><ellipse cx="16.45" cy="8.30" rx="1.2" ry="4.70"/><ellipse cx="18.60" cy="9.20" rx="1.05" ry="2.20"/></svg>',
  itunes: '<svg class="brand-logo" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M10 1a9 9 0 1 1 0 18 9 9 0 0 1 0-18zm3.6 3.6-6 1.3c-.3.1-.5.3-.5.6v6.3a2.3 2.3 0 1 0 1.3 2.1V8.6l4.6-1v3.8a2.3 2.3 0 1 0 1.3 2.1V5.2c0-.4-.3-.7-.7-.6z"/></svg>',
  bandcamp: '<svg class="brand-logo" role="img" viewBox="0 0 24 24"><title>Bandcamp</title><path d="M0 18.75l7.437-13.5H24l-7.438 13.5H0z"/></svg>',
  slskd: '<svg class="sk-logo" viewBox="0 0 20 20"><path class="sk-vane" d="M18 2c-6.2.3-10.6 3.8-11.7 9.6l3-.7-1.7 2c3.5.4 6.3-1.2 7.6-4l-2.3.3 2.8-2C16.6 5.5 17.3 3.8 18 2z"/><path class="sk-quill" d="M14.5 5.5 3 17.5"/></svg>',
  gear: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="2.6"/><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M4.7 15.3l1.4-1.4M13.9 6.1l1.4-1.4"/><circle cx="10" cy="10" r="5.2"/></svg>',
  code: '<svg viewBox="0 0 20 20"><path d="M7 6 3 10l4 4M13 6l4 4-4 4"/></svg>',
  bell: '<svg viewBox="0 0 20 20"><path d="M5.5 12.1V7.6a4.5 4.5 0 0 1 9 0v4.5l1.5 2h-12z"/><path d="M8.5 16.1a1.6 1.6 0 0 0 3 0"/></svg>',
  // Drawn for Codetta: a sheet of paper with a pencil (Tag Presets), a stack of layers (Organize),
  // a ticked circle (Select) and two of them (Select all).
  preset: '<svg viewBox="0 0 20 20"><path d="M10 17.5H5.5a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1h6l3 3v3.5"/><path d="M11.5 2.5v3h3"/><path d="M7.5 8.5h4.5M7.5 11.5h3"/><path d="m15.6 10.6 1.8 1.8-5.2 5.2-2.4.6.6-2.4z"/></svg>',
  layers: '<svg viewBox="0 0 20 20"><path d="M10 3 2.5 6.8 10 10.6l7.5-3.8z"/><path d="m2.5 10.2 7.5 3.8 7.5-3.8"/><path d="m2.5 13.6 7.5 3.8 7.5-3.8"/></svg>',
  blank: '<svg viewBox="0 0 20 20"></svg>', // keeps a menu's labels in line
  select: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7"/><path d="m7 10.2 2.1 2.1L13.2 8"/></svg>',
  selectall: '<svg viewBox="0 0 20 20"><circle cx="8" cy="10" r="5.5"/><path d="M12.6 4.9a5.5 5.5 0 0 1 0 10.2"/><path d="m5.8 10 1.6 1.6 3-3.2"/></svg>',
  next: '<svg viewBox="0 0 20 20"><path d="M4.5 5.2v9.6a.6.6 0 0 0 .9.5l6.8-4.8a.6.6 0 0 0 0-1L5.4 4.7a.6.6 0 0 0-.9.5z" fill="currentColor" stroke="none"/><rect x="13.5" y="4.5" width="2.2" height="11" rx=".9" fill="currentColor" stroke="none"/></svg>',
  prev: '<svg viewBox="0 0 20 20"><path d="M15.5 5.2v9.6a.6.6 0 0 1-.9.5l-6.8-4.8a.6.6 0 0 1 0-1l6.8-4.8a.6.6 0 0 1 .9.5z" fill="currentColor" stroke="none"/><rect x="4.3" y="4.5" width="2.2" height="11" rx=".9" fill="currentColor" stroke="none"/></svg>',
  autoplay: '<svg viewBox="0 0 20 20"><path d="M5.6 13.2c-1.8 0-3.1-1.4-3.1-3.2s1.3-3.2 3.1-3.2c3.1 0 5.7 6.4 8.8 6.4 1.8 0 3.1-1.4 3.1-3.2s-1.3-3.2-3.1-3.2c-3.1 0-5.7 6.4-8.8 6.4z"/></svg>',
  shuffle: '<svg viewBox="0 0 20 20"><path d="M3 6h2.4c2.6 0 3.6 1.6 4.6 4s2 4 4.6 4H17"/><path d="M3 14h2.4c1.2 0 2-.4 2.7-1.1M11.9 7.1c.7-.7 1.5-1.1 2.7-1.1H17"/><path d="m15 4 2 2-2 2M15 12l2 2-2 2"/></svg>',
  lyrics: '<svg viewBox="0 0 20 20"><path d="M3.5 5h11M3.5 8.5h11M3.5 12h6"/><circle cx="13" cy="15" r="1.8"/><path d="M14.8 15V10l2.4.8"/></svg>',
  queue: '<svg viewBox="0 0 20 20"><path d="M7.5 5.5h9M7.5 10h9M7.5 14.5h9"/><circle cx="3.9" cy="5.5" r="1.1" fill="currentColor" stroke="none"/><circle cx="3.9" cy="10" r="1.1" fill="currentColor" stroke="none"/><circle cx="3.9" cy="14.5" r="1.1" fill="currentColor" stroke="none"/></svg>',
  home: '<svg viewBox="0 0 20 20"><path d="M3.5 9.2 10 3.6l6.5 5.6v6.3A1.5 1.5 0 0 1 15 17h-2.6v-4.6H7.6V17H5a1.5 1.5 0 0 1-1.5-1.5z"/></svg>',
  // Songs on the phone: two shelves. The solid one's dots are holes, so it sits on any colour.
  cloud: '<svg viewBox="0 0 20 20"><path d="M5.8 15.3a3.6 3.6 0 0 1-.5-7.200A4.900 4.900 0 0 1 14.700 9.000a3.200 3.200 0 0 1-.3 6.300z"/></svg>',
  shelf: '<svg viewBox="0 0 20 20"><rect x="2.8" y="3.4" width="14.4" height="5.6" rx="2.2"/><rect x="2.8" y="11" width="14.4" height="5.6" rx="2.2"/><circle cx="13.6" cy="6.2" r="1.15" fill="currentColor" stroke="none"/><circle cx="13.6" cy="13.8" r="1.15" fill="currentColor" stroke="none"/></svg>',
  shelfFull: '<svg viewBox="0 0 20 20"><path fill="currentColor" stroke="none" fill-rule="evenodd" d="M5 2.55h10a3.05 3.05 0 0 1 3.05 3.05v1.2A3.05 3.05 0 0 1 15 9.85H5A3.05 3.05 0 0 1 1.95 6.8V5.6A3.05 3.05 0 0 1 5 2.55zM13.6 4.9a1.3 1.3 0 1 0 0 2.6 1.3 1.3 0 0 0 0-2.6zM5 10.15h10a3.05 3.05 0 0 1 3.05 3.05v1.2A3.05 3.05 0 0 1 15 17.45H5A3.05 3.05 0 0 1 1.95 14.4v-1.2A3.05 3.05 0 0 1 5 10.15zM13.6 12.5a1.3 1.3 0 1 0 0 2.6 1.3 1.3 0 0 0 0-2.6z"/></svg>',
  wifi: '<svg viewBox="0 0 20 20"><path d="M2.5 8a11 11 0 0 1 15 0M5.2 10.9a7 7 0 0 1 9.6 0M7.9 13.7a3.2 3.2 0 0 1 4.2 0"/><circle cx="10" cy="16" r="1" fill="currentColor" stroke="none"/></svg>',
  replace: '<svg viewBox="0 0 20 20"><circle cx="7.5" cy="7.5" r="4"/><path d="m10.5 10.5 2.5 2.5"/><path d="M12 4.5h5M14.5 2l2.5 2.5-2.5 2.5"/><path d="M9 16.5h8M11.5 14l-2.5 2.5 2.5 2.5"/></svg>',
  rename: '<svg viewBox="0 0 20 20"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h3l1.5 1.5H15A1.5 1.5 0 0 1 16.5 8v1.5"/><path d="M3 6.5v8A1.5 1.5 0 0 0 4.5 16H9"/><path d="m15.4 10.6 1.9 1.9-5 5-2.5.6.6-2.5z"/></svg>',
  wand: '<svg viewBox="0 0 20 20"><path d="m3.5 16.5 9-9"/><path d="m11 6 1.5-1.5 3 3L14 9z"/><path d="M15 2.5v2M16 3.5h-2M5.5 3v2.4M6.7 4.2H4.3M17 11v2M18 12h-2"/></svg>',
  more: '<svg viewBox="0 0 20 20"><circle cx="5" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="10" cy="10" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="10" r="1.3" fill="currentColor" stroke="none"/></svg>',
  hash: '<svg viewBox="0 0 20 20"><path d="M8 3.5 6.5 16.5M13.5 3.5 12 16.5M4 7.5h12.5M3.5 12.5H16"/></svg>',
  plays: '<svg viewBox="0 0 20 20"><path d="M3 5h10M3 9.5h10M3 14h5"/><path d="M11.5 12.2v5.1l4.3-2.55z" fill="currentColor"/></svg>',
  swap: '<svg viewBox="0 0 20 20"><path d="M6.5 16V4M3.5 7l3-3 3 3"/><path d="M13.5 4v12M10.5 13l3 3 3-3"/></svg>',
  chart: '<svg viewBox="0 0 20 20"><path d="M4.5 16v-5M10 16V4M15.5 16V8"/></svg>',
  pulse: '<svg viewBox="0 0 20 20"><path d="M2.5 10.5h3.5l2-5 3.5 9 2-4.5h4"/></svg>',
  signaloff: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="1.3"/><path d="M6.7 6.7a4.7 4.7 0 0 0-.6 5.8M13.3 13.3a4.7 4.7 0 0 0 .7-5.7M4.2 4.2a8.2 8.2 0 0 0-.4 11.1M15.8 15.8a8.2 8.2 0 0 0 .6-11M15.2 2.2 4.6 17.8"/></svg>',
  paste: '<svg viewBox="0 0 20 20"><rect x="4.5" y="4" width="11" height="13" rx="2"/><path d="M8 4V3h4v1"/><path d="M7.5 9h5M7.5 12h3"/></svg>',
  link: '<svg viewBox="0 0 20 20"><path d="M8.5 11.5a3.2 3.2 0 0 0 4.6 0l2.6-2.6a3.2 3.2 0 0 0-4.6-4.6l-1 1"/><path d="M11.5 8.5a3.2 3.2 0 0 0-4.6 0l-2.6 2.6a3.2 3.2 0 0 0 4.6 4.6l1-1"/></svg>',
  listen: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="7.5"/><path d="M7 8.5v3M10 6.5v7M13 8.5v3"/></svg>',
};

const iconCache = new Map(); // each icon is parsed once, then cloned (a big folder draws thousands)

export function icon(name) {
  let svg = iconCache.get(name);
  if (!svg) {
    const t = document.createElement("template");
    t.innerHTML = ICONS[name].trim();
    svg = t.content.firstChild;
    svg.setAttribute("aria-hidden", "true");
    iconCache.set(name, svg);
  }
  return svg.cloneNode(true);
}

/** Draw a long list without freezing the page: the first screenful at once, the rest a few
 *  milliseconds at a time between frames. A newer draw of the same list cancels the old one.
 *  With ``group``, the rows after the first screenful go into boxes of that many (".row-group"), so
 *  scrolling thousands of songs asks the browser about a few dozen boxes, not every single row. */
export function drawInBatches(container, items, build, { head = [], first = 120, group = 0, done = null } = {}) {
  const gen = (container.drawGen = (container.drawGen || 0) + 1);
  container.replaceChildren(...head, ...items.slice(0, first).map(build));
  let i = first;
  if (i >= items.length) { done?.(); return; }
  const step = () => {
    if (container.drawGen !== gen) return; // the list was redrawn meanwhile
    const frag = document.createDocumentFragment();
    const until = performance.now() + 24;
    do {
      const some = items.slice(i, i + (group || 25));
      i += some.length;
      if (group) {
        const box = h("div", { class: "row-group", role: "rowgroup" }, some.map(build));
        box.style.setProperty("--n", some.length); // its height before it's drawn, for the scrollbar
        frag.append(box);
      } else frag.append(...some.map(build));
    } while (i < items.length && performance.now() < until);
    container.append(frag);
    // ``done`` once, at the end: it looks over every row drawn (the playing one, the selection), so
    // after every batch it was a pass over the whole list each time: 5,000 songs took a minute on a phone.
    if (i < items.length) setTimeout(step, 0);
    else done?.();
  };
  setTimeout(step, 0);
}

// iPhone Safari only shows :active (the pressed look) on a tap when the page listens for touches.
document.addEventListener("touchstart", () => {}, { passive: true });

// ---- Rows that scroll sideways -------------------------------------------------------------------------

const GLIDE = 95; // ms: how quickly a row catches up with where it's going (smaller: snappier)
const COAST = 260; // ms of a drag's speed it keeps when you let go

/** Moves a row smoothly: ``to(x)`` heads for ``x`` from wherever it is now, and may be called again on the way. */
function glider(el) {
  let at = 0, goal = 0, last = 0, frame = 0;
  const rtl = getComputedStyle(el).direction === "rtl"; // there, a row starts at 0 and goes below it
  const room = () => el.scrollWidth - el.clientWidth;
  const clamp = (x) => (rtl ? Math.max(-room(), Math.min(0, x)) : Math.min(room(), Math.max(0, x)));
  const stop = () => { cancelAnimationFrame(frame); frame = 0; el.classList.remove("gliding"); };
  const step = (now) => {
    const dt = Math.min(64, Math.max(0, now - last));
    last = now;
    at += (goal - at) * (1 - Math.exp(-dt / GLIDE));
    if (Math.abs(goal - at) < 0.5) { el.scrollLeft = goal; stop(); return; }
    el.scrollLeft = at;
    frame = requestAnimationFrame(step);
  };
  return {
    stop,
    get moving() { return frame !== 0; },
    get goal() { return frame ? goal : el.scrollLeft; },
    /** Can it go further by ``by``? */
    more(by) { return Math.abs(clamp(this.goal + by) - this.goal) >= 1; },
    /** A wheel turned down goes on through the row, whichever way it reads. */
    onward: (by) => (rtl ? -by : by),
    to(x) {
      goal = clamp(x);
      if (reducedMotion()) { stop(); el.scrollLeft = goal; return; }
      if (frame) return;
      el.classList.add("gliding"); // no snapping while it moves (app.css)
      at = el.scrollLeft;
      last = performance.now();
      frame = requestAnimationFrame(step);
    },
  };
}

/** A row that scrolls sideways (tags, shelves, similar artists) works the same everywhere: a finger
 *  swipes it (the browser's own scrolling), and with a mouse you drag it, or turn the wheel; both glide.
 *  A drag doesn't count as a click on what it started on; a plain click still does. Returns ``el``. */
export function dragScroll(el) {
  let start = null, moved = false, speed = 0;
  const glide = glider(el);
  el.classList.add("side-row");
  // Which sides have more to scroll to (a row of tags fades out there, app.css).
  const edges = () => {
    const at = Math.abs(el.scrollLeft), room = el.scrollWidth - el.clientWidth;
    el.classList.toggle("more-before", at > 2);
    el.classList.toggle("more-after", at < room - 2);
  };
  el.addEventListener("scroll", edges, { passive: true });
  new ResizeObserver(edges).observe(el); // measured once it's on the page, and whenever it resizes
  el.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse") { glide.stop(); return; } // a finger takes over
    if (e.button !== 0 || el.scrollWidth <= el.clientWidth) return;
    glide.stop();
    start = { x: e.clientX, left: el.scrollLeft, id: e.pointerId, lastX: e.clientX, lastT: e.timeStamp };
    moved = false;
    speed = 0;
  });
  el.addEventListener("pointermove", (e) => {
    if (!start || e.pointerId !== start.id) return;
    const dx = e.clientX - start.x;
    if (!moved && Math.abs(dx) < 6) return; // a click wobbles a little: not a drag yet
    if (!moved) { moved = true; el.setPointerCapture(e.pointerId); el.classList.add("dragging"); }
    const dt = e.timeStamp - start.lastT;
    if (dt > 0) speed = speed * 0.4 + ((e.clientX - start.lastX) / dt) * 0.6;
    start.lastX = e.clientX;
    start.lastT = e.timeStamp;
    el.scrollLeft = start.left - dx;
  });
  const end = (e) => {
    if (!start || e.pointerId !== start.id) return;
    const still = e.timeStamp - start.lastT > 80; // held in place before letting go
    start = null;
    if (moved) glide.to(el.scrollLeft - (still ? 0 : speed * COAST)); // carries on a little
    el.classList.remove("dragging");
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
  el.wasDragged = () => moved;
  // The click that ends a drag isn't one: the chip or card it started on doesn't open.
  el.addEventListener("click", (e) => { if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; } }, true);
  el.addEventListener("dragstart", (e) => { if (start) e.preventDefault(); }); // links and pictures don't get picked up
  // A mouse wheel turns up and down: over a row with more to the side, it goes sideways.
  el.addEventListener("wheel", (e) => {
    if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY) || el.scrollWidth <= el.clientWidth) { if (e.deltaX) glide.stop(); return; }
    const by = glide.onward(e.deltaY * (e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? el.clientWidth : 1)); // Firefox may count in lines
    const more = glide.more(by);
    if (!more && !glide.moving) return; // at either end, the page scrolls on as usual
    e.preventDefault();
    if (more) glide.to(glide.goal + by);
  }, { passive: false });
  return el;
}
