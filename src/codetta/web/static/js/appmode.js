// The listening layout: on a phone, Codetta opened from the Home Screen is a music app first (a
// listening home, and Home / Library / Search along the bottom); in a browser it stays the library
// manager. Settings → General can choose either way for this browser.

const KEY = "codetta-layout"; // "auto" (follow how it was opened), "app" or "library"
const phone = window.matchMedia("(max-width: 760px)");
const standalone = window.matchMedia("(display-mode: standalone)");

/** Opened from the Home Screen (or installed), not in a browser tab. */
export const installed = () => standalone.matches || navigator.standalone === true;

export function layoutChoice() {
  try { const v = localStorage.getItem(KEY); return v === "app" || v === "library" ? v : "auto"; } catch { return "auto"; }
}

/** Whether the listening layout is showing: phones only, by choice or because Codetta is installed. */
export const appMode = () => phone.matches && (layoutChoice() === "app" || (layoutChoice() === "auto" && installed()));

const watchers = [];
/** Put the layout on the page (a class on <html>), and tell whoever draws by it. */
export function applyLayout() {
  const on = appMode();
  const changed = document.documentElement.classList.contains("app-mode") !== on;
  document.documentElement.classList.toggle("app-mode", on);
  if (changed) for (const fn of watchers) fn(on);
}
export const onLayoutChange = (fn) => { watchers.push(fn); };

export function setLayout(choice) {
  try { localStorage.setItem(KEY, choice); } catch { /* private mode: until the page closes */ }
  applyLayout();
}

for (const q of [phone, standalone]) q.addEventListener("change", applyLayout);
applyLayout();
