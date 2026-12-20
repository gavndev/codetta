// Smart playlists: Navidrome's .nsp rules files, worked out by Codetta (core/smartplaylists.py).
// Settings → Listening → Smart playlists lists them and adds your own; Home shows them on a shelf.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { plural, toast } from "./state.js";
import { folderCache } from "./browse.js";
import { t as tr } from "./i18n.js";

const MAX_BYTES = 256 * 1024;

/** Ask for .nsp files and add each one. Resolves with the new list (or null: nothing added). */
export function addSmartFiles() {
  return new Promise((resolve) => {
    const pick = h("input", { type: "file", accept: ".nsp,.json,application/json", multiple: true, hidden: true });
    pick.addEventListener("change", async () => {
      let last = null, added = 0;
      for (const f of pick.files) {
        if (f.size > MAX_BYTES) { toast(tr("“{name}” is too big to be a smart playlist.", { name: f.name }), "error"); continue; }
        try {
          last = await api("POST", "/api/smart-playlists", { text: await f.text(), file: f.name });
          added += 1;
        } catch (err) { toast(err.message, "error"); }
      }
      pick.remove();
      if (added) {
        folderCache.clear(); // Home shows them
        toast(added === 1 ? "Smart playlist added" : tr("{n} smart playlists added", { n: added }), "success");
      }
      resolve(last);
    });
    document.body.append(pick);
    pick.click();
  });
}

/** Where a smart playlist comes from, in a few words. */
function whence(p) {
  if (p.source === "library") return tr("In your music folder: {path}", { path: p.path });
  if (p.from === "navidrome") return "From Navidrome";
  return p.file ? tr("Added from {file}", { file: p.file }) : "Added here";
}

/** Settings → Listening → Smart playlists. */
export async function smartSettings() {
  let d = await api("GET", "/api/smart-playlists");
  const box = $("#set-smart");
  const redraw = () => setKids(box, draw());
  const remove = async (p) => {
    const yes = await ask({ title: tr("Remove “{name}”?", { name: p.name }), message: "Only the smart playlist goes: no songs are touched.",
      confirmLabel: "Remove", danger: true });
    if (!yes) return;
    try { d = await api("DELETE", `/api/smart-playlists/${encodeURIComponent(p.key)}`); folderCache.clear(); toast("Removed", "success"); }
    catch (err) { toast(err.message, "error"); }
    redraw();
  };
  const item = (p) => h("div", { class: "switch-row set-row smart-row" },
    h("span", { class: "switch-text" },
      h("span", { class: "switch-title", dir: "auto", translate: "no" }, p.name),
      h("span", { class: "switch-sub", dir: "auto" }, [p.error ? "" : plural(p.count, "song"), whence(p)].filter(Boolean).join(" · ")),
      p.error ? h("span", { class: "switch-sub smart-error" }, tr("Can't read its rules: {why}", { why: p.error })) : null),
    p.source === "yours" ? h("button", { class: "btn small", type: "button", onclick: () => remove(p) }, "Remove") : null);
  const draw = () => [
    h("div", { class: "switch-row set-row" },
      h("span", { class: "switch-text" },
        h("span", { class: "switch-title" }, "Smart playlists"),
        h("span", { class: "switch-sub" }, "Navidrome's .nsp files: rules that pick the songs (loved, rated, played lately, a genre, a decade…). Codetta reads the ones in your music folder and any you add here, and keeps them up to date as you listen. They're on Home and in your music apps.")),
      h("button", { class: "btn small", type: "button", onclick: async () => { const got = await addSmartFiles(); if (got) { d = got; redraw(); } } },
        icon("plus"), "Add .nsp file")),
    d.playlists.map(item),
    !d.playlists.length ? h("p", { class: "hint set-pad" }, d.looking ? "Looking for .nsp files in your music folder…"
      : "None yet. Add an .nsp file, put one in your music folder, or bring yours in from Navidrome (below).") : null,
  ];
  return draw();
}
