// The desktop layout: a sidebar of named places on the left, the player docked along the bottom, and
// (while something plays) Up next and the lyrics in a panel on the right. Phones keep their own layout.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, icon, setKids } from "./dom.js";
import { plural, state } from "./state.js";
import { YOURS, hashFor } from "./browse.js";
import { mixCover, yoursKey, yoursSummary } from "./yours.js";
import { openSettings } from "./settings.js";
import { hostPanel } from "./player.js";
import { t as tr } from "./i18n.js";

const wide = window.matchMedia("(min-width: 1100px)");
const PANEL_KEY = "codetta-desk-panel"; // "0": the right panel is closed (it's open unless you close it)

/** Whether the desktop layout is showing. */
export const deskMode = () => wide.matches;
const panelWanted = () => { try { return localStorage.getItem(PANEL_KEY) !== "0"; } catch { return true; } };

const PLACES = [
  ["home", "Home", () => YOURS],
  ["folder", "Library", () => ""],
  ["disc", "Albums", () => yoursKey("albums")],
  ["note", "Songs", () => yoursKey("songs")],
  ["tag", "Genres", () => yoursKey("genres")],
  ["heart", "Favourites", () => yoursKey("starred")],
  ["chart", "Stats", () => yoursKey("stats")],
];

/** Which place the open page belongs to: Your music's own pages, else the Library. */
function placeOf(path) {
  if (!path.startsWith(YOURS)) return "";
  const hit = PLACES.find(([, , to]) => to() === path);
  return hit ? hit[2]() : YOURS;
}

let lists = null; // the sidebar's mixes and playlists, as last drawn

function drawSide() {
  const side = $("#side");
  if (!side) return;
  const at = placeOf(state.path || "");
  const place = ([ico, label, to]) => h("a", { class: "side-link", href: hashFor(to()), "aria-current": to() === at ? "page" : null }, icon(ico), h("span", {}, label));
  const inboxCount = $("#inbox-count");
  const y = lists || {};
  const rows = [
    ...(y.mixes || []).slice(0, 6).map((m) => h("a", { class: "side-list", href: hashFor(yoursKey("mix", m.id)), title: m.subject || tr(m.name) },
      h("span", { class: "side-cover" }, mixCover(m.id, m.cover, 96)),
      h("span", { class: "side-list-text" }, h("b", { dir: "auto" }, tr(m.name)), h("i", { dir: "auto" }, m.subject || plural(m.count, "song"))))),
    ...(y.playlists || []).map((p) => h("a", { class: "side-list", href: hashFor(yoursKey("playlist", p.id)), title: p.name },
      h("span", { class: "side-cover" }, p.first ? h("img", { src: `/api/art?path=${encodeURIComponent(p.first)}&size=96`, alt: "", loading: "lazy", decoding: "async" }) : icon("note")),
      h("span", { class: "side-list-text" }, h("b", { dir: "auto", translate: "no" }, p.name), h("i", {}, plural(p.tracks, "song"))))),
  ];
  setKids(side,
    h("a", { class: "side-brand", href: "#/", "aria-label": "Codetta" }, h("span", { class: "wordmark", "aria-hidden": "true" }, "codetta", h("span", { class: "spot-dot" }))),
    h("nav", { class: "side-nav", "aria-label": "Places" },
      PLACES.map(place),
      h("button", { class: "side-link owner-only", type: "button", onclick: () => $("#inbox-btn").click() }, icon("inbox"), h("span", {}, "Inbox"),
        inboxCount && !inboxCount.hidden ? h("em", { class: "side-count" }, inboxCount.textContent) : null)),
    rows.length ? h("h2", { class: "side-head" }, "Mixes & playlists") : null,
    rows.length ? h("div", { class: "side-lists" }, rows) : null,
    h("div", { class: "side-foot" },
      h("button", { class: "side-link", type: "button", onclick: () => openSettings() }, icon("gear"), h("span", {}, "Settings"))));
}

async function loadLists() {
  try {
    const d = await yoursSummary();
    // An answer to a favourite carries no mixes: keep the ones already shown.
    lists = { mixes: d.mixes || lists?.mixes || [], playlists: d.playlists || [] };
  } catch { /* the places still work */ }
  drawSide();
}

/** Show or hide the right panel: there while something plays, unless it was closed. */
function syncPanel() {
  const panel = $("#rpanel");
  if (!panel) return;
  const playing = !$("#now-playing").hidden;
  const show = deskMode() && playing && panelWanted() && !state.editor;
  if (!panel.firstChild) {
    setKids(panel,
      h("div", { class: "rpanel-head" }, h("h2", {}, "Up next"),
        h("button", { class: "icon-btn", type: "button", "aria-label": "Close this panel", title: "Close (the button in the player bar opens it again)", onclick: () => togglePanel(false) }, icon("close"))),
      h("div", { class: "rpanel-queue", id: "rpanel-queue" }),
      h("h2", { class: "rpanel-sub" }, "Lyrics"),
      h("div", { class: "rpanel-lyrics", id: "rpanel-lyrics" }));
  }
  const was = !panel.hidden;
  panel.hidden = !show;
  document.documentElement.classList.toggle("panel-open", show);
  document.querySelector(".np-panel-btn")?.classList.toggle("on", show);
  if (was !== show || (show && !hosting)) { hosting = show; hostPanel(show ? { queue: $("#rpanel-queue"), lyrics: $("#rpanel-lyrics") } : null); }
}
let hosting = false;

/** Open or close the right panel (the button in the player bar). */
export function togglePanel(on = !panelWanted()) {
  try { localStorage.setItem(PANEL_KEY, on ? "1" : "0"); } catch { /* private mode */ }
  syncPanel();
}

function apply() {
  const on = deskMode();
  document.documentElement.classList.toggle("desk", on);
  const side = $("#side");
  if (side) side.hidden = !on;
  if (on) { drawSide(); if (!lists) loadLists(); }
  syncPanel();
}

export function setupDesk() {
  wide.addEventListener("change", apply);
  document.addEventListener("codetta:navigated", () => { if (deskMode()) drawSide(); syncPanel(); });
  document.addEventListener("codetta:yours-changed", () => { if (deskMode()) loadLists(); });
  document.addEventListener("codetta:player", syncPanel);
  document.addEventListener("codetta:layout", syncPanel);
  document.addEventListener("codetta:toggle-panel", () => togglePanel());
  const count = $("#inbox-count");
  if (count) new MutationObserver(() => { if (deskMode()) drawSide(); }).observe(count, { attributes: true, childList: true, characterData: true, subtree: true });
  apply();
}
