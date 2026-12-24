// The inbox and Soulseek through slskd.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, closeDialog, dragScroll, h, icon, openDialog, restoreWorking, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { t as tr } from "./i18n.js";
import { plural, toast, isListener } from "./state.js";
import { folderCache, navigate } from "./browse.js";
import { openSoulseek } from "./search.js";
import { folderCovers } from "./tools.js";
import { refreshActivity } from "./activity.js";
import { connectionOn, inboxLabel, inboxSettingsFields, readInboxFields } from "./setup.js";
import { mbMeta, mbThumb, openMusicBrainzFor, sourceBadge } from "./musicbrainz.js";
import { pollNotifications } from "./notifications.js";
import { pickImport } from "./files.js";
import { openSettings } from "./settings.js";

// ---- Inbox: new music waiting to be filed -------------------------------------------------------------

const inboxState = { data: null, timer: null, settingsOpen: false, tab: "" }; // tab: the status shown on its own ("" = everything)
const INBOX_LABELS = {
  downloading: "Still arriving", waiting: "Waiting", matching: "Looking up…", ready: "Ready", review: "Not sure", nomatch: "Not found",
  local: "Files by its tags", filed: "Filed", skipped: "Skipped", error: "Problem",
};
// The tabs, in the order an album goes through them (#61).
const INBOX_TABS = ["downloading", "waiting", "matching", "review", "nomatch", "local", "ready", "error", "filed", "skipped"];
const inboxPending = (d) => (d?.groups || []).filter((g) => !["filed", "skipped"].includes(g.status)).length;
// "2 albums and 3 songs": a loose download is one song, not an album.
const inboxWaitingText = (d) => {
  const left = (d?.groups || []).filter((g) => !["filed", "skipped"].includes(g.status));
  const songs = left.filter((g) => g.files === 1).length;
  return [left.length - songs ? plural(left.length - songs, "album") : "", songs ? plural(songs, "song") : ""].filter(Boolean).join(` ${tr("and")} `);
};

export async function refreshInboxBadge(data = null) {
  if (isListener()) return; // the inbox is the owner's
  try { data = data || await api("GET", "/api/inbox"); } catch { return; }
  inboxState.data = data;
  const n = inboxPending(data);
  $("#inbox-btn").hidden = false; // always reachable: with no folder yet, it opens the setup
  $("#inbox-count").hidden = !n;
  $("#inbox-count").textContent = n > 99 ? "99+" : String(n);
}

export async function openInbox({ keepTab = false } = {}) {
  if (!keepTab) inboxState.tab = "";
  openDialog($("#inbox-dialog"));
  setKids($("#inbox-body"), h("p", { class: "loading" }, "Looking in your inbox…"));
  setKids($("#inbox-foot"));
  await loadInbox();
}

/** Settings → Inbox: the folder, automatic filing, watching and moving, saved with a button. */
export async function inboxSettings() {
  let d, root;
  try { [d, root] = await Promise.all([api("GET", "/api/inbox"), api("GET", "/api/browse?path=").catch(() => ({ folders: [] }))]); }
  catch (err) { return h("p", { class: "error-box" }, err.message); }
  const form = h("form", { class: "inbox-settings set-pad" },
    h("p", { class: "hint set-lead" }, "The folder new music lands in (downloads, rips). Codetta finds each album on MusicBrainz and files it into your music folder."),
    inboxSettingsFields(d.settings, root.folders, d.external),
    h("div", { class: "set-actions" }, h("button", { class: "btn primary", type: "submit" }, "Save")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      inboxState.data = await api("PUT", "/api/inbox/settings", readInboxFields(form));
      refreshInboxBadge(inboxState.data);
      toast("Saved", "success");
    } catch (err) { toast(err.message, "error"); }
  });
  return form;
}

export async function loadInbox() {
  clearTimeout(inboxState.timer);
  try {
    inboxState.data = await api("GET", "/api/inbox");
  } catch (err) {
    setKids($("#inbox-body"), h("div", { class: "error-box" }, err.message));
    return;
  }
  // Only redraw when something changed: a redraw rebuilds the list under your finger.
  const seen = JSON.stringify(inboxState.data);
  if (seen !== inboxState.drawn || $("#inbox-body .loading")) renderInbox();
  // Keep it fresh while lookups run (and, more slowly, while downloads arrive) and the sheet is open.
  if ($("#inbox-dialog").open && (inboxState.data.running || inboxState.data.downloading)) {
    const live = inboxState.data.groups.some((g) => g.transfer); // a progress bar to keep moving
    inboxState.timer = setTimeout(loadInbox, inboxState.data.running ? 1500 : live ? 3000 : 15000);
  }
}

async function inboxAction(url, body, done, el = null) {
  try {
    const res = await working(el, () => api("POST", url, body));
    if (!res) return;
    inboxState.data = res.inbox || res;
    if (done) done(res);
    renderInbox();
    folderCache.clear(); folderCovers.clear();
    refreshActivity();
    if (inboxState.data.running) inboxState.timer = setTimeout(loadInbox, 1500);
    setTimeout(pollNotifications, 2000);
  } catch (err) {
    toast(err.message, "error");
  }
}

function reviewInboxGroup(g) {
  const top = $("#inbox-body").scrollTop;
  closeDialog($("#inbox-dialog"));
  openMusicBrainzFor({ body: { paths: g.paths }, label: `“${g.title || g.key.split("/").pop()}”` }, {
    release: g.release?.id, recordings: g.recordings, genres: !!inboxState.data?.settings.genres,
    // Written, or backed out of: the Inbox comes back where you left it, for the next album.
    onClose: async () => { await openInbox({ keepTab: true }); $("#inbox-body").scrollTop = top; },
    onWritten: async (release) => {
      // The Inbox comes back by itself first (onClose): the question goes on top of it.
      for (let i = 0; g.owned?.same && i < 40 && !$("#inbox-dialog").open; i++) await new Promise((r) => setTimeout(r, 50));
      const replace = !!g.owned?.same && await askReplace(g, { keepBoth: true });
      if (replace === null) return; // neither: it stays in the inbox, with its new tags
      inboxAction("/api/inbox/accept", { key: g.key, release, tagged: true, replace }, (res) =>
        (res.moved_to || res.status !== "filed" ? toastOne(res) : toast("Tagged", "success")));
    },
  });
}

const HAVE_IT = "You already have this one. Replace it, or keep both."; // routes/inbox.py's note: the chips and buttons say it

/** "MP3 320 → FLAC": what replacing it would change, for the better or not. */
const copyChip = (q) => (q && q.verdict !== "same" ? h("span", { class: `inbox-chip copy-${q.verdict}` },
  { better: "Better quality", worse: "Lower quality", other: "Another format" }[q.verdict], h("span", { class: "copy-what", translate: "no" }, ` ${q.old} → ${q.new}`)) : null);

/** Before the new copy takes the place of the one you have: both side by side, and what happens to what's
 *  yours. true: replace it. false: the second button. null: neither. */
function askReplace(g, { keepBoth = false } = {}) {
  const { quality: q, folder, tracks, only_old: gone } = g.owned;
  const row = (label, songs, what) => h("div", { class: "copy-row" }, h("dt", {}, label), h("dd", {}, plural(songs, "song"), what ? h("span", { translate: "no" }, ` · ${what}`) : null));
  return ask({
    title: q?.verdict === "worse" ? "Replace it with a lower quality?" : keepBoth ? "You already have this album" : "Replace the album you have?",
    danger: q?.verdict === "worse",
    details: h("div", { class: "copy-ask" },
      h("dl", {}, row("In your library", tracks, q?.old), row("The new one", g.files, q?.new)),
      gone ? h("p", { class: "copy-gone" }, gone === 1 ? "1 song you have isn't in the new copy. It would go too." : `${gone.toLocaleString()} songs you have aren't in the new copy. They would go too.`) : null,
      h("p", { class: "confirm-msg" }, "Favourites, play counts and playlists move to the new songs, for everyone."),
      h("p", { class: "confirm-msg" }, "The old copy is kept for 30 days. Activity can put it back."),
      h("p", { class: "copy-where", dir: "auto", translate: "no" }, folder)),
    confirmLabel: "Replace", cancelLabel: keepBoth ? "Keep both" : "Cancel",
  });
}

const toastOne = (res) => toast(res.status !== "filed" ? res.note : res.replaced ? tr("Replaced. The new copy is in {folder}.", { folder: res.moved_to })
  : `Filed in ${res.moved_to || "your library"}`, res.status === "filed" ? "success" : "error");

/** How "File all" went. Some may be left for another try (MusicBrainz had a hiccup): that's said, with why. */
export function toastFiled(res) {
  const filed = plural(res.filed, "album"), left = res.waiting || 0, look = res.total - res.filed - left;
  if (left) toast(tr("Filed {filed}. {left} left to try again: {why}", { filed, left: left.toLocaleString(), why: res.why }), res.filed ? undefined : "error");
  else toast(look <= 0 ? `Filed ${filed}` : look === 1 ? `Filed ${filed} (1 needs a look)` : `Filed ${filed} (${look} need a look)`, "success");
}

/** "All 40 · Not sure 3 · Ready 12 · Problem 1": one tab per group that has something in it. The one you're on
 *  stays when its last album leaves, so the list never jumps to another under your finger. */
function inboxTabs(groups) {
  const counts = new Map();
  for (const g of groups) counts.set(g.status, (counts.get(g.status) || 0) + 1);
  if (counts.size < 2 && !inboxState.tab) return null;
  const tab = (status, label, n) => h("button", { type: "button", "aria-pressed": String(inboxState.tab === status), "data-tab": status, onclick: () => {
    if (inboxState.tab === status) return;
    inboxState.tab = status;
    renderInbox();
    $("#inbox-body").scrollTop = 0;
    // Once it's laid out, in the reader's language: the labels change length.
    requestAnimationFrame(() => $("#inbox-body .inbox-tabs [aria-pressed=true]")?.scrollIntoView({ block: "nearest", inline: "center" }));
  } }, h("span", {}, label), " ", h("span", { class: "inbox-tab-n" }, n.toLocaleString()));
  return dragScroll(h("div", { class: "order-toggle inbox-tabs", role: "group", "aria-label": "Show one group at a time" },
    tab("", "All", groups.length),
    INBOX_TABS.filter((s) => counts.has(s) || s === inboxState.tab).map((s) => tab(s, INBOX_LABELS[s], counts.get(s) || 0))));
}

function renderInbox() {
  const d = inboxState.data;
  inboxState.drawn = JSON.stringify(d);
  const body = $("#inbox-body");
  refreshInboxBadge(d);
  if (!d.settings.folder || !d.folder_exists || inboxState.settingsOpen) {
    api("GET", "/api/browse?path=").catch(() => ({ folders: [] })).then((root) => {
      const form = h("form", { class: "inbox-settings" },
        h("p", { class: "mb-lead" }, d.settings.folder && !d.folder_exists
          ? `The inbox folder (${inboxLabel(d.settings.folder)}) isn't there any more${d.settings.folder.startsWith("@") ? ": is it still mounted?" : "."} Choose another.`
          : "Pick the folder new music lands in (downloads, rips). Codetta finds each album and files it into your music folder with your folder pattern."),
        inboxSettingsFields(d.settings, root.folders, d.external),
        h("div", { class: "inbox-settings-actions" },
          d.settings.folder && d.folder_exists ? h("button", { class: "btn", type: "button", onclick: () => { inboxState.settingsOpen = false; renderInbox(); } }, "Cancel") : null,
          h("button", { class: "btn primary", type: "submit", disabled: !d.settings.folder }, "Save")));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          inboxState.data = await api("PUT", "/api/inbox/settings", readInboxFields(form));
          inboxState.settingsOpen = false;
          renderInbox();
          if (inboxState.data.running) inboxState.timer = setTimeout(loadInbox, 1500);
        } catch (err) { toast(err.message, "error"); }
      });
      setKids(body, form);
      setKids($("#inbox-foot"), h("span", { class: "spacer" }), h("button", { class: "btn", type: "button", "data-close": true }, "Close"));
    });
    return;
  }
  const ready = d.groups.filter((g) => g.status === "ready");
  const problems = d.groups.filter((g) => g.status === "error");
  if (!d.groups.length) inboxState.tab = "";
  const shown = inboxState.tab ? d.groups.filter((g) => g.status === inboxState.tab) : d.groups;
  const oldTabs = $(".inbox-tabs", body); // a redraw keeps the row where it was swiped to, and the keyboard's place
  const tabsAt = oldTabs?.scrollLeft || 0;
  const tabFocus = oldTabs?.contains(document.activeElement) ? document.activeElement.dataset.tab : null;
  const pending = inboxPending(d);
  const item = (g) => {
    const name = g.title || g.key.split("/").pop();
    const actions = [];
    const btn = (label, onclick, primary = false, act = null) => h("button", { class: `btn small${primary ? " primary" : ""}`, type: "button", onclick,
      "data-act": act ? `${act}:${g.key}` : null }, label);
    const accept = (e) => inboxAction("/api/inbox/accept", { key: g.key }, toastOne, e?.currentTarget);
    if (g.owned?.same && ["ready", "review", "nomatch", "local"].includes(g.status)) { // you have it: which one stays?
      const better = g.owned.quality?.verdict === "better"; // only then is replacing it the obvious thing to do
      const replace = btn("Replace…", async (e) => {
        const el = e.currentTarget;
        if (await askReplace(g)) inboxAction("/api/inbox/accept", { key: g.key, replace: true }, toastOne, el);
      }, better, "replace");
      const review = g.status === "local" ? null : btn(g.status === "nomatch" ? "Search" : "Review", () => reviewInboxGroup(g), !better);
      actions.push(...(better ? [replace, btn("Keep both", accept, false, "accept"), review] : [review, btn("Keep both", accept, false, "accept"), replace]));
    } else if (g.status === "ready") actions.push(btn("File", accept, true, "accept"), btn("Review", () => reviewInboxGroup(g)));
    else if (g.status === "review") actions.push(btn("Review", () => reviewInboxGroup(g), true), btn("Use this match", accept, false, "accept"));
    else if (g.status === "nomatch") actions.push(btn("Search", () => reviewInboxGroup(g), true), btn("Keep its own tags", accept, false, "accept"));
    else if (g.status === "local") actions.push(btn("File", accept, true, "accept"));
    else if (g.status === "error") actions.push(btn("Try again", (e) => inboxAction("/api/inbox/rematch", { key: g.key }, null, e.currentTarget), false, "rematch"), d.online ? btn("Review", () => reviewInboxGroup(g)) : null);
    else if (g.status === "skipped") actions.push(btn("Look again", (e) => inboxAction("/api/inbox/rematch", { key: g.key }, null, e.currentTarget), false, "rematch"));
    else if (g.status === "filed" && g.dest) actions.push(btn("Open", () => { closeDialog($("#inbox-dialog")); navigate(g.dest); }));
    if (g.status === "filed") {
      actions.push(h("button", { class: "link-btn inbox-skip", type: "button", title: "Take it off this list (the album stays in your library)", "data-act": `dismiss:${g.key}`,
        onclick: (e) => inboxAction("/api/inbox/dismiss", { key: g.key }, null, e.currentTarget) }, "Dismiss"));
    }
    if (["ready", "review", "nomatch", "local", "error"].includes(g.status)) {
      actions.push(h("button", { class: "link-btn inbox-skip", type: "button", "data-act": `skip:${g.key}`, onclick: (e) => inboxAction("/api/inbox/skip", { key: g.key }, null, e.currentTarget) }, "Skip"));
    }
    if (g.status !== "filed" && g.status !== "matching") {
      actions.push(h("button", { class: "link-btn inbox-skip danger-text", type: "button", "data-act": `remove:${g.key}`, onclick: async (e) => {
        const el = e.currentTarget;
        if (await ask({ title: `Remove “${name}” from the inbox?`, danger: true, confirmLabel: "Move to Recently deleted",
          message: g.files === 1 ? "Its 1 file goes to Recently deleted for 30 days. Activity can put it back."
            : `Its ${plural(g.files, "file")} go to Recently deleted for 30 days. Activity can put them back.` })) {
          inboxAction("/api/inbox/remove", { key: g.key }, () => toast(`Removed “${name}”. Undo is in Activity.`, "success"), el);
        }
      } }, "Remove"));
    }
    const rel = g.release;
    const pick = !!g.owned?.same && g.note === HAVE_IT; // found for certain, and you have it: "Not sure" would be wrong
    // The release's cover, or (still in the inbox) the one in the files themselves.
    const own = g.status !== "filed" && g.paths?.length ? `/api/art?path=${encodeURIComponent(g.paths[0])}&size=250` : null; // a thumbnail, not the original
    return h("div", { class: `inbox-item ${g.status}` },
      rel?.id && d.online ? mbThumb(rel.id, 250, own) : mbThumb(null, 250, own),
      h("div", { class: "inbox-main" },
        h("div", { class: "inbox-title", dir: "auto" }, name, g.artist ? h("span", { class: "inbox-artist" }, ` · ${g.artist}`) : null),
        h("div", { class: "mb-cand-meta" }, [rel ? mbMeta(rel) : "", tr("{files} in {folder}", { files: plural(g.files, "file"), folder: inboxLabel(g.key) })].filter(Boolean).join("\u00a0· ")),
        h("div", { class: "inbox-status" },
          h("span", { class: `inbox-chip ${g.status}` }, pick ? "You choose" : INBOX_LABELS[g.status] || g.status, g.score != null && g.status !== "filed" ? ` · ${g.score}%` : ""),
          g.status !== "filed" ? sourceBadge(rel) : null,
          g.note && !g.transfer && !pick ? h("span", { class: "inbox-note" }, g.note) : null,
          g.owned ? h("button", { class: "inbox-chip owned", type: "button", title: `Open ${g.owned.folder}`,
            onclick: () => { closeDialog($("#inbox-dialog")); navigate(g.owned.folder); } },
          `Already in your library (${plural(g.owned.tracks, "song")})`) : null,
          copyChip(g.owned?.quality)),
        g.transfer ? progressBar(g.transfer.progress, [
          `${g.transfer.finished} of ${plural(g.transfer.files, "file")}`, etaText(g.transfer.eta)].filter(Boolean).join("\u00a0· ")) : null),
      h("div", { class: "inbox-actions" }, actions));
  };
  // One entry that can't be drawn must never hide the rest of the inbox (#4): show it plainly instead.
  const safeItem = (g) => {
    try { return item(g); } catch (err) {
      console.error("Inbox: couldn't show", g.key, err);
      return h("div", { class: `inbox-item ${g.status}` }, h("div", { class: "inbox-main" },
        h("div", { class: "inbox-title", dir: "auto" }, g.title || inboxLabel(g.key)),
        h("div", { class: "mb-cand-meta" }, `${plural(g.files, "file")} in ${inboxLabel(g.key)}`)));
    }
  };
  setKids(body,
    h("div", { class: "inbox-head" },
      h("p", { class: "mb-lead" }, d.groups.length
        ? [pending ? tr("{x} waiting in {folder}.", { x: inboxWaitingText(d), folder: tr(inboxLabel(d.settings.folder)) }) : tr("All caught up in {folder}.", { folder: tr(inboxLabel(d.settings.folder)) }),
          d.downloading ? tr("{x} still arriving: Codetta waits until the download finishes.", { x: plural(d.downloading, "album") }) : "",
          d.settings.auto ? tr("Confident matches are filed automatically.") : ""].filter(Boolean).join(" ")
        : `Nothing new in ${inboxLabel(d.settings.folder)}. When an album lands there, it shows up here.`),
      h("div", { class: "inbox-tools" },
        h("button", { class: "btn small with-icon", type: "button", onclick: pickImport }, icon("upload"), "Import"),
        skReady() ? h("button", { class: "btn small with-icon", type: "button", onclick: () => { closeDialog($("#inbox-dialog")); openSoulseek(); } },
          icon("slskd"), "Soulseek") : null,
        h("button", { class: "btn small with-icon", type: "button", onclick: () => { closeDialog($("#inbox-dialog")); openSettings("inbox"); } },
          icon("gear"), "Settings"))),
    inboxTabs(d.groups),
    inboxState.tab && !shown.length ? h("p", { class: "inbox-tab-empty" }, "Nothing here right now.") : null,
    shown.length ? h("div", { class: "inbox-list" }, shown.flatMap((g, i) => {
      const filed = d.groups.filter((x) => x.status === "filed");
      // Filed albums come last: a small heading before the first, with Dismiss all.
      const first = g.status === "filed" && (i === 0 || shown[i - 1].status !== "filed");
      return first ? [h("div", { class: "inbox-filed-head" }, h("span", {}, `Filed (${filed.length})`),
        filed.length > 1 ? h("button", { class: "link-btn", type: "button", "data-act": "dismiss-all",
          onclick: (e) => inboxAction("/api/inbox/dismiss-all", {}, () => toast(`Dismissed ${plural(filed.length, "filed album")}`, "success"), e.currentTarget) }, "Dismiss all") : null),
        safeItem(g)] : [safeItem(g)];
    })) : null);
  const tabs = $(".inbox-tabs", body);
  if (tabs) tabs.scrollLeft = tabsAt;
  if (tabFocus != null) tabs?.querySelector(`[data-tab="${tabFocus}"]`)?.focus({ preventScroll: true });
  // The button for what's in front of you: on its own tab, a problem's is "Try again".
  const retry = inboxState.tab === "error" && problems.length;
  const file = ready.length && ["", "ready"].includes(inboxState.tab);
  setKids($("#inbox-foot"),
    h("button", { class: "btn", type: "button", "data-act": "check-inbox", onclick: (e) => working(e.currentTarget, loadInbox) }, "Check again"),
    h("span", { class: "spacer" }),
    retry ? h("button", { class: "btn primary", type: "button", "data-act": "retry-problems",
      onclick: (e) => inboxAction("/api/inbox/retry-problems", {}, null, e.currentTarget) }, `Try again on ${plural(problems.length, "problem")}`)
      : file ? h("button", { class: "btn primary", type: "button", "data-act": "accept-ready", onclick: (e) => inboxAction("/api/inbox/accept-ready", {}, (res) =>
      toastFiled(res), e.currentTarget) },
      `File ${plural(ready.length, "confident match", "confident matches")}`) : h("button", { class: "btn", type: "button", "data-close": true }, "Close"));
  restoreWorking(body, $("#inbox-foot"));
}

// ---- Soulseek through slskd ---------------------------------------------------------------------------
//
// "!slskd" in the search bar turns into a chip; Enter then asks the user's own slskd.
// Codetta downloads the best copy into the inbox, and the Soulseek sheet asks
// whether to keep it (or blocklist it and try the next one).

export const sk = { data: null, timer: null, focus: null, picking: null, form: null, shown: {}, sel: {} };
export const SK_LABELS = {
  searching: "Searching", choosing: "Pick a source", downloading: "Downloading", fetched: "Downloaded", arrived: "Matching", imported: "Imported",
  nothing: "Nothing found", failed: "Couldn't get it", cancelled: "Cancelled",
};
export const SK_ACTIVE = ["searching", "choosing", "downloading", "fetched"];
export const skReady = () => connectionOn("slskd") && !!sk.data?.configured;
/** "about 3 min left" from seconds (null: not known yet). */
export const etaText = (s) => {
  if (s == null) return "";
  if (s < 60) return "less than a minute left";
  const m = Math.round(s / 60); // whole minutes first: never "1 h 60 min"
  if (m < 60) return `about ${m} min left`;
  return m % 60 ? `about ${Math.floor(m / 60)} h ${m % 60} min left` : `about ${m / 60} h left`;
};

/** A thin download bar with "62% · about 3 min left" under it. */
export function progressBar(fraction, extra = "") {
  const pct = Math.round(fraction * 100);
  const bar = h("div", { class: "sk-progress", role: "progressbar", "aria-label": "Download progress",
    "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) }, h("span", {}));
  bar.firstChild.style.width = `${Math.max(2, pct)}%`;
  return h("div", { class: "dl-progress" }, bar, h("span", { class: "dl-progress-text" }, [`${pct}%`, extra].filter(Boolean).join("\u00a0· ")));
}

export const skSize = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);

export async function loadSlskd() {
  try { sk.data = await api("GET", "/api/slskd"); } catch { sk.data = null; }
  return sk.data;
}
