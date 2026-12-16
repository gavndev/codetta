// Settings → Backup: download a backup of everything that makes this Codetta yours, or restore one
// (routes/backup.py). The owner's only.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, ask, h, icon, setKids, working } from "./dom.js";
import { api } from "./api.js";
import { toast } from "./state.js";
import { currentLanguage, t as tr } from "./i18n.js";

const day = (seconds) => new Date(seconds * 1000).toLocaleDateString(currentLanguage(), { day: "numeric", month: "long", year: "numeric" });

async function download(btn) {
  await working(btn, async () => {
    let res;
    try { res = await fetch("/api/backup/download"); } catch {
      toast("Can't reach the Codetta server. Check your connection and try again.", "error");
      return;
    }
    if (!res.ok) {
      let msg = tr("Couldn't make the backup ({status}).", { status: res.status });
      try { msg = (await res.json()).detail || msg; } catch { /* not JSON */ }
      toast(msg, "error");
      return;
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || "codetta-backup.zip";
    const url = URL.createObjectURL(await res.blob());
    const a = h("a", { href: url, download: name, hidden: true });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    toast("Backup downloaded", "success");
  });
}

function pickFile() {
  return new Promise((resolve) => {
    const input = h("input", { type: "file", accept: ".zip,application/zip", hidden: true });
    input.addEventListener("change", () => { resolve(input.files[0] || null); input.remove(); });
    input.addEventListener("cancel", () => { resolve(null); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

/** After a restore: Codetta starts again with the backup in place. Wait for it, then load the page afresh. */
async function waitForRestart(box) {
  setKids(box, h("div", { class: "set-pad set-backup" },
    h("p", {}, h("span", { class: "spinner", "aria-hidden": "true" }), " ", "Codetta is restarting with your backup…")));
  await new Promise((r) => setTimeout(r, 2500));
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch("/api/health", { cache: "no-store" });
      if (res.ok) { location.reload(); return; }
    } catch { /* still starting */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  setKids(box, h("div", { class: "set-pad set-backup" },
    h("p", {}, "Codetta hasn't come back yet. Restart it yourself to finish restoring; your backup goes in as it starts.")));
}

export async function backupSettings() {
  let d = await api("GET", "/api/backup");
  const box = () => $("#set-backup");
  const redraw = () => setKids(box(), draw());

  const choose = async (e) => {
    const btn = e.currentTarget;
    const file = await pickFile();
    if (!file) return;
    await working(btn, async () => {
      let res;
      try {
        res = await fetch("/api/backup/restore", { method: "PUT", headers: { "Content-Type": "application/zip" }, body: file });
      } catch {
        toast("Can't reach the Codetta server. Check your connection and try again.", "error");
        return;
      }
      let data = null;
      try { data = await res.json(); } catch { /* not JSON */ }
      if (!res.ok) { toast(typeof data?.detail === "string" ? data.detail : tr("Couldn't upload it ({status}).", { status: res.status }), "error"); return; }
      d = data;
    });
    redraw();
  };
  const cancel = (e) => working(e.currentTarget, async () => {
    try { d = await api("DELETE", "/api/backup/restore"); } catch (err) { toast(err.message, "error"); }
    redraw();
  });
  const restore = async (e) => {
    const btn = e.currentTarget;
    if (!await ask({ title: "Restore this backup?",
      message: "Codetta restarts with the backup's accounts, settings, favourites, plays and playlists. What's here now is put aside in the backups folder, not lost. Everyone signs in again, with the passwords from the backup.",
      confirmLabel: "Restore and restart", danger: true })) return;
    await working(btn, async () => {
      try { await api("POST", "/api/backup/restore"); } catch (err) { toast(err.message, "error"); return; }
      await waitForRestart(box());
    });
  };

  function draw() {
    const p = d.pending;
    const last = d.last_restore;
    return h("div", { class: "set-pad set-backup" },
      h("h4", { class: "set-subgroup" }, "Back up"),
      h("p", {}, "One file with everything that makes this Codetta yours: your account and everyone in your household, favourites, plays, playlists and mixes, connections, presets and settings. Your music isn't in it: back that up on its own."),
      h("p", { class: "hint" }, "It holds your connections' keys and passwords, so keep it somewhere private."),
      h("div", { class: "set-inline set-backup-actions" },
        h("button", { class: "btn primary", type: "button", onclick: (e) => download(e.currentTarget) }, icon("download"), "Download a backup")),
      h("h4", { class: "set-subgroup" }, "Restore"),
      p ? [
        h("p", {}, tr("A backup made on {date} by Codetta {version} is ready to restore.", { date: day(p.made), version: p.app_version || "?" })),
        p.has_account === false ? h("p", { class: "hint" }, "It has no account in it, so your sign-in here stays as it is.") : null,
        h("div", { class: "set-inline set-backup-actions" },
          h("button", { class: "btn danger", type: "button", onclick: restore }, icon("undo"), "Restore and restart"),
          h("button", { class: "btn", type: "button", onclick: cancel }, "Cancel")),
      ] : [
        h("p", {}, "Bring back a backup on this Codetta: after moving to a new server, or when something went wrong. What's here now is put aside first, not lost."),
        h("div", { class: "set-inline set-backup-actions" },
          h("button", { class: "btn", type: "button", onclick: choose }, icon("upload"), "Choose a backup…")),
      ],
      last ? h("p", { class: "hint" }, tr("Restored on {date} from a backup made on {made}. The settings from before are in {folder} in Codetta's config folder.",
        { date: day(last.restored), made: last.made ? day(last.made) : "?", folder: `backups/${last.previous}` })) : null);
  }
  return draw();
}
