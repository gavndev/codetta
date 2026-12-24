// Codetta on a home page (Settings → Music apps → Dashboard): the switch, the read-only key, and the
// finished setup to paste into Homepage (routes/dashboard.py answers it).
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { $, h, setKids } from "./dom.js";
import { api } from "./api.js";
import { toast } from "./state.js";
import { copyField } from "./subsonic.js";

/** Homepage's services.yaml entry: its own Custom API widget, twice (totals, then what's playing). */
const homepage = (url, key) => `- Codetta:
    icon: sh-codetta
    href: ${location.origin}
    description: Music library
    widgets:
      - type: customapi
        url: ${url}
        refreshInterval: 60000
        headers:
          Authorization: Bearer ${key}
        mappings:
          - field: songs
            label: Songs
            format: number
          - field: albums
            label: Albums
            format: number
          - field: inbox
            label: Inbox
            format: number
          - field: health
            label: To check
            format: number
      - type: customapi
        url: ${url}
        refreshInterval: 10000
        display: list
        headers:
          Authorization: Bearer ${key}
        mappings:
          - field: now_playing
            label: Playing
`;

function render(d) {
  const box = $("#set-dashboard");
  if (!box) return;
  const save = async (body, done) => {
    try { render(await api("PUT", "/api/dashboard", body)); if (done) toast(done, "success"); }
    catch (err) { toast(err.message, "error"); render(d); }
  };
  const toggle = h("input", { type: "checkbox", role: "switch", checked: d.on, onchange: (e) => { e.target.disabled = true; save({ on: e.target.checked }); } });
  const url = location.origin + d.path;
  const text = d.on ? homepage(url, d.key) : "";
  setKids(box, h("div", { class: "sk-settings" },
    h("label", { class: "switch-row" },
      h("span", { class: "switch-text" }, h("span", { class: "switch-title" }, "Let a dashboard read Codetta's numbers"),
        h("span", { class: "switch-sub" }, "What you have, what's playing and what needs a look. Its key can only read these.")),
      toggle),
    d.on ? h("div", { class: "sk-fields" },
      h("p", { class: "hint" }, "For Homepage, paste this into services.yaml, under one of your groups:"),
      h("pre", { class: "dash-yaml", translate: "no", tabindex: "0", "aria-label": "Homepage setup" }, homepage(url, "••••••")),
      h("button", { class: "btn primary", type: "button", onclick: async () => {
        try { await navigator.clipboard.writeText(text); toast("Copied, key included", "success"); }
        catch { const pre = box.querySelector(".dash-yaml"); pre.textContent = text; getSelection().selectAllChildren(pre); toast("Select it and copy it"); }
      } }, "Copy for Homepage"),
      h("p", { class: "hint" }, "If Homepage can't reach that address, use the one it can: your server's IP and Codetta's port."),
      h("p", { class: "hint" }, "Any other dashboard that reads JSON can use the address and key themselves:"),
      copyField("Address", url),
      copyField("Key (sent as Authorization: Bearer …)", d.key, true),
      h("button", { class: "link-btn", type: "button", onclick: () => save({ on: true, new_key: true }, "New key: paste the setup into your dashboard again") },
        "Make a new key (the old one stops working)")) : null));
}

export async function renderDashboardSettings() {
  if (!$("#set-dashboard")) return;
  try { render(await api("GET", "/api/dashboard")); } catch { /* not the owner, or signed out: nothing to show */ }
}
