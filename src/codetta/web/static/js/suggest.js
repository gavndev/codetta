// Search as you type: under the search box, the best matches in your library (the artist first,
// then albums, songs, genres, playlists and mixes), and the same best matches at the top of a full
// search. Only ever your own library (server: core/suggest.py, /api/search/suggest).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, icon, playOut, replay, setKids } from "./dom.js";
import { api } from "./api.js";
import { THUMB, els, plural, state } from "./state.js";
import { SEARCH, isSearch, navigate } from "./browse.js";
import { artistAvatar, goTo } from "./artists.js";
import { playAll } from "./player.js";
import { yoursKey } from "./yours.js";

const cache = new Map(); // query -> { at, answer: Promise } (a few, for typing back and forth)
const KEEP_MS = 60_000; // after a minute, ask again: the library may have changed
let asked = 0; // the newest request: an older answer arriving late is dropped

function suggestions(q) {
  const key = q.trim().toLowerCase();
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < KEEP_MS) return hit.answer;
  const answer = api("GET", `/api/search/suggest?q=${encodeURIComponent(q.trim())}`).catch((err) => { cache.delete(key); throw err; });
  cache.delete(key);
  cache.set(key, { at: Date.now(), answer });
  if (cache.size > 40) cache.delete(cache.keys().next().value);
  return answer;
}

const coverUrl = (c) => (c?.path ? `/api/art?path=${encodeURIComponent(c.path)}${c.hash ? `&v=${c.hash}` : ""}&size=${THUMB}` : null);
const songCover = (t) => (t?.art ? coverUrl({ path: t.path, hash: t.art.hash }) : null);

function thumb(url, cls = "") {
  const box = h("span", { class: cls ? "sg-thumb " + cls : "sg-thumb", "aria-hidden": "true" });
  if (url) box.append(h("img", { src: url, alt: "", loading: "lazy", decoding: "async", onerror: (e) => e.currentTarget.remove() }));
  else box.append(icon("note"));
  return box;
}

/** Where each kind of match goes when it's picked. */
function open(e) {
  if (e.kind === "artist") return goTo(e);
  if (e.kind === "album") return navigate(e.tagged ? yoursKey("album", e.id) : e.folder);
  if (e.kind === "genre") return navigate(yoursKey("genre", e.name));
  if (e.kind === "playlist") return navigate(yoursKey("playlist", e.id));
  if (e.kind === "mix") return navigate(yoursKey("mix", e.id));
  if (e.kind === "song" && e.track) return playAll([e.track]);
  return null;
}

/** Leave the search box (and its folder filter) before going somewhere, so the new page isn't filtered. */
function leaveBox() {
  els.filter.value = "";
  if (state.filter) state.filter = "";
  els.filter.blur();
  document.getElementById("search-wrap")?.classList.remove("active");
  hidePanel();
}

const subOf = (e) => ({
  artist: () => [e.albums ? plural(e.albums, "album") : null, plural(e.songs, "song")].filter(Boolean).join(" · "),
  album: () => [e.artist, e.year].filter(Boolean).join(" · "),
  song: () => [e.artist, e.album].filter(Boolean).join(" · "),
  genre: () => plural(e.songs, "song"),
  playlist: () => plural(e.count, "song"),
  mix: () => e.subject || "Mix",
}[e.kind] || (() => ""))();

const KIND = { artist: "Artist", album: "Album", song: "Song", genre: "Genre", playlist: "Playlist", mix: "Mix" };

function picture(e, size) {
  if (e.kind === "artist") return artistAvatar(e, size);
  if (e.kind === "album") return thumb(coverUrl(e.cover));
  if (e.kind === "song") return thumb(songCover(e.track));
  if (e.kind === "mix") return thumb(`/api/mixes/${encodeURIComponent(e.id)}/cover?size=300${e.cover ? `&v=${e.cover}` : ""}`);
  return thumb(null, "sg-icon sg-" + e.kind);
}

// What each cell stands for, so a long press or right-click on one can open that song's or album's menu (files.js).
const cells = new WeakMap();
const cell = (el, e) => { cells.set(el, e); return el; };
/** The match a cell under ``el`` shows, and the cell: ``{ e, cell }``, or null. */
export function suggestCell(el) {
  const found = el.closest?.(".sg-row, .sg-top");
  return found && cells.has(found) ? { e: cells.get(found), cell: found } : null;
}
/** Leave the search box, for a menu item that opens a page. */
export function leaveSearchBox() { leaveBox(); }

function row(e, onPick) {
  return cell(h("button", { class: "sg-row sg-" + e.kind, type: "button", role: "option",
    onpointerdown: (ev) => ev.preventDefault(), // keep the keyboard up until something is picked
    onclick: () => onPick(e) },
  picture(e, 34),
  h("span", { class: "sg-text" },
    h("span", { class: "sg-name", dir: "auto", translate: "no" }, e.name || e.title),
    h("span", { class: "sg-sub", dir: "auto" }, subOf(e))),
  e.kind === "song" ? h("span", { class: "sg-play", "aria-hidden": "true" }, icon("play")) : icon("chevron")), e);
}

function topCard(e, onPick) {
  return cell(h("button", { class: "sg-top sg-" + e.kind, type: "button", role: "option",
    onpointerdown: (ev) => ev.preventDefault(), onclick: () => onPick(e) },
  picture(e, 56),
  h("span", { class: "sg-text" },
    h("span", { class: "sg-name", dir: "auto", translate: "no" }, e.name || e.title),
    h("span", { class: "sg-sub" }, h("b", {}, KIND[e.kind]), subOf(e) ? ` · ${subOf(e)}` : ""))), e);
}

const same = (a, b) => a && b && a.kind === b.kind && (a.kind === "song" ? a.path === b.path : (a.id ?? a.name) === (b.id ?? b.name));

function sections(d, onPick, { top = true } = {}) {
  const out = [];
  if (top && d.top) out.push(h("p", { class: "bang-suggest-head" }, "Top result"), topCard(d.top, onPick));
  const group = (title, list, kind) => {
    const rest = (list || []).map((x) => ({ kind, ...x })).filter((x) => !(top && same(x, d.top)));
    if (rest.length) out.push(h("p", { class: "bang-suggest-head" }, title), ...rest.map((x) => row(x, onPick)));
  };
  group("Artists", d.artists, "artist");
  group("Albums", d.albums, "album");
  group("Songs", d.songs, "song");
  group("Genres", d.genres, "genre");
  group("Playlists", d.playlists, "playlist");
  group("Mixes", d.mixes, "mix");
  return out;
}

// ---- Under the search box ---------------------------------------------------------------------------

const panel = () => document.getElementById("bang-suggest");

export function hideSuggestPanel() { hidePanel(); }

function hidePanel() {
  const box = panel();
  if (box && !box.hidden && !box.classList.contains("closing")) playOut(box, "closing", () => { box.hidden = true; box.classList.remove("live"); });
}

/** Show what the library has for ``q`` under the search box (called as you type, after a short pause). */
export async function showLiveSuggestions(q) {
  const mine = ++asked;
  let d;
  try { d = await suggestions(q); } catch { return; }
  if (mine !== asked || els.filter.value.trim() !== q.trim() || document.activeElement !== els.filter || isSearch()) return;
  const box = panel();
  const pick = (e) => { leaveBox(); open(e); };
  const found = sections(d, pick);
  const all = h("button", { class: "sg-all", type: "button", onpointerdown: (ev) => ev.preventDefault(),
    onclick: () => { const text = els.filter.value.trim(); hidePanel(); navigate(SEARCH + text); } },
  icon("search"), h("span", {}, "See all results for ", h("b", { dir: "auto", translate: "no" }, `“${q.trim()}”`)), h("kbd", {}, "Enter"));
  setKids(box, found.length ? found : h("p", { class: "sg-none" }, "Nothing in your library matches that yet."), all);
  box.classList.add("live");
  if (box.hidden) { box.classList.remove("closing"); box.hidden = false; replay(box, "opening"); }
}

/** Typing changed: forget a pending answer that no longer applies. */
export function cancelLiveSuggestions() { asked++; }

// ---- At the top of a full search --------------------------------------------------------------------

/** The best matches above a search's songs: the top result and a few artists and albums. */
export function bestMatches(q) {
  const box = h("div", { class: "search-best", hidden: true });
  suggestions(q).then((d) => {
    const pick = (e) => open(e);
    const rows = [];
    if (d.top && d.top.kind !== "song") rows.push(topCard(d.top, pick));
    const strip = (list, kind) => (list || []).map((x) => ({ kind, ...x })).filter((x) => !same(x, d.top))
      .map((x) => row(x, pick));
    const more = [...strip(d.artists, "artist").slice(0, 3), ...strip(d.albums, "album").slice(0, 3),
      ...strip(d.playlists, "playlist").slice(0, 2), ...strip(d.mixes, "mix").slice(0, 2)];
    if (!rows.length && !more.length) return;
    setKids(box, ...rows, more.length ? h("div", { class: "search-best-more" }, more) : null);
    box.hidden = false;
  }).catch(() => {});
  return box;
}

// ---- Arrow keys (on a computer) -------------------------------------------------------------------

const choices = () => {
  const box = panel();
  return box && !box.hidden && !box.classList.contains("closing")
    ? [...box.querySelectorAll("button[role=option], .sg-all")] : [];
};

/** Move the highlight down (1) or up (-1) through what's under the search box. True when it moved. */
export function moveSuggestion(step) {
  const list = choices();
  if (!list.length) return false;
  const now = list.findIndex((b) => b.classList.contains("sg-on"));
  const next = now < 0 ? (step > 0 ? 0 : list.length - 1) : now + step;
  list.forEach((b) => { b.classList.remove("sg-on"); b.removeAttribute("aria-selected"); });
  if (next < 0 || next >= list.length) { els.filter.removeAttribute("aria-activedescendant"); return true; } // past either end: back to typing
  const on = list[next];
  on.classList.add("sg-on");
  on.setAttribute("aria-selected", "true");
  if (!on.id) on.id = "sg-opt-" + next;
  els.filter.setAttribute("aria-activedescendant", on.id);
  on.scrollIntoView({ block: "nearest" });
  return true;
}

/** Enter with something highlighted: pick it. False when nothing is highlighted. */
export function pickSuggestion() {
  const on = choices().find((b) => b.classList.contains("sg-on"));
  if (!on) return false;
  on.click();
  return true;
}
