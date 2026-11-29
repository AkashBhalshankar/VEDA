import { useEffect, useState } from "react";
import { getJson, postJson } from "./api.js";

const ICON = { ok: ["✓", "text-teal-500"], warn: ["!", "text-amber-500"], fail: ["✕", "text-red-400"] };

// Module-level defaults: stable identities, so effects do not re-run on every render.
const loadStatus = () => getJson("/status");
const speakText = (text) => postJson("/speak", { text });
const goHud = () => { window.location.hash = "#/"; };

/** Boot sequence: animated ring, checks appear one by one, greeting is spoken, then fade into the HUD. */
export default function Boot({ load = loadStatus, speak = speakText, stepMs = 350, holdMs = 1500, retryMs = 2000,
  done = goHud }) {
  const [status, setStatus] = useState(null);
  const [shown, setShown] = useState(0);
  const [waiting, setWaiting] = useState(false);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    let alive = true;
    let timer;
    const attempt = () => load().then((s) => alive && setStatus(s)).catch(() => {
      if (!alive) return;
      setWaiting(true);
      timer = setTimeout(attempt, retryMs);
    });
    attempt();
    return () => { alive = false; clearTimeout(timer); };
  }, [load, retryMs]);

  useEffect(() => {
    if (!status) return undefined;
    if (shown < status.checks.length) {
      const t = setTimeout(() => setShown((n) => n + 1), stepMs);
      return () => clearTimeout(t);
    }
    speak(status.greeting).catch(() => {});
    const fade = setTimeout(() => setLeaving(true), holdMs);
    const go = setTimeout(done, holdMs + 500);
    return () => { clearTimeout(fade); clearTimeout(go); };
  }, [status, shown, stepMs, holdMs, speak, done]);

  const finished = status && shown >= status.checks.length;
  return (
    <div className={`h-full flex flex-col items-center justify-center gap-8 bg-slate-950 text-slate-100 transition-opacity duration-500 ${leaving ? "opacity-0" : "opacity-100"}`}>
      <div className="relative h-36 w-36">
        <div className="absolute inset-0 rounded-full border-4 border-slate-800" />
        <div className="absolute inset-0 rounded-full border-4 border-transparent border-t-teal-400 animate-spin-slow" />
        <div className="absolute inset-0 flex items-center justify-center text-lg tracking-[0.35em]">VEDA</div>
      </div>
      <p className="text-slate-300">{finished ? status.greeting : waiting && !status ? "Waiting for VEDA backend..." : "Initializing Veda..."}</p>
      <ul className="w-72 space-y-1.5 text-sm" data-testid="boot-checks">
        {status && status.checks.slice(0, shown).map((c) => {
          const [icon, color] = ICON[c.status] || ICON.warn;
          return (
            <li key={c.name} className="flex gap-3 animate-fade-in">
              <span className={`w-4 text-center ${color}`}>{icon}</span>
              <span className="w-24 text-slate-300">{c.name}</span>
              <span className="flex-1 truncate text-slate-500" title={c.detail}>{c.detail}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
