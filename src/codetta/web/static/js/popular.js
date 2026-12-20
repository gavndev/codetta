// Popular songs: a star beside an album's most played songs on its page in Home, right after the heart.
// From ListenBrainz (or Deezer) through /api/popular, only with Popular songs on (Settings → Connections:
// the server says when it's off).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, icon } from "./dom.js";
import { api } from "./api.js";
import { els, state } from "./state.js";

const known = new Map(); // album ID -> Set of popular paths
const asking = new Map(); // album ID -> its request, while it's out
let offUntil = 0; // the server said Popular songs is off: not asked again for a minute (Settings may change it)

const albumNow = () => (state.folder?.yours?.view === "album" ? state.folder.yours.album?.id : null);

/** The star for a song row, when the song is popular on the album shown (null otherwise). */
export function popularStar(path) {
  const id = albumNow();
  return id && known.get(id)?.has(path) ? star() : null;
}

const star = () => h("span", { class: "pop-star", role: "img", "aria-label": "Popular", title: "Popular" }, icon("star"));

/** Look up the album's popular songs (once per album) and star their rows. */
export function loadPopular() {
  const id = albumNow();
  if (!id || Date.now() < offUntil || known.has(id) || asking.has(id)) return;
  asking.set(id, api("GET", `/api/popular?album=${encodeURIComponent(id)}`)
    .then((d) => {
      if (!d.on) { offUntil = Date.now() + 60000; return; }
      known.set(id, new Set(d.paths || []));
      if (albumNow() !== id) return;
      for (const row of els.tracks.querySelectorAll(".track-row[data-path]")) {
        if (!known.get(id).has(row.dataset.path) || row.querySelector(".pop-star")) continue;
        const slot = row.querySelector(".badge-slot-pop");
        if (slot) slot.append(star());
        else {
          const after = row.querySelector(".heart-btn.in-row");
          if (after) after.after(star());
        }
      }
    })
    .catch(() => { /* no stars this time */ })
    .finally(() => asking.delete(id)));
}
