// VEDA companion (Electron shell, see VEDA.md section 5): one floating, draggable, always-on-top robot orb. When VEDA
// talks, a response panel opens beside the orb. The old dashboard still exists but only opens when you ask for it.
const { app, BrowserWindow, Menu, Tray, ipcMain, screen, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { BACKEND_HOST, BACKEND_PORT, ORIGIN, ORB_SIZE, isAllowedUrl, isOpenableLink, orbPosition, clampOrb,
  companionLayout, backendCommand } = require("./lib.cjs");

const SHELL = path.join(__dirname, "..", "shell");
const ICON = path.join(SHELL, "icons", "icon.png");
let tray = null;
let hud = null; // the dashboard, created the first time you ask for it
let companion = null;
let backend = null; // child process, only if this app started it
let quitting = false;
let orbPos = null; // top-left of the orb in screen coordinates
let panel = { open: false, height: 260 };

async function toggleMute() {
  try {
    const r = await fetch(`${ORIGIN}/voice/mute`, { method: "POST", headers: { "Content-Type": "application/json", "X-VEDA": "1" }, body: "{}" });
    return !!(await r.json()).muted;
  } catch { return false; }
}

function backendUp() {
  return new Promise((resolve) => {
    const sock = net.connect({ host: BACKEND_HOST, port: BACKEND_PORT });
    const done = (ok) => { sock.destroy(); resolve(ok); };
    sock.setTimeout(300, () => done(false));
    sock.once("connect", () => done(true));
    sock.once("error", () => done(false));
  });
}

async function startBackend() {
  if (await backendUp()) return;
  const { home, python, args } = backendCommand(process.env, __dirname);
  backend = spawn(python, args, { cwd: home, windowsHide: true, stdio: "ignore" });
  backend.on("error", (err) => console.error("could not start the VEDA backend:", err.message));
  backend.on("exit", () => { backend = null; });
}

async function waitForBackend(timeoutMs = 60000) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (await backendUp()) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

/** Shared hardening: sandboxed renderer, no Node, navigation locked to the local backend, no popups. */
function secureWindow(options, preload = false) {
  const win = new BrowserWindow({
    icon: ICON,
    show: false,
    ...options,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      ...(preload ? { preload: path.join(__dirname, "preload.cjs") } : {}),
    },
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (!isAllowedUrl(url) && !url.startsWith("file://")) event.preventDefault();
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  return win;
}

// ---- the dashboard (only when asked) ----------------------------------------------------------------------------

function showHud() {
  if (!hud) {
    hud = secureWindow({ width: 1280, height: 820, minWidth: 420, minHeight: 500, title: "VEDA dashboard",
      backgroundColor: "#05080f", autoHideMenuBar: true }, true);
    hud.loadFile(path.join(SHELL, "index.html")); // spinner, then the dashboard served by the backend
    hud.on("close", (event) => {
      if (!quitting) { event.preventDefault(); hud.hide(); }
    });
  }
  if (hud.isMinimized()) hud.restore();
  hud.show();
  hud.focus();
}

// ---- the companion ----------------------------------------------------------------------------------------------

const posFile = () => path.join(app.getPath("userData"), "orb-position.json");

function loadOrbPos(workArea) {
  try {
    const p = JSON.parse(fs.readFileSync(posFile(), "utf8"));
    if (Number.isFinite(p.x) && Number.isFinite(p.y)) return clampOrb(p, workArea);
  } catch { /* first run */ }
  return orbPosition(workArea, ORB_SIZE, 40);
}

function saveOrbPos() {
  try { fs.writeFileSync(posFile(), JSON.stringify(orbPos)); } catch { /* read-only profile: not important */ }
}

function workAreaNear(point) {
  return screen.getDisplayNearestPoint(point).workArea;
}

/** Apply the current orb position and panel state to the window (size, place, click-through shape). */
function applyLayout() {
  if (!companion) return;
  const wa = workAreaNear({ x: orbPos.x + ORB_SIZE / 2, y: orbPos.y + ORB_SIZE / 2 });
  const lay = companionLayout({ orb: orbPos, open: panel.open, panelHeight: panel.height }, wa);
  orbPos = lay.orb;
  companion.setBounds(lay.bounds);
  const rects = [lay.orbRect, ...(lay.panelRect ? [lay.panelRect] : [])];
  try { companion.setShape(rects); } catch { /* not supported: the window just keeps its transparent corners */ }
  companion.webContents.send("veda:anchor", { ...lay.anchor, open: panel.open });
}

function toggleCompanion() {
  if (!companion) return;
  if (companion.isVisible()) companion.hide(); else companion.showInactive();
}

function talkToVeda() {
  if (!companion) return;
  companion.show();
  companion.webContents.send("veda:toggle-panel");
}

function quit() {
  quitting = true;
  if (backend) backend.kill();
  app.quit();
}

async function createCompanion() {
  const wa = screen.getPrimaryDisplay().workArea;
  orbPos = loadOrbPos(wa);
  companion = secureWindow({ width: ORB_SIZE, height: ORB_SIZE, x: orbPos.x, y: orbPos.y, frame: false, transparent: true,
    alwaysOnTop: true, skipTaskbar: true, resizable: false, hasShadow: false, backgroundColor: "#00000000" }, true);
  companion.setAlwaysOnTop(true, "floating");

  tray = new Tray(path.join(SHELL, "icons", "tray.png"));
  tray.setToolTip("VEDA");
  const buildMenu = (muted) => Menu.buildFromTemplate([
    { label: "Talk to VEDA", click: talkToVeda },
    { label: "Open dashboard", click: showHud },
    { label: "Show / hide VEDA", click: toggleCompanion },
    { label: muted ? "Unmute microphone" : "Mute microphone", click: async () => buildAndSet(await toggleMute()) },
    { type: "separator" },
    { label: "Quit VEDA", click: quit },
  ]);
  const buildAndSet = (muted) => {
    tray.setContextMenu(buildMenu(muted));
    tray.setToolTip(muted ? "VEDA (muted)" : "VEDA");
  };
  buildAndSet(false);
  setInterval(async () => { // follow mute changes made by voice or the hotkey
    try { buildAndSet((await (await fetch(`${ORIGIN}/voice/state`)).json()).muted); } catch { /* backend down */ }
  }, 3000).unref();
  tray.on("click", talkToVeda);
  if (process.env.VEDA_SHELL_DEBUG === "1") {
    global.vedaShell = { tray, companion: () => companion, hud: () => hud, showHud, toggleCompanion, quit };
  }

  if (await waitForBackend()) {
    companion.loadURL(`${ORIGIN}/hud/#/orb`);
    companion.once("ready-to-show", () => { applyLayout(); companion.showInactive(); });
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", talkToVeda);
  const trusted = (event) => isAllowedUrl(event.senderFrame.url);
  ipcMain.on("veda:show-main", (event) => { if (trusted(event)) showHud(); });
  ipcMain.on("veda:move", (event, { dx, dy }) => { // dragging the orb: the page reports mouse movement
    if (!trusted(event) || !companion || !orbPos || !Number.isFinite(dx) || !Number.isFinite(dy)) return;
    orbPos = { x: orbPos.x + dx, y: orbPos.y + dy };
    applyLayout();
  });
  ipcMain.on("veda:layout", (event, { open, panelHeight }) => {
    if (!trusted(event) || !companion) return;
    const wasOpen = panel.open;
    panel = { open: !!open, height: Number.isFinite(panelHeight) ? panelHeight : panel.height };
    applyLayout();
    if (open && !wasOpen) companion.focus();
    if (!open && wasOpen) saveOrbPos();
  });
  ipcMain.on("veda:open-link", (event, url) => {
    if (trusted(event) && isOpenableLink(url)) shell.openExternal(url);
  });
  app.whenReady().then(async () => {
    await startBackend();
    await createCompanion();
  });
  app.on("window-all-closed", (event) => event.preventDefault()); // tray app: stay alive
  app.on("before-quit", () => { quitting = true; saveOrbPos(); if (backend) backend.kill(); });
}
