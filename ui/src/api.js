// Small client for the VEDA backend (same origin when served at /hud/).
// Every POST carries X-VEDA: 1 - the backend rejects POSTs without it (blocks other websites).

export async function getJson(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function postJson(path, body = {}) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-VEDA": "1" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export function wsUrl(path = "/ws", loc = window.location) {
  return `${loc.protocol === "https:" ? "wss" : "ws"}://${loc.host}${path}`;
}

/** Open the live WebSocket and reconnect automatically. Returns a close() function. */
export function connectLive(onMessage, onStatus, { retryMs = 3000, WS = window.WebSocket } = {}) {
  let ws = null;
  let closed = false;
  let timer = null;
  const open = () => {
    ws = new WS(wsUrl());
    ws.onopen = () => onStatus(true);
    ws.onmessage = (e) => {
      try { onMessage(JSON.parse(e.data)); } catch { /* ignore malformed frames */ }
    };
    ws.onclose = () => {
      onStatus(false);
      if (!closed) timer = setTimeout(open, retryMs);
    };
  };
  open();
  return () => { closed = true; clearTimeout(timer); ws && ws.close(); };
}

export function formatBytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${i === 0 ? n : n.toFixed(1)} ${units[i]}`;
}
