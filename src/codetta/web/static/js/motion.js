// ---- Animated covers ---------------------------------------------------------------------------------
//
// An album's animated cover (Apple Music's, kept on the server, or cover.mp4 in its folder: see
// core/motioncovers.py) plays over its still cover, muted and looping, and fades in once it's playing,
// so the still is all you see until then. How much moves is a choice in Settings → Listening, kept per
// browser (a computer and a phone want different things):
//   off         nothing moves anywhere, and Apple isn't asked
//   big         the big covers only: the player and the top of an album's page (the first choice)
//   everywhere  the player bar, grids and lists too
//   hover       (a mouse) the big covers, and a small one while the pointer rests on it
//   settle      (a touch screen) the big covers, and the small ones on screen once scrolling stops,
//               still again while you scroll, so scrolling stays smooth
// Reduced motion keeps every cover still. Videos off screen pause, so a grid of them costs nothing
// while it's scrolled away. The server finds Apple's for the whole library by itself, in the background
// (routes/motion.py), so a grid shows them without opening each album first.

import { api } from "./api.js";
import { h, lookingFor } from "./dom.js";

const KEY = "codetta-motion";
const OLD_KEY = "codetta-motion-everywhere"; // before the choices: "on" was Everywhere
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const mouse = matchMedia("(hover: hover) and (pointer: fine)");

export const MOTION_MODES = { off: "Off", big: "Big covers", everywhere: "Everywhere", hover: "On hover", settle: "When scrolling stops" };

/** The choices this device has: hover needs a mouse, "when scrolling stops" a touch screen. */
export const motionModes = () => ["off", "big", "everywhere", mouse.matches ? "hover" : "settle"];

let cachedRawMode;
window.addEventListener("storage", (e) => { if (e.key === KEY || e.key === OLD_KEY || e.key === null) cachedRawMode = undefined; });

export function motionMode() {
  if (cachedRawMode === undefined) {
    cachedRawMode = null;
    try { cachedRawMode = localStorage.getItem(KEY) || (localStorage.getItem(OLD_KEY) === "on" ? "everywhere" : null); } catch { /* private mode */ }
  }
  const m = cachedRawMode;
  if (!(m in MOTION_MODES)) return "big";
  if (m === "hover" || m === "settle") return mouse.matches ? "hover" : "settle"; // the same choice, on this kind of device
  return m;
}

export function setMotionMode(mode) {
  cachedRawMode = mode;
  try { localStorage.setItem(KEY, mode); localStorage.removeItem(OLD_KEY); } catch { /* private mode: until the page closes */ }
  settleVisible.clear();
  activeSmall.clear();
  for (const box of document.querySelectorAll("[data-motion]")) {
    stop(box);
    playing.delete(box);
    animate(box, box.dataset.motion, { main: !!box.dataset.motionMain });
  }
  if (motionMode() === "settle") settleSoon();
}

// What the server said, per album folder: looked for ("fetch", the big covers ask Apple if need be)
// and not (the small ones only show what's already kept). One question per album per visit.
const known = new Map();
const settled = new Map(); // folder -> the latest answer, for menus (built without waiting)
const folderOf = (path) => path.slice(0, path.lastIndexOf("/") + 1);

function motionFor(path, fetch) {
  const folder = folderOf(path);
  const asked = known.get(`${folder}\x1f1`) || (fetch ? null : known.get(`${folder}\x1f0`));
  if (asked) return asked;
  const p = api("GET", `/api/motion?path=${encodeURIComponent(path)}${fetch ? "&fetch=true" : ""}`)
    .then((m) => { if (m) settled.set(folder, m); return m; }).catch(() => null);
  known.set(`${folder}\x1f${fetch ? 1 : 0}`, p);
  return p;
}

/** After removing or bringing back Apple's for an album: ask again. */
export function forgetMotion(path) {
  const folder = folderOf(path);
  settled.delete(folder);
  known.delete(`${folder}\x1f0`);
  known.delete(`${folder}\x1f1`);
}

/** What's known so far about this song's album's animated cover ({src, source, removed}), or null. */
export const motionKnown = (path) => settled.get(folderOf(path)) || null;

/** Take Apple's animated cover away from this song's album (a wrong match), or bring it back. */
export async function setAppleMotion(path, on) {
  const m = await api(on ? "PUT" : "DELETE", `/api/motion?path=${encodeURIComponent(path)}`);
  forgetMotion(path);
  settled.set(folderOf(path), m);
  for (const box of document.querySelectorAll("[data-motion]")) {
    if (folderOf(box.dataset.motion) !== folderOf(path)) continue;
    stop(box);
    playing.delete(box);
    animate(box, box.dataset.motion, { main: !!box.dataset.motionMain });
  }
  return m;
}

const seen = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (e.isIntersecting && !document.hidden && !e.target.dataset.still) e.target.play().catch(() => {});
    else e.target.pause();
  }
}, { threshold: 0.1 }) : null;

// Defer /api/motion requests and <video> creation for off-screen small tiles in "everywhere" mode.
const boxSeen = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    const box = e.target;
    boxSeen.unobserve(box);
    if (!box.isConnected || reduced.matches || motionMode() !== "everywhere") continue;
    if (box.dataset.motion) wake(box, box.dataset.motion, false);
  }
}, { rootMargin: "200px 0px" }) : null;

// Track on-screen small tiles in "settle" mode without calling getBoundingClientRect() on every box.
const settleVisible = new Set();
const activeSmall = new Set();
const settleSeen = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) {
    const box = e.target;
    if (!box.isConnected) { settleSeen.unobserve(box); settleVisible.delete(box); activeSmall.delete(box); continue; }
    if (e.isIntersecting) settleVisible.add(box);
    else { settleVisible.delete(box); if (activeSmall.has(box)) still(box); }
  }
}, { threshold: 0.05 }) : null;

document.addEventListener("visibilitychange", () => { // a hidden tab plays nothing
  for (const v of document.querySelectorAll("video.motion")) {
    if (document.hidden) v.pause();
    else if (!seen && !v.dataset.still) v.play().catch(() => {});
  }
  if (!document.hidden && seen) for (const v of document.querySelectorAll("video.motion")) { seen.unobserve(v); seen.observe(v); }
});

function stop(box) {
  boxSeen?.unobserve(box);
  settleSeen?.unobserve(box);
  settleVisible.delete(box);
  activeSmall.delete(box);
  for (const v of box.querySelectorAll(":scope > video.motion")) { seen?.unobserve(v); v.removeAttribute("src"); v.load(); v.remove(); }
  box.classList.remove("has-motion");
}

// The player's cover is drawn again for every song: the same album's video carries on instead of starting over.
const playing = new WeakMap(); // box -> its video

/** Play the animated cover of ``path``'s album over the still cover in ``box`` (if it has one, and it may).
 *  ``main``: one of the big covers, which animate unless covers are Off, and may ask Apple for it. */
export function animate(box, path, { main = false } = {}) {
  if (!box || !path) return;
  box.dataset.motion = path;
  if (main) box.dataset.motionMain = "1";
  const mode = motionMode();
  if (reduced.matches || mode === "off" || (!main && mode !== "everywhere")) {
    if (!main && mode === "settle") {
      settleSeen?.observe(box);
      settleSoon(); // a new small cover on screen: it plays once scrolling stops
    }
    return;
  }
  if (!main && boxSeen) { boxSeen.unobserve(box); boxSeen.observe(box); return; }
  wake(box, path, main);
}

/** Start (or carry on) ``box``'s video. */
function wake(box, path, main = false) {
  // A big cover asking Apple for the first time takes seconds: say so on the cover meanwhile.
  // On a cover big enough to read it (the player), else as a line under the album's title.
  const fresh = main && !known.has(`${folderOf(path)}\x1f1`) && !settled.has(folderOf(path));
  let note = null;
  const timer = fresh ? setTimeout(() => {
    if (!box.isConnected) return;
    note = lookingFor("Looking for an animated cover…", 0);
    if (box.clientWidth >= 220) {
      note.classList.add("motion-note");
      box.querySelector(":scope > .motion-note")?.remove();
      box.append(note);
    } else {
      const slot = box.closest(".album-head, .yours-album-head")?.querySelector(".album-extra");
      if (slot) { note.classList.add("motion-line"); slot.append(note); } else note = null;
    }
  }, 700) : 0;
  motionFor(path, main).then((m) => {
    clearTimeout(timer);
    if (note?.isConnected && !m?.src && !m?.removed) { // it was looked for, in sight: say how it went
      note.textContent = "No animated cover for this album on Apple Music";
      note.classList.add("done");
      const shown = note;
      setTimeout(() => shown.remove(), 4000);
    } else note?.remove();
    if (!m?.src || !box.isConnected || box.dataset.motion !== path) return;
    if (!main) activeSmall.add(box);
    let v = [...box.children].find((c) => c.matches?.("video.motion") && c.dataset.src === m.src);
    if (v) { // already here, stilled (hover, scrolling): fade it back in
      delete v.dataset.still;
      if (!v.paused && v.readyState >= 3) v.classList.add("ready");
      else v.play().then(() => v.classList.add("ready")).catch(() => {});
      return;
    }
    v = playing.get(box);
    if (!v || v.dataset.src !== m.src) {
      v = h("video", { class: "motion", "aria-hidden": "true", preload: "auto", disablepictureinpicture: "", disableremoteplayback: "" });
      Object.assign(v, { muted: true, defaultMuted: true, loop: true, playsInline: true });
      v.setAttribute("playsinline", "");
      v.dataset.src = m.src;
      v.addEventListener("playing", () => { if (!v.dataset.still) v.classList.add("ready"); });
      v.addEventListener("error", () => { v.remove(); box.classList.remove("has-motion"); activeSmall.delete(box); }, { once: true });
      v.src = m.src;
      playing.set(box, v);
    }
    delete v.dataset.still;
    box.classList.add("has-motion");
    box.append(v);
    if (seen) { seen.unobserve(v); seen.observe(v); } else v.play().catch(() => {});
  });
}

/** Fade ``box``'s video back to the still cover, then pause it underneath (kept, to wake quickly). */
function still(box) {
  activeSmall.delete(box);
  const v = box.querySelector(":scope > video.motion");
  if (!v) return;
  v.dataset.still = "1";
  v.classList.remove("ready");
  setTimeout(() => { if (v.dataset.still) v.pause(); }, 320);
}

/** For small covers built as an image first: animate its box once the image is in it. */
export function animateLater(img, path) {
  if (path) queueMicrotask(() => { if (img.parentElement) animate(img.parentElement, path); });
  return img;
}

// ---- On hover (a mouse): the small cover under the pointer, after a short rest --------------------------
// The rest means sweeping the pointer across a grid doesn't set every cover off on the way.

const smallBox = (el) => el?.closest?.("[data-motion]:not([data-motion-main])");
let hoverTimer = 0;
document.addEventListener("pointerover", (e) => {
  if (e.pointerType !== "mouse" || reduced.matches || motionMode() !== "hover") return;
  const box = smallBox(e.target);
  if (!box || box.contains(e.relatedTarget)) return;
  clearTimeout(hoverTimer);
  motionFor(box.dataset.motion, false); // ask now, play after the rest
  hoverTimer = setTimeout(() => { if (box.matches(":hover")) wake(box, box.dataset.motion); }, 120);
});
document.addEventListener("pointerout", (e) => {
  if (motionMode() !== "hover") return;
  const box = smallBox(e.target);
  if (!box || box.contains(e.relatedTarget)) return;
  clearTimeout(hoverTimer);
  still(box);
});

// ---- When scrolling stops (a touch screen): the small covers on screen, still again while scrolling ------

const SETTLE = 350; // ms after the last scroll
const AT_ONCE = 12; // at most this many small covers move at a time (a phone's worth)
let settleTimer = 0;
function settleSoon() {
  clearTimeout(settleTimer);
  settleTimer = setTimeout(() => {
    if (motionMode() !== "settle" || reduced.matches || document.hidden) return;
    let n = 0;
    if (settleSeen) {
      for (const box of [...settleVisible]) {
        if (!box.isConnected) { settleVisible.delete(box); activeSmall.delete(box); continue; }
        if (n < AT_ONCE) { n += 1; wake(box, box.dataset.motion); } else still(box);
      }
      return;
    }
    for (const box of document.querySelectorAll("[data-motion]:not([data-motion-main])")) {
      const r = box.getBoundingClientRect();
      const inView = r.width && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
      if (inView && n < AT_ONCE) { n += 1; wake(box, box.dataset.motion); } else still(box);
    }
  }, SETTLE);
}
document.addEventListener("scroll", () => {
  if (motionMode() !== "settle") return;
  for (const box of [...activeSmall]) {
    if (!box.isConnected) { activeSmall.delete(box); settleVisible.delete(box); continue; }
    still(box);
  }
  settleSoon();
}, { capture: true, passive: true });
