// The holiday look (Settings → Holidays): lights around the search, a wreath by the logo, candy-cane
// progress bars, a greeting in the footer, and falling snow if you want it. Off unless someone turns
// it on, and saved in this browser only. Nearly all of it is CSS under html[data-festive] (app.css);
// the small theme.js loaded in <head> sets data-festive before first paint so it never flashes in late.
// Part of Codetta's page; app.js is the entry point (see the note at its top).

import { h, reducedMotion } from "./dom.js";

const KEY = "codetta-festive";
const SNOW_KEY = "codetta-festive-snow";

const read = (k) => { try { return localStorage.getItem(k) === "1"; } catch { return false; } };
const write = (k, on) => { try { if (on) localStorage.setItem(k, "1"); else localStorage.removeItem(k); } catch { /* private mode */ } };

export const festiveOn = () => read(KEY);
export const snowOn = () => read(SNOW_KEY);

export function setFestive(on) {
  write(KEY, on);
  applyFestive();
}

export function setSnow(on) {
  write(SNOW_KEY, on);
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
}
