import { useEffect } from "react";
import { useLive } from "./useLive.js";

const STYLE = {
  idle: "bg-teal-500 animate-breathe",
  listening: "bg-red-400 animate-pulse-fast",
  thinking: "bg-amber-400",
  speaking: "bg-teal-500 animate-ripple",
  off: "bg-slate-400",
};

/** Opens the HUD: via the Electron or Tauri shell bridge, or in a plain browser by switching route. */
export function openHud(win = window) {
  if (win.veda?.showMain) return win.veda.showMain();
  const invoke = win.__TAURI__?.core?.invoke;
  if (invoke) return invoke("show_main");
  win.location.hash = "#/";
  return undefined;
}

export default function Orb({ connect }) {
  const { voice, connected } = useLive(null, connect);
  const state = connected ? voice : "offline";
  useEffect(() => {
    document.body.classList.add("orb-mode");
    return () => document.body.classList.remove("orb-mode");
  }, []);
  return (
    <div className="flex h-full items-center justify-center">
      <button onClick={() => openHud()} title={`VEDA: ${state}`} aria-label={`VEDA ${state}, open HUD`}
        data-state={state}
        className={`relative h-[72px] w-[72px] rounded-full shadow-lg ${STYLE[state] || "bg-slate-500"}`}>
        {state === "thinking" && (
          <span className="absolute inset-1 rounded-full border-2 border-transparent border-t-white animate-spin-slow" />
        )}
        <span className="text-xs font-semibold tracking-widest text-white">VEDA</span>
      </button>
    </div>
  );
}
