// Artists: tapping an artist name (go to them, or pick one when the credit names several),
// their pictures next to their names, and the artist menu. See core/artists.py and core/artistart.py.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { dragScroll, h, icon, lookingFor, setKids } from "./dom.js";
import { api } from "./api.js";
import { isListener, plural, toast } from "./state.js";
import { currentLanguage } from "./i18n.js";
import { openSettings } from "./settings.js";
import { SEARCH, navigate } from "./browse.js";
import { popMenu } from "./tools.js";

const resolved = new Map(); // credits -> Promise of [{name, folder, own}]
const noPicture = new Set(); // artists the server has no picture for (initials, without asking again)

function artistsOf(credits) {
  const list = [...new Set(credits.map((c) => (c || "").trim()).filter(Boolean))];
  const key = list.join("\u001f");
  if (!list.length) return Promise.resolve([]);
  if (!resolved.has(key)) {
    const q = list.map((c) => `credit=${encodeURIComponent(c)}`).join("&");
    resolved.set(key, api("GET", `/api/artists?${q}`).then((d) => d.artists || []).catch((err) => { resolved.delete(key); throw err; }));
    if (resolved.size > 300) resolved.delete(resolved.keys().next().value);
  }
  return resolved.get(key);
}

/** Where an artist lives: their folder at the top of the library, or a search for every song they're on. */
export function goTo(a) {
  if (a.folder) navigate(a.folder);
  else navigate(SEARCH + `artist: ${a.name.replace(/[,;]/g, " ").replace(/\s+/g, " ").trim()}`);
}

const initials = (name) => {
  const words = name.replace(/[^\p{L}\p{N}\s]/gu, " ").trim().split(/\s+/).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[words.length - 1][0] : (words[0] || "?").slice(0, 2)).toUpperCase();
};
const hue = (name) => [...name].reduce((n, c) => (n * 31 + c.codePointAt(0)) % 360, 7);

/** A round artist picture; their initials on a colour of their own when there's no picture. */
export function artistAvatar(a, size = 40) {
  const box = h("span", { class: "artist-av", "aria-hidden": "true" });
  box.style.setProperty("--av", `${size}px`); // set through the CSSOM: the page's CSP refuses style attributes
  box.style.setProperty("--hue", String(hue(a.name)));
  const key = `${a.name}\u001f${a.folder || ""}`;
  const mono = () => box.replaceChildren(h("span", { class: "artist-av-ini" }, initials(a.name)));
  if (noPicture.has(key)) { mono(); return box; }
  const img = h("img", { alt: "", loading: "lazy", decoding: "async", width: String(size), height: String(size),
    src: `/api/artists/picture?name=${encodeURIComponent(a.name)}${a.folder ? `&folder=${encodeURIComponent(a.folder)}` : ""}` });
  img.addEventListener("error", () => { noPicture.add(key); mono(); });
  box.append(img);
  return box;
}

const subLine = (a) => (a.together ? "Their folder together" : a.folder ? "Artist folder"
  : a.own ? "Songs in your library" : "Featured: songs they're on");

/** Each album artist on their own ("Album artists (all)", as MusicBrainz writes it), after the credit
 *  itself: "Jeezy & Metro Boomin" filed together still offers Jeezy and Metro Boomin. */
export function albumCredits(albumArtist, tracks) {
  const each = tracks.flatMap((t) => t.tags?.albumartists || []);
  return [...new Set([albumArtist, ...each].map((v) => (v || "").trim()).filter(Boolean))];
}

/** The artist menu: a picture, the name and where a tap leads, for each artist in the credit. */
function artistMenu(anchor, artists, before, plain = false) {
  const menu = h("div", { class: "tools-menu artist-menu", role: "menu", "aria-label": plural(artists.length, "artist") },
    h("p", { class: "artist-menu-head", "aria-hidden": "true" }, plural(artists.length, "artist")), artists.map((a) => h("button", {
    class: "artist-item", type: "button", role: "menuitem",
    onclick: () => { menu.remove(); before(); goTo(a); },
  }, artistAvatar(a, plain ? 32 : 40), h("span", { class: "artist-item-text" },
    h("span", { class: "artist-item-name", dir: "auto", translate: "no" }, a.name),
    plain ? null : h("span", { class: "artist-item-sub" }, subLine(a))))));
  popMenu(anchor, menu);
}

/** ``credits``: the artist values to look at (a track's artists, an album's album artist). */
/** ``plain``: names and pictures only (Home and the player); the Library also says where each leads. */
export async function openArtist(anchor, credits, before = () => {}, plain = false) {
  let found;
  try { found = await artistsOf(credits); } catch (err) { toast(err.message, "error"); return; }
  if (!found.length) return;
  if (found.length === 1) { before(); goTo(found[0]); return; }
  artistMenu(anchor, found, before, plain);
}

/** Put the credit's artist pictures (overlapping, up to 3) at the start of ``el``. */
function addArtistPictures(el, credits, size = 22) {
  artistsOf(credits).then((list) => {
    // A folder of several filed together has no face of its own: theirs show instead.
    const faces = list.length > 1 ? list.filter((a) => !a.together) : list;
    if (faces.length) el.prepend(h("span", { class: "artist-stack", "aria-hidden": "true" }, faces.slice(0, 3).map((a) => artistAvatar(a, size))));
  }).catch(() => {});
  return el;
}

/** An artist name that can be tapped; ``pictures``: their pictures beside the name (a size in px). */
export function artistButton(text, credits, { cls = "", before, pictures = 0, faces = null, plain = false } = {}) {
  const btn = h("button", {
    class: `artist-link ${cls}`.trim(), type: "button", translate: "yes", // its label; the name inside stays as it is
    title: "Go to this artist",
    onclick: (e) => { e.stopPropagation(); openArtist(e.currentTarget, credits, before, plain); },
  }, h("span", { class: "artist-link-text", dir: "auto", title: text.length > 60 ? text : null }, text)); // the name: never translated
  // ``faces``: who to picture when the credit is a folder of its own ("A & B" filed together would be
  // one artist with no picture): the song's own list of artists.
  if (pictures) addArtistPictures(btn, faces?.length > 1 ? faces : credits, pictures === true ? 22 : pictures);
  return btn;
}

// ---- An artist's folder: their picture, a bio and similar artists (a little like Last.fm) -------------

const infoCache = new Map(); // what + folder + language -> the /api/artists|albums/info answer (or a Promise of it)

function artistInfo(folder, what = "artists") {
  const key = `${what === "artists" ? "" : `${what}:`}${folder}\u001f${currentLanguage()}`;
  if (!infoCache.has(key)) {
    const p = api("GET", `/api/${what}/info?folder=${encodeURIComponent(folder)}&lang=${encodeURIComponent(currentLanguage())}`)
      .then((d) => { infoCache.set(key, d); return d; })
      .catch(() => { infoCache.delete(key); return null; });
    infoCache.set(key, p);
    if (infoCache.size > 200) infoCache.delete(infoCache.keys().next().value);
  }
  return infoCache.get(key);
}

/** The top of a bio card: what it is, and where it's from (Wikipedia's W, or nothing for your own text). */
export function bioTop(label, wiki = true) {
  return h("p", { class: "bio-card-top" }, h("span", {}, label),
    wiki ? h("span", { class: "bio-card-w", "aria-hidden": "true", translate: "no" }, "W") : null);
}

/** A Wikipedia summary in its own card, three lines until "More" opens ``slot`` (an artist's bio, an
 *  album's description). */
function wikiBio(bio, slot, label = "About") {
  return h("div", { class: "artist-bio bio-card" },
    bioTop(label),
    h("p", { class: "artist-bio-text", dir: "auto", lang: bio.lang }, bio.text),
    h("p", { class: "artist-bio-foot" },
      h("button", { class: "btn artist-bio-more", type: "button", "aria-expanded": "false", onclick: (e) => {
        const open = slot.classList.toggle("bio-open");
        e.currentTarget.textContent = open ? "Less" : "More";
        e.currentTarget.setAttribute("aria-expanded", String(open));
      } }, "More"),
      h("a", { href: bio.url, target: "_blank", rel: "noopener noreferrer" }, "From Wikipedia")));
}

/** Under an album's title: its description from Wikipedia, once the server finds one (else nothing). */
export function albumBio(folder) {
  const slot = h("div", { class: "artist-extra album-extra" });
  // (an animated cover still being looked for keeps its line: see motion.js)
  const fill = (d) => setKids(slot, d?.bio ? wikiBio(d.bio, slot, "About the album") : null, slot.querySelector(":scope > .motion-line"));
  const known = infoCache.get(`albums:${folder}\u001f${currentLanguage()}`);
  if (known && !(known instanceof Promise)) fill(known);
  else {
    setKids(slot, lookingFor("Looking for the album on Wikipedia…"));
    artistInfo(folder, "albums").then((d) => { if (slot.isConnected || !known) fill(d); });
  }
  return slot;
}

/** The head of an artist's folder (a folder at the top of the library that holds albums). */
export function artistHead(f, counts) {
  const folder = f.path;
  const slot = h("div", { class: "artist-extra" });
  const pic = artistAvatar({ name: f.name, folder }, 168);
  const fill = (d) => {
    if (!d) { setKids(slot); return; }
    if (d.artists?.length > 1) { // a folder for several artists: each one's picture, overlapping; no bio of one
      const shown = d.artists.slice(0, 4);
      const stack = h("div", { class: "artist-group" }, shown.map((a) => h("button", {
        class: "artist-group-item", type: "button", title: a.name, "aria-label": a.name, onclick: () => goTo(a),
      }, artistAvatar(a, 160))));
      stack.classList.add(`n${shown.length}`); // n3, n4: smaller pictures
      pic.replaceWith(stack);
      setKids(slot);
      return;
    }
    const bio = d.bio ? wikiBio(d.bio, slot) : null;
    const similar = d.similar?.length ? h("div", { class: "artist-similar" },
      h("span", { class: "artist-similar-label" }, "Similar artists"),
      dragScroll(h("div", { class: "artist-similar-list" }, d.similar.slice(0, 10).map((a) => h("button", {
        class: `artist-chip${a.folder ? " here" : ""}`, type: "button", onclick: () => goTo(a),
        title: a.folder ? "In your library" : "Songs they're on in your library",
      }, artistAvatar(a, 24), h("span", { dir: "auto" }, a.name)))))) : null;
    const hint = !isListener() && d.identified !== false && !d.can?.bio && !d.can?.similar ? h("button", { class: "link-btn artist-hint", type: "button",
      onclick: () => openSettings("connections") }, icon("spark"), "Add a bio and similar artists (Settings → Connections)") : null;
    const list = similar?.querySelector(".artist-similar-list");
    if (list) { // the fade at the right edge only while there's more to scroll to
      const edge = () => list.classList.toggle("at-end", list.scrollLeft + list.clientWidth >= list.scrollWidth - 2);
      list.addEventListener("scroll", edge, { passive: true });
      new ResizeObserver(edge).observe(list); // measured once it is on the page (and when it resizes)
    }
    setKids(slot, bio, similar, hint);
  };
  const known = infoCache.get(`${folder}\u001f${currentLanguage()}`);
  if (known && !(known instanceof Promise)) fill(known);
  else {
    setKids(slot, lookingFor("Looking for a bio and similar artists…"));
    artistInfo(folder).then((d) => { if (slot.isConnected || !known) fill(d); });
  }
  return h("div", { class: "album-head artist-head" },
    pic,
    h("div", { class: "artist-title" },
      h("h1", { dir: "auto", translate: "no" }, f.name),
      h("p", { class: "album-meta" }, counts.join("\u00a0· ") || plural(f.folders.length, "folder"))),
    slot);
}
