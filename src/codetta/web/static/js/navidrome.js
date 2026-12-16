// Settings → Listening → Moving from Navidrome: bring in favourites, ratings, play counts, playlists
// and listening history from a copy of Navidrome's database (routes/navidrome.py). Each person
// brings in their own.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { plural, toast } from "./state.js";
import { currentLanguage, t as tr } from "./i18n.js";
import { folderCache } from "./browse.js";

const num = (n) => Number(n || 0).toLocaleString(currentLanguage());

/** Send the file with a progress line: a big library's database is a few hundred MB. */
function upload(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", "/api/navidrome/upload");
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.addEventListener("progress", (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); });
    xhr.addEventListener("load", () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300 && data) resolve(data);
      else reject(new Error(typeof data?.detail === "string" ? data.detail : tr("Couldn't upload it ({status}).", { status: xhr.status })));
    });
    xhr.addEventListener("error", () => reject(new Error("Can't reach the Codetta server. Check your connection and try again.")));
    xhr.send(file);
  });
}

function pickFile() {
  return new Promise((resolve) => {
    const input = h("input", { type: "file", accept: ".db,.sqlite,.sqlite3,application/octet-stream", hidden: true });
    input.addEventListener("change", () => { resolve(input.files[0] || null); input.remove(); });
    input.addEventListener("cancel", () => { resolve(null); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

/** What's in from Navidrome, as one line ("12 favourites, 3 ratings, 1,204 plays and 4 playlists"). */
function whatsIn(d) {
  const parts = [d.favourites ? plural(d.favourites, "favourite") : null, d.ratings ? plural(d.ratings, "rating") : null,
    d.plays ? plural(d.plays, "play") : null, d.playlists ? plural(d.playlists, "playlist") : null].filter(Boolean);
  return parts.join(", ");
}

/** The card's contents. */
export async function navidromeSettings() {
  let d = await api("GET", "/api/navidrome");
  let progress = null; // 0..1 while a file is going up
  let result = null; // what the last import found
  let chosen = null;
  const redraw = () => setKids($("#set-navidrome"), draw());

  const choose = async () => {
    const file = await pickFile();
    if (!file) return;
    progress = 0;
    redraw();
    try {
      d = await upload(file, (p) => { progress = p; redraw(); });
      chosen = d.pending?.users.length === 1 ? d.pending.users[0].id : null;
      result = null;
    } catch (err) { toast(err.message, "error"); }
    progress = null;
    redraw();
  };
  const bringIn = (e) => working(e.currentTarget, async () => {
    try {
      d = await api("POST", "/api/navidrome/import", { user: chosen });
      result = d.result;
      folderCache.clear();
      toast("Brought in from Navidrome", "success");
    } catch (err) { toast(err.message, "error"); }
    redraw();
  });
  const cancel = (e) => working(e.currentTarget, async () => {
    try { d = await api("DELETE", "/api/navidrome/upload"); } catch (err) { toast(err.message, "error"); }
    redraw();
  });
  const takeOut = async (e) => {
    const btn = e.currentTarget;
    if (!await ask({ title: "Take out what came from Navidrome?",
      message: "The favourites, ratings, play counts, playlists and plays brought in from Navidrome go. Anything you've changed in Codetta since stays.",
      confirmLabel: "Take it out", danger: true })) return;
    await working(btn, async () => {
      try { d = await api("DELETE", "/api/navidrome"); result = null; folderCache.clear(); toast("Taken out", "success"); } catch (err) { toast(err.message, "error"); }
      redraw();
    });
  };

  function draw() {
    const rows = [];
    const has = d.imported.favourites || d.imported.ratings || d.imported.plays || d.imported.history || d.imported.playlists;
    if (progress !== null) {
      rows.push(h("p", { class: "set-nd-line" }, h("span", { class: "spinner", "aria-hidden": "true" }), " ",
        tr("Uploading: {pct}%", { pct: Math.round(progress * 100) })),
      h("progress", { class: "set-nd-progress", max: "100", value: String(Math.round(progress * 100)) }));
    } else if (d.pending) {
      const users = d.pending.users;
      rows.push(h("p", {}, users.length > 1 ? "Which of these is you in Navidrome?" : "This is what Codetta found in it:"),
        h("div", { class: "set-nd-users", role: "radiogroup", "aria-label": "Your Navidrome user" }, users.map((u) => {
          const radio = h("input", { type: "radio", name: "nd-user", value: u.id, checked: chosen === u.id });
          radio.addEventListener("change", () => { chosen = u.id; redraw(); });
          const counts = whatsIn(u) || tr("nothing to bring in");
          return h("label", { class: "check set-nd-user" }, radio,
            h("span", { class: "pl-import-text" }, h("span", { class: "pl-import-name", dir: "auto", translate: "no" }, u.name),
              h("span", { class: "hint" }, counts)));
        })),
        h("p", { class: "hint" }, has ? "Bringing it in again replaces what came from Navidrome last time."
          : "Favourites and ratings you already have in Codetta stay as they are; play counts are added to Codetta's."),
        h("div", { class: "set-inline set-nd-actions" },
          h("button", { class: "btn primary", type: "button", disabled: !chosen, onclick: bringIn }, icon("download"), "Bring them in"),
          h("button", { class: "btn", type: "button", onclick: cancel }, "Cancel")));
    } else {
      if (has) {
        rows.push(h("p", {}, tr("From Navidrome: {what}.", { what: whatsIn(d.imported) || tr("nothing that's still here") }),
          d.imported.history ? [" ", tr("{n} of its plays are in your history.", { n: num(d.imported.history) })] : null));
      } else {
        rows.push(h("p", {}, "Used Navidrome before? Bring in your favourites, ratings, play counts, playlists and listening history, so Codetta knows your music from the start."));
      }
      if (result) {
        rows.push(h("p", { class: "hint" }, tr("Found {found} of Navidrome's {total} songs in your library.", { found: num(result.found), total: num(result.total) })));
      }
      rows.push(h("p", { class: "hint" }, "Choose navidrome.db from Navidrome's data folder. Stop Navidrome first (or pick one of the backups it makes), so the copy is whole. Codetta only reads it."),
        h("div", { class: "set-inline set-nd-actions" },
          h("button", { class: `btn${has ? "" : " primary"}`, type: "button", onclick: choose }, icon("upload"), has ? "Bring in again…" : "Choose navidrome.db…"),
          has ? h("button", { class: "btn", type: "button", onclick: takeOut }, icon("undo"), "Take it out") : null));
    }
    return h("div", { class: "set-pad set-nd" }, rows);
  }
  return draw();
}
