import { useCallback, useEffect, useRef, useState } from "react";
import { getJson } from "../api.js";

const loadPending = () => getJson("/pending"); // stable identity for the effect below

/**
 * The approval card: anything VEDA wants to do that changes your PC shows here, on every screen, with the exact dry
 * run. Approve / reject by click, or just say "yes" / "no" out loud.
 */
export function Approvals({ post, bump = 0, load = loadPending, refreshMs = 3000 }) {
  const [items, setItems] = useState([]);
  const [second, setSecond] = useState({});
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(() => load().then((l) => setItems(l)).catch(() => {}), [load]);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, refreshMs);
    return () => clearInterval(t);
  }, [refresh, refreshMs, bump]);
  useEffect(() => {
    if (!result) return undefined;
    const t = setTimeout(() => setResult(null), 9000);
    return () => clearTimeout(t);
  }, [result]);

  const act = async (fn) => {
    setBusy(true);
    try { await fn(); } catch { setResult("Can't reach VEDA."); }
    setBusy(false);
    refresh();
  };
  const approve = (p) => act(async () => {
    const r = await post(`/proposals/${p.id}/approve`, { second_confirm: !!second[p.id] });
    if (r.needs_second_confirm) { setSecond((s) => ({ ...s, [p.id]: true })); setResult(r.text); } else setResult(r.text);
  });
  const reject = (p) => act(async () => { setResult((await post(`/proposals/${p.id}/reject`)).message); });

  if (items.length === 0 && !result) return null;
  const p = items[0];
  return (
    <aside className="panel rise fixed bottom-14 right-4 z-30 w-[min(460px,calc(100vw-2rem))]" role="dialog" aria-label="Approval needed" data-testid="approval"
      style={{ borderColor: "var(--warn)" }}>
      {p ? (
        <>
          <div className="panel-title" style={{ color: "var(--warn)" }}>Approval needed{items.length > 1 ? ` (+${items.length - 1} more)` : ""}</div>
          <pre className="mt-2 max-h-52 overflow-auto whitespace-pre-wrap text-sm" data-testid="approval-text">{p.summary}</pre>
          {second[p.id] && <p className="mt-2 text-xs" style={{ color: "var(--warn)" }}>This is a large job: press the button again to confirm.</p>}
          <div className="mt-3 flex gap-2">
            <button className="btn btn-on" disabled={busy} onClick={() => approve(p)} data-testid="approve">{second[p.id] ? "Confirm again" : "Approve"}</button>
            <button className="btn btn-bad" disabled={busy} onClick={() => reject(p)} data-testid="reject">Reject</button>
          </div>
          {result && <p className="mt-2 text-xs text-dim">{result}</p>}
        </>
      ) : <p className="text-sm" data-testid="approval-result">{result}</p>}
    </aside>
  );
}

/** The last thing said and the answer: a short-lived card instead of a chat history. */
export function Reply({ turn, onClose }) {
  if (!turn) return null;
  return (
    <div className="panel rise fixed bottom-14 left-4 z-20 w-[min(560px,calc(100vw-2rem))]" role="status" data-testid="reply">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          {turn.heard && <div className="label mb-1 truncate">You: {turn.heard}</div>}
          <p className="whitespace-pre-wrap text-sm leading-relaxed">{turn.reply}</p>
        </div>
        <button className="text-dim hover:text-a" onClick={onClose} aria-label="close">x</button>
      </div>
    </div>
  );
}

/** A hidden command line for when the microphone is muted: open it with "/" or Ctrl+K. */
export function CommandBar({ open, onClose, onSend, busy }) {
  const input = useRef(null);
  const [text, setText] = useState("");
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  if (!open) return null;
  const submit = (e) => {
    e.preventDefault();
    const t = text.trim();
    if (t) { onSend(t); setText(""); onClose(); }
  };
  return (
    <form onSubmit={submit} className="panel rise fixed left-1/2 top-24 z-40 w-[min(640px,calc(100vw-2rem))] -translate-x-1/2" role="search" data-testid="command-bar">
      <label className="label" htmlFor="cmd">Type a command</label>
      <input id="cmd" ref={input} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); }} autoComplete="off" spellCheck="false"
        placeholder="show me the system screen, remind me in 10 minutes to stretch..."
        className="mt-1 w-full border-0 border-b border-[rgb(var(--glow)/.5)] bg-transparent py-2 text-lg text-ink outline-none placeholder:text-dim" />
    </form>
  );
}
