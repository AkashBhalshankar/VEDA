import { useCallback, useEffect, useRef, useState } from "react";
import { postJson } from "./api.js";
import { useLive } from "./useLive.js";
import { Equalizer } from "./components/kit.jsx";
import { Approvals, CommandBar, Reply } from "./components/Overlays.jsx";
import Home from "./screens/Home.jsx";
import Study from "./screens/Study.jsx";
import System from "./screens/System.jsx";
import Day from "./screens/Day.jsx";
import Dev from "./screens/Dev.jsx";
import Files from "./screens/Files.jsx";
import Activity from "./screens/Activity.jsx";
import Control, { ACCENTS } from "./screens/Control.jsx";

export const SCREENS = [
  ["home", "Home"], ["study", "Study"], ["system", "System"], ["day", "My day"], ["dev", "Dev"], ["files", "Files"],
  ["activity", "Activity"], ["control", "Control"],
];

const STATE_TEXT = {
  idle: "Say 'Hey Veda'", listening: "Listening", thinking: "Thinking", speaking: "Speaking",
  muted: "Muted", off: "Voice off",
};

const ACCENT_DOT = { arc: "#4cc9f0", stark: "#ffb703", violet: "#b794ff" };

function savedAccent() {
  const asked = new URLSearchParams(window.location.search).get("accent"); // /hud/?accent=stark previews a colour
  if (asked && ACCENT_DOT[asked]) return asked;
  try {
    const a = localStorage.getItem("veda-accent");
    if (a && ACCENT_DOT[a]) return a;
  } catch { /* storage blocked */ }
  return "arc";
}

/** Typed commands, alert buttons and the last answer. There is no chat history: VEDA answers by voice and screens. */
function useCommands(post) {
  const [turn, setTurn] = useState(null);
  const [busy, setBusy] = useState(false);
  const [bump, setBump] = useState(0);
  const session = useRef(null);
  const run = useCallback(async (path, body) => {
    setBusy(true);
    try {
      const r = await post(path, { ...body, session_id: session.current });
      session.current = r.session_id || session.current;
      setTurn({ heard: body.message || body.command, reply: r.text });
    } catch {
      setTurn({ reply: "Can't reach VEDA. Is the backend running?" });
    }
    setBusy(false);
    setBump((n) => n + 1);
  }, [post]);
  return {
    turn, setTurn, busy, bump,
    send: (message) => run("/chat", { message }),
    alertAction: (command) => run("/alerts/action", { command }),
    undo: async () => {
      setBusy(true);
      try { setTurn({ reply: (await post("/undo")).message }); } catch { setTurn({ reply: "Can't reach VEDA." }); }
      setBusy(false);
      setBump((n) => n + 1);
    },
  };
}

export default function Hud({ connect, post = postJson, load, loadPending }) {
  const cmd = useCommands(post);
  const live = useLive((t) => cmd.setTurn({ heard: t.heard, reply: t.reply }), connect);
  const { metrics, voice, connected, heard, muted, notice, dismissNotice } = live;
  const [screen, setScreen] = useState(() => {
    const wanted = (window.location.hash || "").replace(/^#\/?/, "");  // #/system opens the System screen
    return SCREENS.some(([id]) => id === wanted) ? wanted : "home";
  });
  const [accent, setAccentState] = useState(savedAccent);
  const [typing, setTyping] = useState(false);

  useEffect(() => { document.documentElement.dataset.accent = accent; }, [accent]);
  const setAccent = (a) => {
    setAccentState(a);
    try { localStorage.setItem("veda-accent", a); } catch { /* private mode */ }
  };
  useEffect(() => { if (live.navigate) setScreen(live.navigate.screen); }, [live.navigate]); // "show me the system screen"

  useEffect(() => {
    const onKey = (e) => {
      const inField = /input|textarea/i.test(e.target?.tagName || "");
      if ((e.ctrlKey && e.key.toLowerCase() === "k") || (e.key === "/" && !inField)) { e.preventDefault(); setTyping(true); return; }
      if (e.key === "Escape") { setTyping(false); cmd.setTurn(null); return; }
      if (!inField && !e.ctrlKey && !e.altKey && /^[1-8]$/.test(e.key)) setScreen(SCREENS[Number(e.key) - 1][0]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cmd]);

  const toggleMute = () => post("/voice/mute", { muted: !muted }).catch(() => {});
  const state = muted ? "muted" : voice;
  const bump = cmd.bump + live.proposalPulse;
  const props = { live, load, bump, send: cmd.send, busy: cmd.busy, post };
  const view = {
    home: <Home {...props} onAlert={cmd.alertAction} />,
    study: <Study {...props} />,
    system: <System {...props} />,
    day: <Day {...props} />,
    dev: <Dev {...props} />,
    files: <Files {...props} />,
    activity: <Activity {...props} onUndo={cmd.undo} />,
    control: <Control {...props} accent={accent} setAccent={setAccent} muted={muted} toggleMute={toggleMute} />,
  }[screen];

  return (
    <div className="flex h-full flex-col text-ink">
      <header className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-[rgb(var(--glow)/.2)] px-4 py-2.5 sm:px-6">
        <h1 className="text-xl font-semibold uppercase tracking-[0.5em] text-a" style={{ textShadow: "0 0 18px rgb(var(--glow) / .6)" }}>Veda</h1>
        <div className="flex items-center gap-3" data-testid="voice-chip" data-state={state}>
          <Equalizer state={state} />
          <span className="label" style={{ color: "var(--ink)" }}>{STATE_TEXT[state] || STATE_TEXT.off}</span>
        </div>
        {heard && (
          <span className="max-w-[44ch] truncate text-sm text-dim" data-testid="heard" title={heard.text} role="status">
            {heard.woke ? `Heard: "${heard.text}"` : `Heard "${heard.text}" - say "Hey Veda" first`}
          </span>
        )}
        <span className="flex-1" />
        {voice !== "off" && (
          <button className={`btn ${muted ? "btn-bad" : ""}`} onClick={toggleMute} aria-pressed={muted} data-testid="mute"
            title="Mute / unmute the microphone (Ctrl+Alt+M)">{muted ? "Unmute" : "Mute"}</button>
        )}
        <button className="btn" onClick={() => setTyping(true)} title="Type a command (/ or Ctrl+K)" data-testid="open-command">Type</button>
      </header>

      {notice && (
        <div className="mx-4 mt-3 flex flex-wrap items-center gap-3 border border-[var(--a)] bg-[rgb(var(--glow)/.12)] px-3 py-2 text-sm sm:mx-6" role="alert" data-testid="notice">
          <span className="label" style={{ color: "var(--a)" }}>{{ reminder: "Reminder", notice: "VEDA" }[notice.kind] || "Focus"}</span>
          <span className="flex-1">{notice.text}</span>
          {notice.kind === "reminder" && (
            <button className="btn" onClick={() => { cmd.send("snooze for 10 minutes"); dismissNotice(); }}>Snooze 10 min</button>
          )}
          <button className="btn" onClick={dismissNotice}>Dismiss</button>
        </div>
      )}
      {!connected && (
        <div className="mx-4 mt-3 border border-[var(--warn)] px-3 py-2 text-sm sm:mx-6" style={{ color: "var(--warn)" }} role="status">
          {metrics ? "Backend offline - retrying..." : "Connecting to VEDA..."}
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <nav className="flex w-14 shrink-0 flex-col gap-1 border-r border-[rgb(var(--glow)/.2)] py-3 sm:w-40" aria-label="screens">
          {SCREENS.map(([id, name], i) => (
            <button key={id} onClick={() => setScreen(id)} aria-current={screen === id ? "page" : undefined} data-testid={`nav-${id}`}
              className={`flex items-center gap-3 px-3 py-2 text-left text-sm uppercase tracking-[0.18em] transition-colors ${screen === id
                ? "border-l-2 border-a bg-[rgb(var(--glow)/.14)] text-a" : "border-l-2 border-transparent text-dim hover:text-ink"}`}>
              <span className="num text-xs opacity-70">{i + 1}</span><span className="hidden sm:inline">{name}</span>
            </button>
          ))}
          <span className="flex-1" />
          <div className="hidden px-3 text-[10px] leading-relaxed tracking-wider text-dim sm:block">Say "show me the system screen". Press / to type.</div>
        </nav>
        <main className="min-w-0 flex-1 overflow-y-auto p-4 pb-24 sm:p-6 sm:pb-24" key={screen}>{view}</main>
      </div>

      <footer className="flex items-center justify-between border-t border-[rgb(var(--glow)/.2)] px-4 py-1.5 text-[11px] uppercase tracking-[0.2em] text-dim sm:px-6">
        <span>{connected ? "Online" : "Offline"}</span>
        <span className="hidden sm:inline">1-8 screens - / type - Ctrl+Alt+M mute</span>
        <span className="flex items-center gap-2" aria-label="accent colour">
          {ACCENTS.map(([k, n]) => (
            <button key={k} onClick={() => setAccent(k)} title={n} aria-label={n} aria-pressed={accent === k}
              className="h-2.5 w-5" style={{ background: ACCENT_DOT[k], opacity: accent === k ? 1 : 0.35 }} />
          ))}
        </span>
      </footer>

      <Approvals post={post} bump={bump} load={loadPending} />
      <Reply turn={cmd.turn} onClose={() => cmd.setTurn(null)} />
      <CommandBar open={typing} onClose={() => setTyping(false)} onSend={cmd.send} busy={cmd.busy} />
    </div>
  );
}
