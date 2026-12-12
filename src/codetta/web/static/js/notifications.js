// Notifications (the bell) and the status banner.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, icon, playOut, replay, setKids } from "./dom.js";
import { api } from "./api.js";
import { els, state, toast } from "./state.js";
import { navigate } from "./browse.js";
import { openSoulseek } from "./search.js";
import { isPhone } from "./tools.js";
import { openNews } from "./setup.js";
import { openInbox } from "./inbox.js";
import { openSettings } from "./settings.js";

// ---- Notifications: the bell -------------------------------------------------------------------------
//
// Only what matters: something needs you (albums waiting in the inbox, a download to check), something
// stopped working, or an update is out. Which kinds show is up to you (Settings → Notifications).
// New ones pop out of the bell for a few seconds; the panel keeps the list.
//
// A pop-up is a moment, not a reminder: each notification pops once, only while it's fresh, and
// leaves by itself. Anything older waits in the panel (the bell's number says how many).

const POP_FOR = 5000; // ms a pop-up stays
const POP_FRESH = 10 * 60; // s: older than this, it's only in the panel
const notif = { lastId: null, items: [], unread: 0, timer: null };
const notifIcon = (kind) => icon(kind === "inbox" ? "inbox" : kind === "update" ? "spark" : kind === "soulseek" ? "slskd" : kind === "warning" || kind === "problem" ? "alert" : "check");

const relTime = (secs) => {
  const d = Math.max(0, Date.now() / 1000 - secs);
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return new Date(secs * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
};

export async function pollNotifications() {
  clearTimeout(notif.timer);
  try {
    // Pop what's new since this browser last looked, at most 3. A browser that doesn't remember
    // (first visit, private mode, cleared storage) pops nothing: it would be the whole backlog,
    // again, every time Codetta is opened.
    let remembered = notif.lastId !== null;
    if (notif.lastId === null) {
      try {
        const seen = localStorage.getItem("codetta-notif-seen");
        remembered = seen !== null;
        notif.lastId = Number(seen) || 0;
      } catch { notif.lastId = 0; }
    }
    const res = await api("GET", `/api/notifications?after_id=${notif.lastId}`);
    const fresh = Date.now() / 1000 - POP_FRESH;
    if (remembered) for (const n of res.items.filter((x) => !x.read && x.time >= fresh).slice(0, 3).reverse()) popNotification(n);
    notif.lastId = res.last_id;
    try { localStorage.setItem("codetta-notif-seen", String(res.last_id)); } catch { /* private mode */ }
    notif.unread = res.unread;
    renderNotifBadge();
    if (!$("#notif-panel").hidden) openNotifications(true);
  } catch { /* offline or signed out: try again later */ }
  if (!document.hidden) notif.timer = setTimeout(pollNotifications, 20000);
}

function renderNotifBadge() {
  $("#notif-count").hidden = !notif.unread;
  $("#notif-count").textContent = notif.unread > 99 ? "99+" : String(notif.unread);
}

function runNotifAction(n) {
  closeNotifications();
  const a = n.action || {};
  if (a.open === "inbox") openInbox();
  else if (a.open === "soulseek") openSoulseek(a.job || null);
  else if (a.open === "about" || a.open === "account") openSettings("about");
  else if (a.open === "settings") openSettings(a.section || null);
  else if (a.open === "news") openNews();
  else if (a.open === "folder" && a.path != null) navigate(a.path);
  api("POST", "/api/notifications/read", { ids: [n.id] }).then((res) => { notif.unread = res.unread; renderNotifBadge(); }).catch(() => {});
}

/** Position the panel and pop-ups under the bell, their corner pointing at it. */
function placeUnderBell(el) {
  const r = $("#notif-btn").getBoundingClientRect();
  // Line its right edge up with the bell, but never past the screen's left edge
  // (on phones the bell sits in from the edge, so the panel slides right).
  const gutter = 12;
  const width = Math.min(isPhone() ? 360 : 380, window.innerWidth - 2 * gutter); // as in app.css
  const right = Math.max(gutter, Math.min(window.innerWidth - r.right - 8, window.innerWidth - width - gutter));
  el.style.top = `${r.bottom + 8}px`;
  el.style.right = `${right}px`;
  el.style.setProperty("--origin-x", `${Math.max(16, window.innerWidth - right - (r.left + r.width / 2))}px`);
}

function popNotification(n) {
  const box = $("#notif-pops");
  placeUnderBell(box);
  const card = h("button", { class: `notif-pop ${n.kind}`, type: "button", onclick: () => { card.remove(); runNotifAction(n); } },
    h("span", { class: "notif-icon" }, notifIcon(n.kind)),
    h("span", { class: "notif-text" }, h("strong", {}, n.title), n.body ? h("span", {}, n.body) : null));
  box.prepend(card);
  while (box.children.length > 3) box.lastChild.remove();
  replay($("#notif-btn"), "ring");
  setTimeout(() => playOut(card, "notif-out", () => card.remove()), POP_FOR);
}

// Left the tab or locked the phone: timers stop there, so a pop-up would still be sitting on the
// screen when you come back. It's in the panel; take it down.
document.addEventListener("visibilitychange", () => { if (document.hidden) $("#notif-pops")?.replaceChildren(); });

export function openNotifications(refreshOnly = false) {
  const panel = $("#notif-panel");
  if (!refreshOnly) $("#notif-pops").replaceChildren(); // the panel has them all
  api("GET", "/api/notifications").then((res) => {
    notif.items = res.items;
    notif.unread = res.unread;
    renderNotifBadge();
    const list = res.items.length
      ? h("ul", { class: "notif-list" }, res.items.map((n) => h("li", {},
        h("button", { class: `notif-item${n.read ? "" : " unread"}`, type: "button", onclick: () => runNotifAction(n) },
          h("span", { class: "notif-icon" }, notifIcon(n.kind)),
          h("span", { class: "notif-text" }, h("strong", {}, n.title), n.body ? h("span", {}, n.body) : null,
            h("time", {}, relTime(n.time)))))))
      : h("p", { class: "notif-empty" }, "Nothing yet. Codetta tells you here when something needs you, like albums waiting in the inbox, or when something stops working.");
    setKids(panel,
      h("div", { class: "notif-head" },
        h("strong", {}, "Notifications"),
        res.items.length ? h("span", { class: "notif-tools" },
          res.unread ? h("button", { class: "link-btn", type: "button", onclick: async () => {
            const r = await api("POST", "/api/notifications/read", {}); notif.unread = r.unread; renderNotifBadge(); openNotifications(true);
          } }, "Mark all read") : null,
          h("button", { class: "link-btn", type: "button", onclick: async () => {
            await api("DELETE", "/api/notifications"); notif.unread = 0; renderNotifBadge(); openNotifications(true);
          } }, "Clear")) : null),
      list);
    if (!refreshOnly && panel.hidden) {
      placeUnderBell(panel);
      $("#notif-backdrop").hidden = false;
      panel.hidden = false;
      replay(panel, "notif-in");
      $("#notif-btn").setAttribute("aria-expanded", "true");
    }
  }).catch((err) => toast(err.message, "error"));
}

export function closeNotifications() {
  const panel = $("#notif-panel");
  if (panel.hidden) return;
  $("#notif-btn").setAttribute("aria-expanded", "false");
  $("#notif-backdrop").hidden = true;
  playOut(panel, "notif-out", () => { panel.hidden = true; });
}

// ---- Status banner -------------------------------------------------------------------------------------------

export function showStatus(status) {
  state.status = status;
  showPreview(status.preview);
  if (!status.music_dir_found) {
    els.banner.replaceChildren(
      h("strong", {}, "Music folder not found"),
      "Codetta is looking for your music at ", h("code", {}, status.music_dir), ". ",
      "Set ", h("code", {}, "CODETTA_MUSIC_DIR"), " to your library, or mount it at ", h("code", {}, "/music"), " in Docker.");
    els.banner.hidden = false;
  } else if (!status.music_dir_writable) {
    els.banner.replaceChildren(
      h("strong", {}, "Read-only library"),
      "Codetta can read your music but can't save changes. Check the folder's permissions (or remove ", h("code", {}, ":ro"), " from the Docker volume).");
    els.banner.hidden = false;
  }
}

/** A build of unreleased code (``preview``, e.g. "preview 1a2b3c4"): a "Preview" tag beside the logo and
 *  after the version, so it's never mistaken for a release. An official build shows neither. */
function showPreview(preview) {
  document.documentElement.toggleAttribute("data-preview", !!preview);
  let tag = $(".preview-tag");
  if (!preview) { tag?.remove(); return; }
  if (!tag) {
    tag = h("span", { class: "preview-tag" }, "Preview");
    $(".brand").after(tag);
  }
  tag.title = `${preview[0].toUpperCase()}${preview.slice(1)}: a build of unreleased changes, not an official release`;
}
