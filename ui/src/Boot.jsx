import { useEffect, useState } from "react";
import { getJson, postJson } from "./api.js";

const ICON = { ok: ["OK", "var(--a)"], warn: ["!!", "var(--warn)"], fail: ["XX", "var(--bad)"] };

// Module-level defaults: stable identities, so effects do not re-run on every render.
const loadStatus = () => getJson("/status");
const speakText = (text) => postJson("/speak", { text });
const goHud = () => { window.location.hash = "#/"; };

/** Boot sequence: the wordmark scans in, the checks appear one by one, the greeting is spoken, then it fades to the HUD. */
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
    <div className={`flex h-full flex-col items-center justify-center gap-8 transition-opacity duration-500 ${leaving ? "opacity-0" : "opacity-100"}`}>
      <div className="relative overflow-hidden px-10 py-6">
        <h1 className="text-5xl font-semibold uppercase tracking-[0.7em] text-a" style={{ textShadow: "0 0 30px rgb(var(--glow) / .7)" }}>Veda</h1>
        <div className="absolute inset-x-0 top-0 h-1/2 animate-[scan_1.8s_linear_infinite] bg-gradient-to-b from-transparent via-[rgb(var(--glow)/.25)] to-transparent" />
        <div className="mt-3 h-px w-full bg-[var(--a)] opacity-60" />
      </div>
      <p className="label" style={{ color: "var(--ink)" }}>{finished ? status.greeting : waiting && !status ? "Waiting for VEDA backend..." : "Initializing..."}</p>
      <ul className="w-80 space-y-1.5 text-sm" data-testid="boot-checks">
        {status && status.checks.slice(0, shown).map((c) => {
          const [icon, color] = ICON[c.status] || ICON.warn;
          return (
            <li key={c.name} className="rise flex gap-3">
              <span className="num w-6 text-xs" style={{ color }}>{icon}</span>
              <span className="w-24 text-ink">{c.name}</span>
              <span className="flex-1 truncate text-dim" title={c.detail}>{c.detail}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
