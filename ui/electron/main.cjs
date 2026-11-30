// VEDA tray app (Electron fallback for Tauri, see VEDA.md section 5): tray icon, HUD window, floating voice widget,
// and the Python backend launcher. Windows load the HUD served by the local backend.
const { app, BrowserWindow, Menu, Tray, ipcMain, screen } = require("electron");
const { spawn } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");
const { BACKEND_HOST, BACKEND_PORT, ORIGIN, WIDGET_SIZE, isAllowedUrl, orbPosition, backendCommand } = require("./lib.cjs");

const SHELL = path.join(__dirname, "..", "shell");
const ICON = path.join(SHELL, "icons", "icon.png");
let tray = null;
let hud = null;
let orb = null;
let backend = null; // child process, only if this app started it
let quitting = false;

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

function showHud() {
  if (!hud) return;
  if (hud.isMinimized()) hud.restore();
  hud.show();
  hud.focus();
}

function toggleOrb() {
  if (!orb) return;
  if (orb.isVisible()) orb.hide(); else orb.showInactive();
}

function quit() {
  quitting = true;
  if (backend) backend.kill();
  app.quit();
}

async function createWindows() {
  hud = secureWindow({ width: 1280, height: 820, minWidth: 420, minHeight: 500, title: "VEDA",
    backgroundColor: "#05080f", autoHideMenuBar: true }, true);
  hud.loadFile(path.join(SHELL, "index.html")); // spinner while the backend starts
  hud.once("ready-to-show", () => hud.show());
  hud.on("close", (event) => {
    if (!quitting) { event.preventDefault(); hud.hide(); } // keep running in the tray
  });

  const pos = orbPosition(screen.getPrimaryDisplay().workArea, WIDGET_SIZE);
  orb = secureWindow({ ...WIDGET_SIZE, ...pos, frame: false, transparent: true, alwaysOnTop: true,
    skipTaskbar: true, resizable: false, focusable: false, hasShadow: false, backgroundColor: "#00000000" }, true);
  orb.setAlwaysOnTop(true, "floating");

  tray = new Tray(path.join(SHELL, "icons", "tray.png"));
  tray.setToolTip("VEDA");
  const buildMenu = (muted) => Menu.buildFromTemplate([
    { label: "Open HUD", click: showHud },
    { label: "Show / hide widget", click: toggleOrb },
    { label: muted ? "Unmute microphone" : "Mute microphone", click: async () => buildAndSet(await toggleMute()) },
    { type: "separator" },
    { label: "Quit VEDA", click: quit },
  ]);
  const buildAndSet = (muted) => {
    tray.setContextMenu(buildMenu(muted));
    tray.setToolTip(muted ? "VEDA (muted)" : "VEDA");
  };
  buildAndSet(false);
  setInterval(async () => { // follow mute changes made from the HUD or the hotkey
    try { buildAndSet((await (await fetch(`${ORIGIN}/voice/state`)).json()).muted); } catch { /* backend down */ }
  }, 3000).unref();
  tray.on("click", showHud);
  if (process.env.VEDA_SHELL_DEBUG === "1") {
    global.vedaShell = { tray, hud: () => hud, orb: () => orb, showHud, toggleOrb, quit }; // for automated checks
  }

  if (await waitForBackend()) { // the HUD window's loader page redirects itself to /hud/#/boot
    orb.loadURL(`${ORIGIN}/hud/#/orb`);
    orb.once("ready-to-show", () => orb.showInactive());
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showHud);
  ipcMain.on("veda:show-main", (event) => {
    if (isAllowedUrl(event.senderFrame.url)) showHud();
  });
  app.whenReady().then(async () => {
    await startBackend();
    await createWindows();
  });
  app.on("window-all-closed", (event) => event.preventDefault()); // tray app: stay alive
  app.on("before-quit", () => { quitting = true; if (backend) backend.kill(); });
}
