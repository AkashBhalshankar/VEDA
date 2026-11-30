// Pure helpers for the Electron shell (unit-tested with vitest).
const path = require("node:path");

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = 8765;
const ORIGIN = `http://${BACKEND_HOST}:${BACKEND_PORT}`;

/** Only the local VEDA backend may be loaded in VEDA windows. */
function isAllowedUrl(url) {
  try {
    return new URL(url).origin === ORIGIN;
  } catch {
    return false;
  }
}

/** The floating companion: a round robot orb that grows a response panel beside it while VEDA talks. */
const ORB_SIZE = 104; // the orb is 60 px; the rest is empty, transparent room so its glow is never cut off into a square
const PANEL_WIDTH = 430;
const PANEL_GAP = 6;
const PANEL_MAX_HEIGHT = 640;
const WIDGET_SIZE = { width: ORB_SIZE, height: ORB_SIZE };

/** Bottom-right corner of the work area (above the taskbar), with a margin. `size` is a number or {width, height}. */
function orbPosition(workArea, size = WIDGET_SIZE, margin = 24) {
  const { width, height } = typeof size === "number" ? { width: size, height: size } : size;
  return {
    x: Math.round(workArea.x + workArea.width - width - margin),
    y: Math.round(workArea.y + workArea.height - height - margin),
  };
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/** Keep the orb fully inside the work area. `orb` is its top-left corner. */
function clampOrb(orb, workArea, size = ORB_SIZE) {
  return {
    x: Math.round(clamp(orb.x, workArea.x, workArea.x + workArea.width - size)),
    y: Math.round(clamp(orb.y, workArea.y, workArea.y + workArea.height - size)),
  };
}

/**
 * Window bounds for the companion. Closed: just the orb. Open: the panel grows toward the middle of the screen, so
 * the orb stays exactly where you left it. Returns the window bounds, which side the orb is on, and the orb and
 * panel rectangles inside the window (used to make the transparent corners click-through).
 */
function companionLayout({ orb, open, panelHeight = 260 }, workArea) {
  const o = clampOrb(orb, workArea);
  if (!open) {
    return { bounds: { x: o.x, y: o.y, width: ORB_SIZE, height: ORB_SIZE }, anchor: { x: "right", y: "bottom" },
      orbRect: { x: 0, y: 0, width: ORB_SIZE, height: ORB_SIZE }, panelRect: null, orb: o };
  }
  const ax = o.x + ORB_SIZE / 2 > workArea.x + workArea.width / 2 ? "right" : "left";
  const ay = o.y + ORB_SIZE / 2 > workArea.y + workArea.height / 2 ? "bottom" : "top";
  const room = workArea.height - ORB_SIZE - PANEL_GAP - 8;
  const ph = Math.round(clamp(panelHeight, 120, Math.min(PANEL_MAX_HEIGHT, room)));
  const width = Math.min(PANEL_WIDTH, workArea.width - 8);
  const height = ORB_SIZE + PANEL_GAP + ph;
  const x = Math.round(clamp(ax === "right" ? o.x + ORB_SIZE - width : o.x, workArea.x, workArea.x + workArea.width - width));
  const y = Math.round(clamp(ay === "bottom" ? o.y + ORB_SIZE - height : o.y, workArea.y, workArea.y + workArea.height - height));
  return {
    bounds: { x, y, width, height }, anchor: { x: ax, y: ay }, orb: o,
    orbRect: { x: o.x - x, y: o.y - y, width: ORB_SIZE, height: ORB_SIZE },
    panelRect: { x: 0, y: ay === "bottom" ? 0 : ORB_SIZE + PANEL_GAP, width, height: ph },
  };
}

/** Only plain web links (what a card's "Open" button gives) may be opened in the browser. */
function isOpenableLink(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:";
  } catch {
    return false;
  }
}

/** VEDA project folder and the Python to run it with (overridable with VEDA_HOME / VEDA_PYTHON). */
function backendCommand(env, shellDir) {
  const home = env.VEDA_HOME || path.resolve(shellDir, "..", "..");
  const python = env.VEDA_PYTHON || path.join(home, ".venv", "Scripts", "python.exe");
  return { home, python, args: ["-m", "veda", "serve", "--voice"] };
}

module.exports = {
  BACKEND_HOST, BACKEND_PORT, ORIGIN, WIDGET_SIZE, ORB_SIZE, PANEL_WIDTH, PANEL_GAP, PANEL_MAX_HEIGHT,
  isAllowedUrl, isOpenableLink, orbPosition, clampOrb, companionLayout, backendCommand,
};
