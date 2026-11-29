import { useEffect, useRef, useState } from "react";
import { formatBytes } from "../api.js";

/** Approval card for a dry-run proposal. */
function ApprovalCard({ msg, onApprove, onReject }) {
  const p = msg.proposal;
  return (
    <div className="mt-2 rounded-xl border border-slate-200 dark:border-slate-600 p-3 font-sans text-sm">
      {p.kind === "trash" && (
        <div className="mb-2">{p.count} files, {formatBytes(p.total_bytes)} to the Recycle Bin</div>
      )}
      {msg.decided ? (
        <div className="text-slate-500">{msg.decided}</div>
      ) : (
        <div className="flex gap-2">
          <button onClick={() => onApprove(msg)} className="rounded-lg bg-teal-500 px-3 py-1 text-white hover:bg-teal-600">
            {msg.second ? "Confirm again" : "Approve"}
          </button>
          <button onClick={() => onReject(msg)}
            className="rounded-lg border border-slate-300 dark:border-slate-600 px-3 py-1 hover:bg-slate-100 dark:hover:bg-slate-700">
            Reject
          </button>
        </div>
      )}
    </div>
  );
}

export default function Chat({ messages, onSend, onApprove, onReject, onUndo, busy }) {
  const [text, setText] = useState("");
  const end = useRef(null);
  useEffect(() => { end.current?.scrollIntoView?.({ behavior: "smooth" }); }, [messages]);
  const submit = (e) => {
    e.preventDefault();
    const t = text.trim();
    if (!t) return;
    setText("");
    onSend(t);
  };
  return (
    <section className="flex h-[520px] lg:h-auto min-h-0 flex-col rounded-2xl bg-white dark:bg-slate-800/70 shadow-sm">
      <div className="flex items-center justify-between px-4 pt-4">
        <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Chat</h2>
        <button onClick={onUndo} className="text-sm text-slate-500 hover:text-slate-800 dark:hover:text-white">Undo</button>
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto px-4 py-3 flex flex-col gap-2" data-testid="chat-log">
        {messages.length === 0 && (
          <p className="m-auto text-center text-sm text-slate-500">
            Ask about your PC: "what's eating my disk?", "clean junk", "system health".
          </p>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`animate-fade-in max-w-[92%] rounded-xl px-3 py-2 whitespace-pre-wrap ${
            m.role === "user" ? "self-end bg-teal-50 dark:bg-teal-900/40"
              : m.role === "error" ? "bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-300"
                : "bg-slate-100 dark:bg-slate-700/60 font-mono text-[13px]"}`}>
            {m.lang && m.lang !== "en" && <span className="mr-1 text-xs uppercase text-slate-400">{m.lang}</span>}
            {m.text}
            {m.proposal && <ApprovalCard msg={m} onApprove={onApprove} onReject={onReject} />}
          </div>
        ))}
        <div ref={end} />
      </div>
      <form onSubmit={submit} className="flex gap-2 p-3 border-t border-slate-200 dark:border-slate-700">
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a message..."
          aria-label="message"
          className="flex-1 rounded-lg border border-slate-300 dark:border-slate-600 bg-transparent px-3 py-2 outline-none focus:border-teal-500" />
        <button disabled={busy} className="rounded-lg bg-teal-500 px-4 text-white hover:bg-teal-600 disabled:opacity-50">
          {busy ? "..." : "Send"}
        </button>
      </form>
    </section>
  );
}
