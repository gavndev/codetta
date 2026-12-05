// Phone notifications: Codetta's notifications on your phone through ntfy, Gotify or a webhook
// (Settings → Notifications → On your phone).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, icon, setKids } from "./dom.js";
import { api } from "./api.js";
import { toast } from "./state.js";
import { connectionOn, loadConnections } from "./setup.js";

const SERVICES = [["ntfy", "ntfy"], ["gotify", "Gotify"], ["webhook", "Webhook"]];
const KIND_LABELS = {
  inbox: "Inbox albums waiting for you",
  soulseek: "Soulseek downloads",
  problem: "When something stops working",
  update: "New versions of Codetta",
};

const randomTopic = () => `codetta-${Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => "abcdefghijkmnpqrstuvwxyz23456789"[b % 32]).join("")}`;

const ago = (t) => {
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
};

// The bell's own choices (above): a kind switched off there isn't made at all, so it can't reach the phone either.
let bell = {};
let kindRows = new Map();

const showBell = (k) => {
  const row = kindRows.get(k);
  if (!row) return;
  const off = bell[k] === false;
  row.cb.disabled = off;
  row.label.classList.toggle("off", off);
  row.note.hidden = !off;
};

export function bellChanged(on) {
  Object.assign(bell, on);
  for (const k of kindRows.keys()) showBell(k);
}

export async function pushSettings() {
  let d;
  [d, { on: bell }] = await Promise.all([api("GET", "/api/push"), api("GET", "/api/notifications/settings")]);
  const redraw = () => setKids($("#set-push"), draw());

  const draw = () => {
    const sw = h("input", { type: "checkbox", role: "switch", checked: d.enabled, disabled: !!d.locked_by });
    sw.addEventListener("change", async () => {
      try {
        await api("PUT", "/api/connections", { enabled: { push: sw.checked } });
        await loadConnections();
        d = await api("GET", "/api/push");
      } catch (err) { toast(err.message, "error"); sw.checked = !sw.checked; return; }
      redraw();
    });
    const head = h("label", { class: "switch-row set-row", "data-keys": "phone push ntfy gotify webhook discord slack notifications mobile lock screen" },
      h("span", { class: "switch-text" },
        h("span", { class: "switch-title" }, "Send to your phone"),
        h("span", { class: "switch-sub" }, d.locked_by ? `Set on the server (${d.locked_by}).`
          : "Notifications on your lock screen through ntfy (free app, no account needed), Gotify or a webhook, even with Codetta closed.")),
      sw);
    if (!d.enabled) return [head];
    return [head, form()];
  };

  const form = () => {
    let service = d.service;
    const fieldsBox = h("div", { class: "push-fields" });
    const inputs = {};
    const input = (name, attrs) => (inputs[name] = h("input", { name: `push-${name}`, type: "text", maxlength: "500", autocomplete: "off",
      spellcheck: "false", autocapitalize: "off", ...attrs }));
    const field = (label, el, hint) => h("label", { class: "field" }, h("span", { class: "field-label" }, label), el, hint ? h("span", { class: "hint" }, hint) : null);
    const drawFields = () => {
      for (const k of Object.keys(inputs)) delete inputs[k];
      const same = service === d.service;
      const tokenPlaceholder = (fallback) => (same && d.has_token ? "Saved (type a new one to change it)" : fallback);
      if (service === "ntfy") {
        setKids(fieldsBox,
          field("Topic", input("topic", { value: (same && d.topic) || randomTopic() }),
            "In the ntfy app, tap + and subscribe to this topic. Anyone who knows its name can read it on ntfy.sh, so keep it hard to guess."),
          field("Server", input("url", { inputmode: "url", value: same ? d.url : "", placeholder: "https://ntfy.sh" }), "Leave empty for ntfy.sh, or use your own ntfy server."),
          field("Access token", input("token", { type: "password", placeholder: tokenPlaceholder("Only if your ntfy server needs one") })));
      } else if (service === "gotify") {
        setKids(fieldsBox,
          field("Server address", input("url", { inputmode: "url", value: same ? d.url : "", placeholder: "http://gotify:8080" })),
          field("Application token", input("token", { type: "password", placeholder: tokenPlaceholder("From Gotify: Apps → Create application") })));
      } else {
        setKids(fieldsBox,
          field("Webhook address", input("url", { type: "password", inputmode: "url",
            placeholder: same && d.webhook_site ? `Saved: ${d.webhook_site} (type a new one to change it)` : "https://…" }),
            "Codetta posts JSON with title and message, plus text and content fields, so Discord, Slack, Mattermost and Home Assistant webhooks work as they are."));
      }
    };
    const picker = h("div", { class: "segmented set-seg", role: "radiogroup", "aria-label": "Service" });
    const drawPicker = () => setKids(picker, SERVICES.map(([id, label]) => h("button", {
      type: "button", role: "radio", "aria-checked": String(id === service), class: id === service ? "active" : "",
      onclick: () => { service = id; drawPicker(); drawFields(); },
    }, label)));
    drawPicker();
    drawFields();

    const link = h("input", { name: "push-link", type: "text", inputmode: "url", maxlength: "500", autocomplete: "off", spellcheck: "false",
      autocapitalize: "off", value: d.link || location.origin });
    const kinds = new Set(d.kinds);
    kindRows = new Map();
    const kindBoxes = d.choosable.filter((k) => k !== "soulseek" || connectionOn("slskd")).map((k) => {
      const cb = h("input", { type: "checkbox", checked: kinds.has(k) });
      cb.addEventListener("change", () => { cb.checked ? kinds.add(k) : kinds.delete(k); });
      const note = h("span", { class: "push-kind-note" }, "Switched off above");
      const label = h("label", { class: "check push-kind" }, cb, h("span", {}, KIND_LABELS[k] || k), note);
      kindRows.set(k, { cb, label, note });
      showBell(k);
      return label;
    });
    const status = h("p", { class: "hint push-status", role: "status" }, statusText(d));

    const save = async () => {
      const val = (n) => inputs[n]?.value.trim() ?? "";
      const token = val("token");
      d = await api("PUT", "/api/push/settings", {
        service, url: val("url"), topic: val("topic"), token: token ? token : null, link: link.value.trim(), kinds: [...kinds],
      });
      return d;
    };
    const saveBtn = h("button", { class: "btn small primary", type: "button", onclick: async () => {
      try { await save(); toast("Saved", "success"); redraw(); } catch (err) { toast(err.message, "error"); }
    } }, "Save");
    const testBtn = h("button", { class: "btn small", type: "button", onclick: async () => {
      testBtn.disabled = true;
      try {
        await save();
        d = await api("POST", "/api/push/test");
        toast("Sent. Check your phone.", "success");
        redraw();
      } catch (err) {
        toast(err.message, "error");
        try { d = await api("GET", "/api/push"); setKids(status, statusText(d)); } catch { /* keep what's shown */ }
      } finally { testBtn.disabled = false; }
    } }, icon("bell"), h("span", {}, "Send a test"));

    return h("div", { class: "push-form" },
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Service"), picker),
      fieldsBox,
      field("Codetta's address", link, "Tapping a notification opens this."),
      h("div", { class: "field" }, h("span", { class: "field-label" }, "Send these to your phone"), h("div", { class: "push-kinds" }, kindBoxes)),
      h("p", { class: "hint" }, "Codetta keeps tokens and webhook addresses on this server and never shows them again."),
      h("div", { class: "push-actions" }, saveBtn, testBtn),
      status);
  };

  return draw();
}

function statusText(d) {
  if (!d.last) return "";
  return d.last.error ? `Last one didn't arrive (${ago(d.last.at)}): ${d.last.error}` : `Last one sent ${ago(d.last.at)}.`;
}
