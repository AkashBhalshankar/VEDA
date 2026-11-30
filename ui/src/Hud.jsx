import { useCallback, useRef, useState } from "react";
import { postJson } from "./api.js";
import { useLive } from "./useLive.js";
import Ring from "./components/Ring.jsx";
import Alerts from "./components/Alerts.jsx";
import Briefing from "./components/Briefing.jsx";
import Chat from "./components/Chat.jsx";

const CHIP = {
  idle: ["Say 'Hey Veda' or tap Ctrl+Space", "bg-teal-500"],
  listening: ["Listening...", "bg-red-400 animate-pulse-fast"],
  thinking: ["Thinking...", "bg-amber-400 animate-pulse-fast"],
  speaking: ["Speaking...", "bg-teal-500 animate-pulse-fast"],
  muted: ["Muted - not listening", "bg-slate-400"],
  off: ["Voice off", "bg-slate-400"],
};

function scoreColor(s) {
  if (s >= 80) return "text-teal-500";
  if (s >= 60) return "text-amber-500";
  return "text-red-400";
}

function uptime(sec) {
  const h = Math.floor((sec || 0) / 3600);
  return h >= 24 ? `up ${Math.floor(h / 24)}d ${h % 24}h` : `up ${h}h`;
}

/** Chat state shared by typed chat, alert buttons and voice turns. */
export function useChat(post = postJson) {
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const session = useRef(null);
  const nextId = useRef(1);
  const add = useCallback((m) => setMessages((list) => [...list, { id: nextId.current++, ...m }]), []);
  const update = (id, patch) => setMessages((list) => list.map((m) => (m.id === id ? { ...m, ...patch } : m)));

  const showReply = useCallback((r) => {
    session.current = r.session_id || session.current;
    const proposal = r.proposal && r.proposal.status === "proposed" ? r.proposal : null;
    add({ role: "veda", text: r.text, proposal });
  }, [add]);

  const run = useCallback(async (fn) => {
    setBusy(true);
    try { await fn(); } catch { add({ role: "error", text: "Can't reach VEDA. Is the backend running?" }); }
    setBusy(false);
  }, [add]);

  const send = (text) => run(async () => {
    add({ role: "user", text });
    showReply(await post("/chat", { message: text, session_id: session.current }));
  });

  const alertAction = (command) => run(async () => {
    add({ role: "user", text: command });
    showReply(await post("/alerts/action", { command, session_id: session.current }));
  });

  const approve = (msg) => run(async () => {
    const r = await post(`/proposals/${msg.proposal.id}/approve`,
      { session_id: session.current, second_confirm: !!msg.second });
    session.current = r.session_id || session.current;
    if (r.needs_second_confirm) {
      update(msg.id, { second: true });
      add({ role: "veda", text: r.text });
    } else {
      update(msg.id, { decided: r.text });
    }
  });

  const reject = (msg) => run(async () => {
    const r = await post(`/proposals/${msg.proposal.id}/reject`);
    update(msg.id, { decided: r.message });
  });

  const undo = () => run(async () => add({ role: "veda", text: (await post("/undo")).message }));

  const voiceTurn = useCallback((t) => {
    if (t.heard) add({ role: "user", text: t.heard, lang: t.language });
    add({ role: "veda", text: t.reply, lang: t.language,
      proposal: t.proposal && t.proposal.status === "proposed" ? t.proposal : null });
  }, [add]);

  return { messages, busy, send, alertAction, approve, reject, undo, voiceTurn };
}

export default function Hud({ connect, post = postJson, loadBriefing }) {
  const chat = useChat(post);
  const { metrics, voice, connected, heard, muted, notice, dismissNotice } = useLive(chat.voiceTurn, connect);
  const toggleMute = () => post("/voice/mute", { muted: !muted }).catch(() => {});
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || "light");
  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("veda-theme", next); } catch { /* private mode */ }
    setTheme(next);
  };
  const [chipText, chipDot] = CHIP[muted ? "muted" : voice] || CHIP.off;
  const m = metrics || {};
  const battery = m.battery ? `battery ${m.battery.percent}%${m.battery.plugged ? " (charging)" : ""}` : "";

  return (
    <div className="h-full flex flex-col bg-slate-50 text-slate-800 dark:bg-slate-900 dark:text-slate-100">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 sm:px-6 py-3">
        <h1 className="text-xl font-semibold tracking-[0.3em]">VEDA</h1>
        <span className={`text-lg font-semibold tabular-nums ${scoreColor(m.score ?? 100)}`} title={(m.score_reasons || []).join(", ")}
          data-testid="score">
          {metrics ? `${m.score}/100` : "--"}
        </span>
        <span className="flex-1" />
        <span className="flex items-center gap-2 rounded-full bg-white dark:bg-slate-800 px-3 py-1 text-sm shadow-sm" data-testid="voice-chip">
          <span className={`h-2.5 w-2.5 rounded-full ${chipDot}`} />{chipText}
        </span>
        {heard && (
          <span className="max-w-[40ch] truncate text-sm text-slate-500 dark:text-slate-400" data-testid="heard"
            title={heard.text} role="status">
            {heard.woke ? `Heard: "${heard.text}"` : `Heard "${heard.text}" - say "Hey Veda" first`}
          </span>
        )}
        {voice !== "off" && (
          <button onClick={toggleMute} aria-pressed={muted} data-testid="mute"
            title="Mute / unmute the microphone (Ctrl+Alt+M)"
            className={`rounded-full px-3 py-1 text-sm font-medium ${muted
              ? "bg-red-500 text-white hover:bg-red-600"
              : "bg-white text-slate-700 shadow-sm hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"}`}>
            {muted ? "Unmute" : "Mute"}
          </button>
        )}
        <button onClick={toggleTheme} className="rounded-full px-3 py-1 text-sm hover:bg-slate-200 dark:hover:bg-slate-700" aria-label="toggle theme">
          {theme === "dark" ? "Light" : "Dark"}
        </button>
      </header>
      {notice && (
        <div className="mx-4 sm:mx-6 mb-2 flex flex-wrap items-center gap-3 rounded-lg bg-teal-100 px-3 py-2 text-sm text-teal-900 dark:bg-teal-900/40 dark:text-teal-100"
          role="alert" data-testid="notice">
          <span className="font-semibold">{{ reminder: "Reminder", notice: "VEDA" }[notice.kind] || "Focus"}</span>
          <span className="flex-1">{notice.text}</span>
          {notice.kind === "reminder" && (
            <button className="rounded-full bg-white/70 px-3 py-0.5 hover:bg-white dark:bg-slate-800 dark:hover:bg-slate-700"
              onClick={() => { chat.send("snooze for 10 minutes"); dismissNotice(); }}>Snooze 10 min</button>
          )}
          <button className="rounded-full bg-white/70 px-3 py-0.5 hover:bg-white dark:bg-slate-800 dark:hover:bg-slate-700"
            onClick={dismissNotice}>Dismiss</button>
        </div>
      )}
      {!connected && (
        <div className="mx-4 sm:mx-6 mb-2 rounded-lg bg-amber-100 px-3 py-2 text-sm text-amber-800 dark:bg-amber-900/40 dark:text-amber-200" role="status">
          {metrics ? "Backend offline - retrying..." : "Connecting to VEDA..."}
        </div>
      )}
      <main className="flex-1 min-h-0 overflow-y-auto lg:overflow-hidden grid gap-4 px-4 sm:px-6 pb-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,420px)]">
        <div className="flex flex-col gap-4 lg:min-h-0 lg:overflow-y-auto">
          <section className="rounded-2xl bg-white dark:bg-slate-800/70 p-6 shadow-sm flex flex-wrap justify-around gap-6">
            <Ring label="CPU" value={m.cpu} color="var(--color-cpu)" sub={m.temps?.available ? `${Math.max(...m.temps.sensors.map((s) => s.celsius))}°C` : uptime(m.uptime_sec)} />
            <Ring label="RAM" value={m.ram} color="var(--color-ram)" sub={battery} />
            <Ring label={`Disk ${(m.disk_mount || "").replace("\\", "")}`.trim()} value={m.disk} color="var(--color-disk)" sub="system drive" />
          </section>
          <div className="grid gap-4 md:grid-cols-2">
            <Alerts alerts={m.alerts} onAction={chat.alertAction} busy={chat.busy} />
            <Briefing load={loadBriefing} />
          </div>
        </div>
        <Chat messages={chat.messages} onSend={chat.send} onApprove={chat.approve} onReject={chat.reject}
          onUndo={chat.undo} busy={chat.busy} />
      </main>
    </div>
  );
}
