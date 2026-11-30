import { useCallback, useEffect, useRef, useState } from "react";
import { getJson, postJson } from "./api.js";
import { useLive } from "./useLive.js";
import RoboOrb, { LOOKS } from "./components/RoboOrb.jsx";
import Cards from "./components/Cards.jsx";

const STATE_TEXT = { idle: "Ready", listening: "Listening...", thinking: "Thinking...", speaking: "Speaking", muted: "Muted",
  offline: "Offline", off: "Voice off" };
const AUTO_CLOSE_MS = 22000;

function savedLook() {
  const asked = new URLSearchParams(window.location.search).get("look"); // /hud/?look=aurora previews a look
  if (asked && LOOKS.includes(asked)) return asked;
  try {
    const v = localStorage.getItem("veda-look");
    if (v && LOOKS.includes(v)) return v;
  } catch { /* storage blocked */ }
  return "robot";
}

/** Opens the dashboard: via the Electron or Tauri shell bridge, or in a plain browser by switching route. */
export function openHud(win = window) {
  if (win.veda?.showMain) return win.veda.showMain();
  const invoke = win.__TAURI__?.core?.invoke;
  if (invoke) return invoke("show_main");
  win.location.hash = "#/";
  return undefined;
}

const openLink = (url, win = window) => (win.veda?.openLink ? win.veda.openLink(url) : win.open(url, "_blank", "noopener"));

/** Reveals text a few letters at a time, like VEDA is writing it. Returns [shown text, finished, skip]. */
export function useTypewriter(text, charsPerSec = 90) {
  const [n, setN] = useState(0);
  useEffect(() => {
    setN(0);
    if (!text) return undefined;
    const step = Math.max(1, Math.round(charsPerSec / 30));
    const t = setInterval(() => setN((v) => (v >= text.length ? v : v + step)), 33);
    return () => clearInterval(t);
  }, [text, charsPerSec]);
  const shown = (text || "").slice(0, n);
  return [shown, n >= (text || "").length, () => setN((text || "").length)];
}

function Reply({ text }) {
  const [shown, done, skip] = useTypewriter(text);
  return <p className={`cmp-reply text-sm ${done ? "" : "caret"}`} onClick={skip} data-testid="cmp-reply" data-done={done}>{shown}</p>;
}

/**
 * The whole VEDA interface: one floating robot orb you can drag. Talk to it (or click it) and a panel opens beside it
 * that writes the answer and shows cards that fit the answer (weather, links, files, study plan...).
 */
export default function Orb({ connect, post = postJson, load = getJson }) {
  const [turn, setTurn] = useState(null); // { heard, reply, intent, data, proposal } - the thing on screen
  const [thinking, setThinking] = useState(false);
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState({ x: "right", y: "bottom" });
  const [hover, setHover] = useState(false);
  const [focused, setFocused] = useState(false);
  const [text, setText] = useState("");
  const [look, setLookState] = useState(savedLook);
  const setLook = (v) => { setLookState(v); try { localStorage.setItem("veda-look", v); } catch { /* private mode */ } };
  const session = useRef(null);
  const input = useRef(null);
  const panelRef = useRef(null);
  const drag = useRef(null);

  const live = useLive((t) => {
    setTurn({ heard: t.heard, reply: t.reply, intent: t.intent, data: t.data, proposal: t.proposal });
    setThinking(false);
    setOpen(true);
  }, connect);
  const { voice, connected, muted, heard } = live;
  const state = !connected ? "offline" : muted ? "muted" : voice === "off" ? "idle" : voice;

  useEffect(() => {
    document.body.classList.add("orb-mode");
    return () => document.body.classList.remove("orb-mode");
  }, []);

  // open by itself when you start talking to it
  useEffect(() => { if (voice === "listening" || voice === "thinking") setOpen(true); }, [voice]);
  useEffect(() => { if (heard && heard.woke) setOpen(true); }, [heard]);

  // the Electron window follows the panel: size, side (it grows toward the middle of the screen) and tray clicks
  useEffect(() => {
    const off1 = window.veda?.onAnchor?.((a) => setAnchor({ x: a.x, y: a.y }));
    const off2 = window.veda?.onTogglePanel?.(() => setOpen((o) => !o));
    return () => { off1?.(); off2?.(); };
  }, []);
  useEffect(() => {
    if (!window.veda?.layout) return undefined;
    if (!open) { window.veda.layout(false); return undefined; }
    const send = () => window.veda.layout(true, (panelRef.current?.offsetHeight || 260) + 4);
    send();
    const ro = typeof ResizeObserver !== "undefined" && panelRef.current ? new ResizeObserver(send) : null;
    ro?.observe(panelRef.current);
    return () => ro?.disconnect();
  }, [open]);

  // close again when it has gone quiet (not while you hover, type, or VEDA is busy)
  useEffect(() => {
    if (!open || hover || focused || thinking || !["idle", "off"].includes(voice)) return undefined;
    const t = setTimeout(() => setOpen(false), AUTO_CLOSE_MS);
    return () => clearTimeout(t);
  }, [open, hover, focused, thinking, voice, turn]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const send = useCallback(async (message) => {
    const m = (message || "").trim();
    if (!m) return;
    setOpen(true);
    setThinking(true);
    setTurn({ heard: m, reply: "", intent: null, data: null });
    try {
      const r = await post("/chat", { message: m, session_id: session.current });
      session.current = r.session_id || session.current;
      setTurn({ heard: m, reply: r.text, intent: r.intent, data: r.data, proposal: r.proposal });
    } catch {
      setTurn({ heard: m, reply: "I can't reach my brain right now. Is the VEDA backend running?", intent: null });
    }
    setThinking(false);
  }, [post]);

  const submit = (e) => { e.preventDefault(); send(text); setText(""); };
  const toggleMute = () => post("/voice/mute", { muted: !muted }).catch(() => {});

  // drag the orb around the screen; a click without moving toggles the panel. Mouse events on the window keep
  // tracking even when the cursor leaves the small orb window while you drag.
  const down = (e) => {
    if (e.button !== 0) return;
    drag.current = { x: e.screenX, y: e.screenY, moved: 0 };
    const move = (ev) => {
      const d = drag.current;
      if (!d) return;
      const dx = ev.screenX - d.x;
      const dy = ev.screenY - d.y;
      d.moved += Math.abs(dx) + Math.abs(dy);
      if (d.moved > 4 && (dx || dy)) { window.veda?.moveBy?.(dx, dy); d.x = ev.screenX; d.y = ev.screenY; }
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      const d = drag.current;
      drag.current = null;
      if (d && d.moved <= 4) { setOpen((o) => !o); setTimeout(() => input.current?.focus(), 80); }
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };

  const above = anchor.y === "bottom";
  const panel = open && (
    <section ref={panelRef} className="panel cmp-panel rise w-full" role="dialog" aria-label="VEDA" data-testid="cmp-panel"
      onPointerEnter={() => setHover(true)} onPointerLeave={() => setHover(false)}>
      <header className="mb-2 flex items-center justify-between gap-2">
        <h2 className="panel-title">Veda <span className="label ml-2" data-testid="cmp-state">{STATE_TEXT[state] || state}</span></h2>
        <div className="flex gap-1.5">
          {connected && voice !== "off" && <button className="chip" onClick={toggleMute} aria-pressed={muted} data-testid="cmp-mute">{muted ? "Unmute" : "Mute"}</button>}
          <button className="chip" onClick={() => setLook(LOOKS[(LOOKS.indexOf(look) + 1) % LOOKS.length])} data-testid="cmp-look"
            title="Change how I look">Look: {look}</button>
          <button className="chip" onClick={() => openHud()} data-testid="cmp-dashboard" title="Open the dashboard">Dashboard</button>
          <button className="chip" onClick={() => setOpen(false)} aria-label="Hide" data-testid="cmp-close">x</button>
        </div>
      </header>
      <div className="max-h-[420px] space-y-2.5 overflow-y-auto pr-1">
        {turn?.heard && <div className="text-xs text-dim" data-testid="cmp-heard"><span className="label mr-2">You</span>{turn.heard}</div>}
        {!turn && heard && <div className="text-xs text-dim" data-testid="cmp-heard"><span className="label mr-2">Heard</span>{heard.text}</div>}
        {!turn && !heard && <p className="text-sm text-dim">Say "Hey Veda", or type below.</p>}
        {thinking && !turn?.reply && <p className="text-sm text-dim blink" data-testid="cmp-thinking">Thinking...</p>}
        {turn?.reply ? <Reply key={turn.reply} text={turn.reply} /> : null}
        <Cards turn={turn} live={live} load={load} post={post} open={openLink} send={send} onChange={() => {}} />
      </div>
      <form className="mt-3 flex gap-2" onSubmit={submit}>
        <input ref={input} className="min-w-0 flex-1 border border-[rgb(var(--glow)/.4)] bg-black/30 px-3 py-1.5 text-sm outline-none focus:border-[var(--a)]"
          placeholder="Type to VEDA..." aria-label="Type to VEDA" value={text} onChange={(e) => setText(e.target.value)}
          onFocus={() => setFocused(true)} onBlur={() => setFocused(false)} data-testid="cmp-input" />
        <button className="btn btn-on" type="submit" disabled={!text.trim()}>Send</button>
      </form>
    </section>
  );
  const orb = (
    <button className="grid shrink-0 cursor-grab place-items-center active:cursor-grabbing" style={{ width: 104, height: 104, touchAction: "none" }}
      onMouseDown={down}
      title="VEDA - click to talk, drag to move" aria-label={`VEDA ${STATE_TEXT[state] || state}. Click to ${open ? "hide" : "open"}`}
      data-testid="orb" data-state={state}>
      <RoboOrb state={state} look={look} size={60} />
    </button>
  );
  return (
    <div className={`flex h-full flex-col ${above ? "justify-end" : "justify-start"} ${anchor.x === "right" ? "items-end" : "items-start"}`}
      style={{ gap: 6 }} data-testid="companion">
      {above ? <>{panel}{orb}</> : <>{orb}{panel}</>}
    </div>
  );
}
