// Last.fm scrobbling (Settings → Listening, shown while Last.fm is on): the owner's API key once, then
// each person connects their own account by approving Codetta on last.fm and coming back.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { isListener, toast } from "./state.js";
import { connectionOn } from "./setup.js";

export const lastfm = { data: null, url: "", changingKey: false };

const lfmOn = () => isListener() || connectionOn("lastfm"); // a listener's own Last.fm isn't behind the owner's switch

export async function loadLastfm() {
  if (!lfmOn()) { lastfm.data = null; return null; }
  try { lastfm.data = await api("GET", "/api/lastfm"); } catch { lastfm.data = null; }
  return lastfm.data;
}

const redraw = (d) => { lastfm.data = d; renderLastfmSettings(); };
const fail = (err) => toast(err.message, "error");

/** The owner's API key and shared secret (last.fm/api/accounts), used for everyone on this server. */
function keyForm(d) {
  const key = h("input", { type: "text", name: "lfm-key", autocomplete: "off", spellcheck: "false", maxlength: "64", placeholder: "32 letters and numbers" });
  const secret = h("input", { type: "password", name: "lfm-secret", autocomplete: "off", maxlength: "64", placeholder: "32 letters and numbers" });
  const form = h("form", { class: "sk-fields" },
    h("label", { class: "field" }, h("span", { class: "field-label" }, "API key"), key),
    h("label", { class: "field" }, h("span", { class: "field-label" }, "Shared secret"), secret),
    h("p", { class: "hint" }, "From your API account at ", h("a", { href: "https://www.last.fm/api/accounts", target: "_blank", rel: "noopener" }, "last.fm/api/accounts"),
      ". Making a new one needs Last.fm Pro, but any key you already have works for scrobbling. Codetta keeps both on this server and never shows the secret again."),
    h("div", { class: "inbox-settings-actions" },
      d.has_app ? h("button", { class: "btn", type: "button", onclick: () => { lastfm.changingKey = false; renderLastfmSettings(); } }, "Cancel") : null,
      h("button", { class: "btn primary", type: "submit" }, "Save key")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("PUT", "/api/lastfm/app", { key: key.value.trim(), secret: secret.value.trim() });
      lastfm.changingKey = false;
      redraw(res);
      toast("Last.fm key saved", "success");
    } catch (err) { fail(err); }
  });
  return form;
}

/** Connected, waiting for the person's yes on last.fm, or a button to start. */
function account(d) {
  if (d.connected) {
    return h("div", { class: "sk-check" },
      d.error ? h("div", { class: "error-box" }, d.error) : h("p", { class: "sk-ok" }, icon("check"), `Scrobbling to ${d.user_name || "Last.fm"}`),
      h("p", { class: "hint" }, [d.sent ? `${d.sent} sent since Codetta started.` : "", d.pending ? ` ${d.pending} waiting to be sent.` : ""].join("").trim()
        || "What you play in Codetta and your music apps is added to your Last.fm profile."),
      h("div", { class: "inbox-settings-actions" },
        h("button", { class: "btn", type: "button", onclick: async () => {
          try { redraw(await api("DELETE", "/api/lastfm")); toast("Last.fm disconnected"); } catch (err) { fail(err); }
        } }, "Disconnect")));
  }
  const start = h("button", { class: "btn primary", type: "button", onclick: async () => {
    start.disabled = true;
    try {
      const res = await api("POST", "/api/lastfm/connect");
      lastfm.url = res.url;
      redraw(res);
    } catch (err) { fail(err); start.disabled = false; }
  } }, "Connect Last.fm");
  if (!d.waiting || !lastfm.url) {
    return h("div", { class: "sk-fields" },
      h("p", { class: "hint" }, "Connect your Last.fm account: Last.fm asks you to allow Codetta, then you come back here."),
      h("div", { class: "inbox-settings-actions" }, start));
  }
  // Step two: approve on last.fm (a link the person taps, so no browser blocks it), then come back.
  const done = h("button", { class: "btn primary", type: "button", onclick: async () => {
    done.disabled = true;
    try {
      const res = await api("POST", "/api/lastfm/finish");
      lastfm.url = "";
      redraw(res);
      toast(`Scrobbling to ${res.user_name || "Last.fm"}`, "success");
    } catch (err) { fail(err); done.disabled = false; }
  } }, "I've allowed it");
  return h("div", { class: "sk-fields" },
    h("ol", { class: "lfm-steps" },
      h("li", {}, h("a", { href: lastfm.url, target: "_blank", rel: "noopener" }, "Open Last.fm"), " and allow Codetta to use your account."),
      h("li", {}, "Come back here and tap “I've allowed it”.")),
    h("div", { class: "inbox-settings-actions" }, start, done));
}

export function renderLastfmSettings() {
  const box = $("#lastfm-box");
  if (!box) return;
  const d = lastfm.data;
  if (!lfmOn() || !d) { box.replaceChildren(); return; }
  const owner = !isListener();
  const parts = [h("h3", { class: "field-label sk-head" }, "Last.fm scrobbling")];
  if (!d.has_app) {
    parts.push(owner ? keyForm(d) : h("p", { class: "hint" }, "Last.fm isn't set up on this Codetta yet: its owner adds a Last.fm API key first."));
  } else if (owner && lastfm.changingKey) {
    parts.push(keyForm(d));
  } else {
    parts.push(account(d));
    if (owner && !d.app_locked) {
      parts.push(h("button", { class: "link-btn lfm-key-change", type: "button", onclick: () => { lastfm.changingKey = true; renderLastfmSettings(); } },
        "Change the API key"));
    } else if (owner) parts.push(h("p", { class: "conn-lock" }, "API key set on the server by CODETTA_LASTFM_API_KEY."));
  }
  setKids(box, h("div", { class: "sk-settings" }, ...parts));
}
