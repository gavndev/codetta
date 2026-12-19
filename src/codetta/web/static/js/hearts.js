// Hearts: favourite an album (on its page) or a song (on its row, and in the player) with one tap. A tap pops the heart and says "Favourited!" for a
// moment. The same favourites (stars) as Your music → Favourites and your music apps.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, icon } from "./dom.js";
import { api } from "./api.js";
import { toast } from "./state.js";
import { favouritesChanged } from "./yours.js";

// What the server said: kind -> key -> true/false. An album's key is its folder, and only folders that
// are albums (tagged with an album title and album artist) are in there, so others get no heart.
const known = { artist: new Map(), album: new Map(), song: new Map() };
const wanted = { artist: new Set(), album: new Set(), song: new Set() };
const live = { artist: new Map(), album: new Map(), song: new Map() }; // key -> Set<Element>
let asking = null;

const SAY_MS = 1000; // "Favourited!" shows for a moment, then shrinks back into the heart

function trackButton(kind, key, btn) {
  let bag = live[kind].get(key);
  if (!bag) { bag = new Set(); live[kind].set(key, bag); }
  bag.add(btn);
}

function buttons(kind, key) {
  const bag = live[kind].get(key);
  if (!bag) return [];
  const out = [];
  for (const b of bag) {
    if (b.isConnected) out.push(b);
    else bag.delete(b);
  }
  if (!bag.size) live[kind].delete(key);
  return out;
}

function pruneLive() {
  for (const map of Object.values(live)) {
    if (map.size <= 4000) continue;
    for (const [key, bag] of map) {
      for (const b of bag) if (!b.isConnected) bag.delete(b);
      if (!bag.size) map.delete(key);
    }
  }
}

function show(btn, on) {
  btn.setAttribute("aria-pressed", String(on));
  const what = btn.dataset.label;
  btn.setAttribute("aria-label", on ? `Remove ${what} from favourites` : `Add ${what} to favourites`);
  btn.title = on ? "In your favourites (tap to remove)" : "Add to favourites";
  if (btn.dataset.kind === "album") btn.hidden = !known.album.has(btn.dataset.key);
}

function set(kind, key, on) {
  known[kind].set(key, on);
  for (const b of buttons(kind, key)) show(b, on);
}

/** Ask the server about every heart drawn since the last time, in one go. */
function ask(kind, key) {
  if (known[kind].has(key)) return;
  wanted[kind].add(key);
  if (!asking) asking = Promise.resolve().then(flush);
}

async function flush() {
  pruneLive();
  while (wanted.artist.size || wanted.album.size || wanted.song.size) {
    const artists = [...wanted.artist].slice(0, 2000), folders = [...wanted.album].slice(0, 200), songs = [...wanted.song].slice(0, 2000);
    for (const a of artists) wanted.artist.delete(a);
    for (const f of folders) wanted.album.delete(f);
    for (const p of songs) wanted.song.delete(p);
    try {
      const d = await api("POST", "/api/yours/hearts", { artists, folders, songs });
      const onArtist = new Set(d.artists), onSong = new Set(d.songs);
      for (const a of artists) set("artist", a, onArtist.has(a));
      for (const [f, v] of Object.entries(d.albums)) set("album", f, v);
      for (const p of songs) set("song", p, onSong.has(p));
    } catch { break; } // hearts stay empty; a tap still works
  }
  asking = null;
}

/** Seed known song hearts from a response that already told us which ones are starred (e.g. /api/yours). */
export function seedSongs(paths, starred) {
  const on = new Set(starred || []);
  for (const p of paths) {
    wanted.song.delete(p);
    set("song", p, on.has(p));
  }
}

/** Songs favourited another way (Add to… → Favourites): hearts on screen follow. */
export function markSongs(paths, on) {
  for (const p of paths) set("song", p, on);
}

/** Whether a song is a favourite, as far as the page knows (a song with no heart drawn yet: not known, so false). */
export const songHearted = (path) => known.song.get(path) === true;

/** Favourite a song (or take it back out) from a menu: hearts on screen follow, and it says so. */
export async function heartSong(path, on) {
  const before = known.song.get(path);
  set("song", path, on);
  try {
    favouritesChanged(await api("POST", "/api/yours/star", { paths: [path], on }));
    toast(on ? "Added to favourites" : "Removed from favourites", "success");
  } catch (err) {
    if (before === undefined) known.song.delete(path); else set("song", path, before);
    toast(err.message, "error");
  }
}

async function toggle(btn) {
  const { kind, key } = btn.dataset;
  const on = btn.getAttribute("aria-pressed") !== "true";
  set(kind, key, on);
  celebrate(btn, on);
  try {
    const d = kind === "song" ? await api("POST", "/api/yours/star", { paths: [key], on })
      : await api("POST", "/api/yours/favourite", kind === "artist" ? { kind, name: key, on } : { kind, folder: key, on });
    favouritesChanged(d);
  } catch (err) {
    set(kind, key, !on);
    btn.classList.remove("say");
    toast(err.message, "error");
  }
}

/** The pop, and "Favourited!" sliding out of the heart for a moment. */
function celebrate(btn, on) {
  clearTimeout(btn._say);
  btn.classList.remove("pop", "say");
  void btn.offsetWidth; // restart the animation
  btn.classList.add("pop");
  if (!on) return;
  btn.classList.add("say");
  btn._say = setTimeout(() => btn.classList.remove("say"), SAY_MS);
}

/** A heart for an artist (``key``: their name), an album (its folder) or a song (its path).
 * ``label`` names it for screen readers ("Frank Ocean"). An album's heart only shows once the server
 * says the folder is an album. */
export function heartButton(kind, key, label = key, { cls = "" } = {}) {
  const btn = h("button", { class: `heart-btn${cls ? ` ${cls}` : ""}`, type: "button", translate: "yes", dataset: { kind, key, label },
    onclick: (e) => { e.preventDefault(); e.stopPropagation(); toggle(e.currentTarget); } },
  icon("heart"), h("span", { class: "heart-say", "aria-hidden": "true" }, "Favourited!"));
  if (kind === "album") btn.hidden = true;
  trackButton(kind, key, btn);
  show(btn, known[kind].get(key) === true);
  ask(kind, key);
  return btn;
}
