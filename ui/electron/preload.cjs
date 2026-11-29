// Exposes one tiny bridge to the VEDA HUD pages only: "open the HUD window" (used by the orb).
const { contextBridge, ipcRenderer } = require("electron");

if (window.location.origin === "http://127.0.0.1:8765") {
  contextBridge.exposeInMainWorld("veda", { showMain: () => ipcRenderer.send("veda:show-main") });
}
