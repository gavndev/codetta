// The Activity page: everything Codetta changed in your files, by day, with what it was before and an Undo.
// (The tag editor keeps its own short list: activity.js.) Server: /api/activity/page, core/activity.py.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { THUMB, els, plural, state, toast } from "./state.js";
import { YOURS, folderCache, hashFor } from "./browse.js";
import { fieldLabel } from "./editor.js";
import { undoEntry } from "./activity.js";
import { currentLanguage, t as tr } from "./i18n.js";

const PAGE = 50;
const GROUPS = [["", "All"], ["tags", "Tags"], ["covers", "Covers"], ["files", "Files"], ["imports", "Imports"], ["problems", "Problems"]];
const EMPTY = { tags: "No tag changes yet.", covers: "No cover changes yet.", files: "No files moved or deleted yet.", imports: "Nothing imported yet." };
const look = { group: "", q: "", limit: PAGE }; // what's being looked at: kept while the page is open
const open = new Set(); // the entries unfolded

export const activityKey = () => `${YOURS}activity`; // a function: YOURS isn't there yet while modules load
export const activityQuery = () => `/api/activity/page?group=${look.group}&q=${encodeURIComponent(look.q)}&limit=${look.limit}`;

export const activityHead = () => h("div", { class: "yours-head" }, h("h1", {}, "Activity"),
  h("p", {}, "Every change Codetta made to your files, and a way back from each."));

const day = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
function dayName(d) {
  const ago = Math.round((day(new Date()) - day(d)) / 864e5);
  if (ago <= 0) return tr("Today");
  if (ago === 1) return tr("Yesterday");
  return d.toLocaleDateString(currentLanguage(), { weekday: "long", month: "long", day: "numeric", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}

const KIND_ICON = { art: "disc", organize: "move", delete: "trash", erase: "trash", import: "upload", undo: "undo", musicbrainz: "musicbrainz" };

/** The cover of the first song it's about; a picture of what was done when there's none. */
function thumb(e) {
  const box = h("span", { class: "al-thumb", "aria-hidden": "true" });
  const plain = () => box.replaceChildren(icon(KIND_ICON[e.kind] || "tag"));
  if (!e.files.length || e.kind === "erase") plain();
  else box.append(h("img", { src: `/api/art?path=${encodeURIComponent(e.files[0])}&size=${THUMB}`, alt: "", loading: "lazy", decoding: "async", onerror: plain }));
  return box;
}

const value = (v) => (v ? h("span", { dir: "auto", translate: "no" }, v) : h("i", {}, "empty"));

function details(e) {
  const more = e.file_count - e.files.length;
  return h("div", { class: "al-details" },
    e.errors.length ? h("ul", { class: "al-errors" }, e.errors.map((x) => h("li", {}, h("b", { dir: "auto", translate: "no" }, x.path.split("/").pop()), " ", x.error))) : null,
    e.changes.length ? h("dl", { class: "al-changes" }, e.changes.map((c) => [h("dt", {}, fieldLabel(c.key)),
      h("dd", {}, h("span", { class: "al-old" }, value(c.old)), h("span", { class: "al-arrow", role: "img", "aria-label": "became" }, "→"), h("span", { class: "al-new" }, value(c.new)))])) : null,
    e.files.length ? h("details", { class: "al-files", open: e.files.length <= 3 }, h("summary", {}, plural(e.file_count, "file")),
      h("ul", {}, e.files.map((f) => h("li", { dir: "auto", translate: "no" }, f.split("/").pop())), more > 0 ? h("li", {}, tr("and {n} more", { n: more })) : null)) : null,
    e.here ? h("a", { class: "btn small", href: hashFor(e.folder) }, icon("folder"), "Open the folder") : null);
}

function entry(e) {
  const at = new Date(e.time);
  const failed = e.errors.length;
  const again = e.kind === "undo" && !e.redo; // undoing an undo does it again
  const folder = e.folder.split("/").slice(-2).join(" / ");
  const body = h("div", { class: "al-body", id: `al-${e.id}`, hidden: !open.has(e.id) });
  if (open.has(e.id)) body.append(details(e));
  const main = h("button", { class: "al-main", type: "button", "aria-expanded": String(open.has(e.id)), "aria-controls": body.id, onclick: () => {
    if (open.has(e.id)) open.delete(e.id); else open.add(e.id);
    const on = open.has(e.id);
    if (on && !body.firstChild) body.append(details(e));
    body.hidden = !on;
    main.setAttribute("aria-expanded", String(on));
  } },
  thumb(e),
  h("span", { class: "al-text" },
    h("span", { class: "al-msg" }, e.message),
    h("span", { class: "al-sub" },
      failed ? h("span", { class: "al-failed" }, icon("alert"), e.ok ? tr("{n} couldn't be changed", { n: plural(failed, "file") }) : tr("Didn't work")) : null,
      folder ? h("span", { class: "al-where", dir: "auto", translate: "no" }, folder) : null,
      h("time", { datetime: e.time }, at.toLocaleTimeString(currentLanguage(), { hour: "numeric", minute: "2-digit" })))),
  h("span", { class: "al-chevron", "aria-hidden": "true" }, icon("chevron")));
  return h("li", { class: `al-entry${e.undone ? " undone" : ""}` },
    h("div", { class: "al-row" }, main,
      e.can_undo ? h("button", { class: "btn small al-undo", type: "button", "aria-label": `${tr(again ? "Redo" : "Undo")}: ${e.message}`, onclick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        try { await undoEntry(e); } finally { btn.disabled = false; }
      } }, icon("undo"), h("span", {}, again ? "Redo" : "Undo"))
        : e.undone ? h("span", { class: "al-undone" }, "Undone") : null),
    body);
}

let asked = 0;
let timer = null;

/** Ask again for what's being looked at, and draw it (the search box and the chips stay as they are). */
async function look_again() {
  const mine = ++asked;
  let d;
  try { d = await api("GET", activityQuery()); } catch (err) { toast(err.message, "error"); return; }
  if (mine !== asked || state.path !== activityKey()) return;
  folderCache.delete(activityKey());
  draw(d);
}

function draw(d) {
  const box = els.folders.querySelector(".al");
  if (!box) return;
  setKids(box.querySelector(".al-groups"), GROUPS.filter(([g]) => !g || g === look.group || d.counts[g]).map(([g, label]) =>
    h("button", { type: "button", "aria-pressed": String(look.group === g), onclick: () => { look.group = g; look.limit = PAGE; look_again(); } },
      h("span", {}, label), h("span", { class: "al-count", translate: "no" }, (g ? d.counts[g] : d.all).toLocaleString(currentLanguage())))));
  const days = [];
  for (const e of d.entries) {
    const name = dayName(new Date(e.time));
    if (days.at(-1)?.name !== name) days.push({ name, list: [] });
    days.at(-1).list.push(e);
  }
  setKids(box.querySelector(".al-list"),
    days.map((x) => h("section", {}, h("h2", { class: "al-day" }, x.name), h("ol", {}, x.list.map(entry)))),
    d.entries.length ? null : h("div", { class: "empty" },
      h("strong", {}, look.q ? "Nothing matches" : "Nothing here yet"),
      h("span", {}, look.q ? "Try fewer or different words." : EMPTY[look.group] || "Edit a tag, change a cover or import some music, and it shows up here.")),
    d.found > d.entries.length ? h("button", { class: "btn al-more", type: "button", onclick: (ev) => {
      ev.currentTarget.disabled = true;
      look.limit = Math.min(1000, look.limit + PAGE);
      look_again();
    } }, "Show more") : null);
}

/** The page itself (tools.js renderFolders). */
export function renderActivityPage(f) {
  const kept = els.folders.querySelector(".al");
  if (!kept) {
    const box = h("input", { type: "search", class: "al-search", value: look.q, placeholder: "Search activity", "aria-label": "Search activity", autocomplete: "off", spellcheck: "false", maxlength: "200" });
    box.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => { look.q = box.value.trim(); look.limit = PAGE; look_again(); }, 200);
    });
    setKids(els.folders, h("div", { class: "al" },
      h("div", { class: "al-tools" }, h("div", { class: "order-toggle al-groups", role: "group", "aria-label": "Show" }), box),
      h("div", { class: "al-list" })));
  }
  asked += 1; // an answer still on its way is older than this one
  draw(f.yours.log);
}
