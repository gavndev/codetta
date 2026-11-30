// Albums kept as one file with a .cue sheet: a note on the album, and splitting it into tracks.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon } from "./dom.js";
import { api } from "./api.js";
import { els, fmtDuration, plural, state, toast } from "./state.js";
import { folderCache, isSearch, loadFolder } from "./browse.js";
import { refreshActivity } from "./activity.js";

const LONG = 15 * 60; // one "track" this long is likely a whole album
const checked = new Map(); // folder -> its /api/cue answer (or a promise of it)

/** After a folder is drawn: if it may be one big file with a cue sheet, ask and show a note. */
export async function cueBanner() {
  const f = state.folder;
  const folder = state.path;
  $("#cue-banner")?.remove();
  if (!f || isSearch() || folder.startsWith("@") || !f.tracks?.length || f.tracks.length > 3
      || !f.tracks.some((t) => (t.duration || 0) >= LONG)) return;
  if (!checked.has(folder)) checked.set(folder, api("GET", `/api/cue?folder=${encodeURIComponent(folder)}`).catch(() => ({ albums: [] })));
  const d = await checked.get(folder);
  if (state.path !== folder || $("#cue-banner")) return;
  const album = d.albums[0];
  if (!album) return;
  els.folderHead.after(h("div", { class: "cue-banner", id: "cue-banner" },
    h("span", { class: "cue-ico", "aria-hidden": "true" }, icon("disc")),
    h("div", { class: "cue-text" },
      h("strong", {}, `This album is one file of ${plural(album.tracks.length, "track")}`),
      h("span", {}, album.can_split
        ? "A cue sheet lists where each track starts. Most players show it as one long track until it's split."
        : d.ffmpeg ? "A cue sheet lists where each track starts, but Codetta can't split this kind of file."
          : "A cue sheet lists where each track starts. Splitting it needs ffmpeg, which isn't installed on this server.")),
    album.can_split ? h("button", { class: "btn primary small", type: "button", onclick: () => split(album) }, "Split into tracks") : null));
}

async function split(album) {
  const lines = album.tracks.map((t) => h("li", { dir: "auto" },
    t.title, t.length ? h("span", { class: "hint" }, ` ${fmtDuration(t.length)}`) : null));
  if (!await ask({ title: `Split “${album.album || album.audio}”?`, cls: "cue-ask",
    message: album.lossless
      ? `Codetta makes ${plural(album.tracks.length, "FLAC track")}, cut at the exact sample and tagged from the cue sheet. FLAC is lossless, so nothing is lost. The original file and its cue sheet go to Recently deleted, and Undo puts everything back.`
      : `Codetta cuts ${plural(album.tracks.length, "track")} from the ${album.result} file without converting it, and tags them from the cue sheet. The original file and its cue sheet go to Recently deleted, and Undo puts everything back.`,
    details: h("ol", { class: "cue-list", start: album.tracks[0]?.number || 1 }, lines), confirmLabel: `Split into ${plural(album.tracks.length, "track")}` })) return;
  const btn = $("#cue-banner .btn");
  if (btn) { btn.disabled = true; btn.textContent = "Splitting…"; }
  try {
    const res = await api("POST", "/api/cue/split", { folder: album.folder, cue: album.cue });
    toast(`Split into ${plural(res.tracks.length, "track")}. Undo is in the activity log.`, "success");
    checked.delete(album.folder);
    folderCache.clear();
    refreshActivity();
    await loadFolder(state.path, { keepScroll: true });
  } catch (err) {
    toast(err.message, "error");
    if (btn) { btn.disabled = false; btn.textContent = "Split into tracks"; }
  }
}

