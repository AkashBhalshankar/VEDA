// One small bridge for the VEDA pages only: move/resize the floating companion, open the dashboard, open a link.
const { contextBridge, ipcRenderer } = require("electron");

if (window.location.origin === "http://127.0.0.1:8765") {
  contextBridge.exposeInMainWorld("veda", {
    showMain: () => ipcRenderer.send("veda:show-main"),
    moveBy: (dx, dy) => ipcRenderer.send("veda:move", { dx, dy }),
    layout: (open, panelHeight) => ipcRenderer.send("veda:layout", { open, panelHeight }),
    openLink: (url) => ipcRenderer.send("veda:open-link", String(url)),
    onAnchor: (cb) => {
      const handler = (_e, anchor) => cb(anchor);
      ipcRenderer.on("veda:anchor", handler);
      return () => ipcRenderer.removeListener("veda:anchor", handler);
    },
    onTogglePanel: (cb) => {
      const handler = () => cb();
      ipcRenderer.on("veda:toggle-panel", handler);
      return () => ipcRenderer.removeListener("veda:toggle-panel", handler);
    },
  });
}
