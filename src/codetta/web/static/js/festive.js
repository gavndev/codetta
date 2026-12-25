// The holiday look (Settings → Holidays): lights around the search, a wreath by the logo, candy-cane
// progress bars, a greeting in the footer, and falling snow if you want it. Off unless someone turns
// it on, and saved in this browser only. Nearly all of it is CSS under html[data-festive] (app.css);
// the small theme.js loaded in <head> sets data-festive before first paint so it never flashes in late.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, reducedMotion } from "./dom.js";

const KEY = "codetta-festive";
const SNOW_KEY = "codetta-festive-snow";
const BANK_KEY = "codetta-festive-bank"; // "0": snow falls, but none settles on the player

const read = (k) => { try { return localStorage.getItem(k) === "1"; } catch { return false; } };
const write = (k, on) => { try { if (on) localStorage.setItem(k, "1"); else localStorage.removeItem(k); } catch { /* private mode */ } };

export const festiveOn = () => read(KEY);
export const snowOn = () => read(SNOW_KEY);
export const bankOn = () => { try { return localStorage.getItem(BANK_KEY) !== "0"; } catch { return true; } };

export function setFestive(on) {
  write(KEY, on);
  applyFestive();
}

export function setSnow(on) {
  write(SNOW_KEY, on);
  applyFestive();
}

export function setBank(on) {
  try { if (on) localStorage.removeItem(BANK_KEY); else localStorage.setItem(BANK_KEY, "0"); } catch { /* private mode */ }
  applyFestive();
}

/** A holiday greeting for Home on the days that have one, or null. */
export function festiveHello(name) {
  if (!festiveOn()) return null;
  const d = new Date();
  const [m, day] = [d.getMonth() + 1, d.getDate()];
  const who = name ? `, ${name}` : "";
  if (m === 12 && day >= 24 && day <= 26) return `Merry Christmas${who}`;
  if ((m === 12 && day === 31) || (m === 1 && day === 1)) return `Happy New Year${who}`;
  return null;
}

let snow = null;

/** Snowflakes: a few dozen dots drifting down, on the compositor (transform only), never in the way. */
function snowfall() {
  const box = h("div", { class: "festive-snow", "aria-hidden": "true" });
  for (let i = 0; i < 36; i++) {
    const size = 3 + Math.random() * 4;
    const flake = h("i", {});
    flake.style.cssText = `left:${(Math.random() * 100).toFixed(1)}%;width:${size.toFixed(1)}px;height:${size.toFixed(1)}px;`
      + `--drift:${(Math.random() * 60 - 30).toFixed(0)}px;--fall:${(9 + Math.random() * 9).toFixed(1)}s;`
      + `--wait:-${(Math.random() * 18).toFixed(1)}s;opacity:${(0.45 + Math.random() * 0.5).toFixed(2)}`;
    box.append(flake);
  }
  return box;
}

// ---- Snow settling on the player, and on the "Resume playing from" pill --------------------------------
// A little at first, a bit more over a few minutes, and then no more: it never gets deep. Drawn as one
// shape along the pill's top edge, down its round corners as far as snow would stay on them.

const DEEPEST = 8; // px
const SETTLES = 150; // seconds until most of it is there
const bank = { since: 0, timer: 0, sizes: null, seen: null };
const pills = () => ["now-playing", "resume-pill"].map((id) => document.getElementById(id)).filter(Boolean);

/** The top edge of the snow is uneven, the same way every time (so it only ever rises). */
const uneven = (x) => 0.68 + 0.18 * Math.sin(x / 31 + 1.3) + 0.11 * Math.sin(x / 13.7 + 0.4) + 0.03 * Math.sin(x / 6.1 + 2);

function bankPath(width, radius, deep) {
  const r = Math.min(radius, width / 2);
  const edge = (x) => { const d = Math.max(0, r - Math.min(x, width - x)); return r - Math.sqrt(Math.max(0, r * r - d * d)); };
  const from = r * 0.3, to = width - from, n = Math.max(8, Math.round((to - from) / 3)); // steeper than that, it slides off
  const under = [], over = [];
  for (let i = 0; i <= n; i++) {
    const x = from + ((to - from) * i) / n, thin = r ? Math.min(1, Math.sin(Math.min(1, Math.min(x - from, to - x) / (r * 0.8)) * Math.PI / 2)) : 1;
    under.push(`${x.toFixed(1)} ${(edge(x) + 0.8).toFixed(2)}`);
    over.push(`${x.toFixed(1)} ${(edge(x) - deep * thin * uneven(x)).toFixed(2)}`);
  }
  return `M${over.join("L")}L${under.reverse().join("L")}Z`;
}

function drawBank() {
  const deep = 1.2 + (DEEPEST - 1.2) * (1 - Math.exp(-(Date.now() - bank.since) / 1000 / SETTLES));
  for (const pill of pills()) {
    if (pill.hidden || !pill.offsetWidth) continue;
    let svg = pill.querySelector(":scope > .festive-bank");
    if (!svg) {
      svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("class", "festive-bank");
      svg.setAttribute("aria-hidden", "true");
      svg.append(document.createElementNS("http://www.w3.org/2000/svg", "path"));
      pill.append(svg);
    }
    const radius = Math.min(parseFloat(getComputedStyle(pill).borderTopLeftRadius) || 0, pill.offsetHeight / 2);
    svg.firstChild.setAttribute("d", bankPath(pill.offsetWidth, radius, deep));
  }
}

function settle(on) {
  if (on === !!bank.timer) return;
  if (!on) {
    clearInterval(bank.timer); bank.sizes?.disconnect(); bank.seen?.disconnect();
    Object.assign(bank, { timer: 0, sizes: null, seen: null });
    for (const el of document.querySelectorAll(".festive-bank")) el.remove();
    return;
  }
  bank.since = Date.now();
  bank.sizes = new ResizeObserver(drawBank); // shown, turned sideways, or stretching out of its circle
  bank.seen = new MutationObserver(drawBank); // its contents drawn anew
  for (const pill of pills()) { bank.sizes.observe(pill); bank.seen.observe(pill, { childList: true, attributeFilter: ["hidden"] }); }
  bank.timer = setInterval(() => {
    drawBank();
    if (Date.now() - bank.since > SETTLES * 5000) clearInterval(bank.timer); // that's all of it (the timer's number stays: it's still on)
  }, 5000);
  drawBank();
}

export function applyFestive() {
  const root = document.documentElement;
  const on = festiveOn();
  if (on) root.dataset.festive = "";
  else delete root.dataset.festive;
  const falling = on && snowOn() && !reducedMotion();
  if (falling && !snow) {
    snow = snowfall();
    document.body.append(snow);
  } else if (!falling && snow) {
    snow.remove();
    snow = null;
  }
  settle(falling && bankOn());
}
