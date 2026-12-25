// Your preferences, the same in every browser you sign in on: Safari, Codetta on the Home Screen
// (an iPhone gives it storage of its own), a computer. The page keeps reading its own copy
// (localStorage); this fills it from your account before the page starts, sends every change you
// make, and looks again when you come back to the app. Server side: core/prefs.py.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

// The same names as core/prefs.py SYNCED. Where you left off on a device (volume, the queue) isn't here.
export const SYNCED = new Set([
  "codetta-theme", "codetta-lang", "codetta-folder-view", "codetta-layout", "codetta-yours-menu",
  "codetta-advanced", "codetta-album-bg", "codetta-mark-heart", "codetta-mark-star", "codetta-mark-badge", "codetta-motion", "codetta-autoplay", "codetta-autoplay-mode",
  "codetta-smart-shuffle", "codetta-quality-badges", "codetta-festive", "codetta-festive-snow", "codetta-festive-bank",
  "codetta-stats-period", "codetta-yours-played",
  "codetta-missing-off", "codetta-missing-show", "codetta-acoustid-notice", "codetta-sort-albums", "codetta-sort-songs",
]);

const pending = new Map(); // name -> value or null, waiting to be sent
let timer = null;
let quiet = false; // while taking the account's values in: those aren't changes to send back
let started = false;
const raw = { set: Storage.prototype.setItem, remove: Storage.prototype.removeItem };

function send() {
  timer = null;
  if (!pending.size) return;
  const prefs = Object.fromEntries(pending);
  pending.clear();
  fetch("/api/account/prefs", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prefs }),
    keepalive: true }).catch(() => { for (const [k, v] of Object.entries(prefs)) if (!pending.has(k)) pending.set(k, v); });
}

function note(key, value) {
  if (quiet || !started || !SYNCED.has(key)) return;
  pending.set(key, value);
  clearTimeout(timer);
  timer = setTimeout(send, 400);
}

// Every module saves its own setting with localStorage; each save of one of these is sent on.
Storage.prototype.setItem = function (key, value) {
  raw.set.call(this, key, value);
  if (this === window.localStorage) note(key, String(value));
};
Storage.prototype.removeItem = function (key) {
  raw.remove.call(this, key);
  if (this === window.localStorage) note(key, null);
};

/** Take the account's preferences in (and send up any this browser has that the account doesn't yet).
 *  Returns the names that changed here. Signed out, or offline: nothing, and the page goes on. */
async function pull() {
  let prefs;
  try {
    const ctl = new AbortController();
    const stop = setTimeout(() => ctl.abort(), 2500);
    const res = await fetch("/api/account/prefs", { signal: ctl.signal, cache: "no-store" });
    clearTimeout(stop);
    if (!res.ok) return [];
    prefs = (await res.json()).prefs || {};
  } catch { return []; }
  const changed = [];
  quiet = true;
  try {
    for (const [key, value] of Object.entries(prefs)) {
      if (!SYNCED.has(key) || localStorage.getItem(key) === value) continue;
      if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
      changed.push(key);
    }
  } catch { /* private mode */ }
  quiet = false;
  // First time on this account (or a name it has never had): this browser's choices go up.
  for (const key of SYNCED) {
    if (key in prefs) continue;
    const mine = localStorage.getItem(key);
    if (mine !== null) pending.set(key, mine);
  }
  if (pending.size) send();
  return changed;
}

function applyEarly(changed) {
  if (changed.includes("codetta-theme")) { // the early script already set the old one
    const t = localStorage.getItem("codetta-theme");
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
    else delete document.documentElement.dataset.theme;
  }
  if (changed.includes("codetta-festive")) {
    if (localStorage.getItem("codetta-festive") === "1") document.documentElement.dataset.festive = "";
    else delete document.documentElement.dataset.festive;
  }
}

/** Just signed in (the page didn't reload): this account's preferences, before the app is drawn. */
export async function prefsAfterSignIn() {
  applyEarly(await pull());
}

/** Before the page starts: the account's preferences, so the first thing drawn already follows them. */
export async function startPrefs() {
  const changed = await pull();
  started = true;
  applyEarly(changed);
  // Back to the app after a while (changed in another browser meanwhile): look again. A change
  // to how things look then shows on the next page you open; language and layout on the next start.
  let away = 0;
  document.addEventListener("visibilitychange", async () => {
    if (document.hidden) { away = Date.now(); if (pending.size) send(); return; }
    if (Date.now() - away < 20_000) return;
    const now = await pull();
    if (now.includes("codetta-theme")) {
      const { applyTheme, getTheme } = await import("./theme.js");
      applyTheme(getTheme());
    }
  });
}
