// ---- Animated covers ---------------------------------------------------------------------------------
//
// An album's animated cover (Apple Music's, kept on the server, or cover.mp4 in its folder: see
// core/motioncovers.py) plays over its still cover, muted and looping, and fades in once it's playing,
// so the still is all you see until then. The big covers (the player, the top of an album's page) always
// get it; everywhere else (the player bar, grids, lists) only with "Animated covers everywhere" on in
// Settings → Listening, kept per browser and off to start with. Reduced motion keeps every cover still.
// Videos off screen pause, so a grid of them costs nothing while it's scrolled away.

import { api } from "./api.js";
import { h, lookingFor } from "./dom.js";

const KEY = "codetta-motion-everywhere";
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

export function motionEverywhere() {
  try { return localStorage.getItem(KEY) === "on"; } catch { return false; }
}

export function setMotionEverywhere(on) {
  try { localStorage.setItem(KEY, on ? "on" : "off"); } catch { /* private mode: until the page closes */ }
  for (const box of document.querySelectorAll("[data-motion]")) {
    if (box.dataset.motionMain) continue;
    if (on) animate(box, box.dataset.motion);
    else stop(box);
  }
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
    if (e.isIntersecting && !document.hidden) e.target.play().catch(() => {});
    else e.target.pause();
  }
}, { threshold: 0.1 }) : null;

document.addEventListener("visibilitychange", () => { // a hidden tab plays nothing
  for (const v of document.querySelectorAll("video.motion")) {
    if (document.hidden) v.pause();
    else if (!seen) v.play().catch(() => {});
  }
  if (!document.hidden && seen) for (const v of document.querySelectorAll("video.motion")) { seen.unobserve(v); seen.observe(v); }
});

function stop(box) {
  for (const v of box.querySelectorAll(":scope > video.motion")) { seen?.unobserve(v); v.removeAttribute("src"); v.load(); v.remove(); }
  box.classList.remove("has-motion");
}

// The player's cover is drawn again for every song: the same album's video carries on instead of starting over.
const playing = new WeakMap(); // box -> its video

/** Play the animated cover of ``path``'s album over the still cover in ``box`` (if it has one, and it may).
 *  ``main``: one of the big covers, which always animate and may ask Apple for it. */
export function animate(box, path, { main = false } = {}) {
  if (!box || !path) return;
  box.dataset.motion = path;
  if (main) box.dataset.motionMain = "1";
  if (reduced.matches || (!main && !motionEverywhere())) return;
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
    if ([...box.children].some((c) => c.matches?.("video.motion") && c.dataset.src === m.src)) return;
    let v = playing.get(box);
    if (!v || v.dataset.src !== m.src) {
      v = h("video", { class: "motion", "aria-hidden": "true", preload: "auto", disablepictureinpicture: "", disableremoteplayback: "" });
      Object.assign(v, { muted: true, defaultMuted: true, loop: true, playsInline: true });
      v.setAttribute("playsinline", "");
      v.dataset.src = m.src;
      v.addEventListener("playing", () => v.classList.add("ready"), { once: true });
      v.addEventListener("error", () => { v.remove(); box.classList.remove("has-motion"); }, { once: true });
      v.src = m.src;
      playing.set(box, v);
    }
    box.classList.add("has-motion");
    box.append(v);
    if (seen) { seen.unobserve(v); seen.observe(v); } else v.play().catch(() => {});
  });
}

/** For small covers built as an image first: animate its box once the image is in it. */
export function animateLater(img, path) {
  if (!path || reduced.matches || !motionEverywhere()) {
    if (path) queueMicrotask(() => { if (img.parentElement) img.parentElement.dataset.motion = path; });
    return img;
  }
  queueMicrotask(() => { if (img.parentElement) animate(img.parentElement, path); });
  return img;
}
