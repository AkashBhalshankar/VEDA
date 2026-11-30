import { useEffect } from "react";
import { useLive } from "./useLive.js";
import { Equalizer } from "./components/kit.jsx";

const TEXT = { idle: "Ready", listening: "Listening", thinking: "Thinking", speaking: "Speaking", off: "Voice off",
  offline: "Offline", muted: "Muted" };

/** Opens the HUD: via the Electron or Tauri shell bridge, or in a plain browser by switching route. */
export function openHud(win = window) {
  if (win.veda?.showMain) return win.veda.showMain();
  const invoke = win.__TAURI__?.core?.invoke;
  if (invoke) return invoke("show_main");
  win.location.hash = "#/";
  return undefined;
}

/** The always-on-top widget: a slim angular bar with the voice meter. It replaces the old round orb. */
export default function Orb({ connect }) {
  const { voice, connected, muted } = useLive(null, connect);
  const state = !connected ? "offline" : muted ? "muted" : voice;
  useEffect(() => {
    document.body.classList.add("orb-mode");
    return () => document.body.classList.remove("orb-mode");
  }, []);
  return (
    <div className="flex h-full items-center justify-center p-1">
      <button onClick={() => openHud()} title={`VEDA: ${state}. Click to open.`} aria-label={`VEDA ${state}, open HUD`} data-state={state}
        className="panel flex h-full w-full items-center justify-between gap-3 px-3 py-1 text-left"
        style={{ background: "rgb(5 8 15 / .94)", clipPath: "polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 10px 100%, 0 calc(100% - 10px))" }}>
        <Equalizer state={state === "offline" ? "off" : state} />
        <span className="label whitespace-nowrap" style={{ color: "var(--ink)" }}>{TEXT[state] || state}</span>
      </button>
    </div>
  );
}
