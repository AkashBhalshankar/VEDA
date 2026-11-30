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

/** The floating widget is a slim bar (no longer a round orb). */
const WIDGET_SIZE = { width: 250, height: 46 };

/** Bottom-right corner of the work area (above the taskbar), with a margin. `size` is a number or {width, height}. */
function orbPosition(workArea, size = WIDGET_SIZE, margin = 24) {
  const { width, height } = typeof size === "number" ? { width: size, height: size } : size;
  return {
    x: Math.round(workArea.x + workArea.width - width - margin),
    y: Math.round(workArea.y + workArea.height - height - margin),
  };
}

/** VEDA project folder and the Python to run it with (overridable with VEDA_HOME / VEDA_PYTHON). */
function backendCommand(env, shellDir) {
  const home = env.VEDA_HOME || path.resolve(shellDir, "..", "..");
  const python = env.VEDA_PYTHON || path.join(home, ".venv", "Scripts", "python.exe");
  return { home, python, args: ["-m", "veda", "serve", "--voice"] };
}

module.exports = { BACKEND_HOST, BACKEND_PORT, ORIGIN, WIDGET_SIZE, isAllowedUrl, orbPosition, backendCommand };
