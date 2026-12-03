import { useEffect, useState } from "react";
import { formatBytes, getJson } from "../api.js";
import { Bar } from "./kit.jsx";

const host = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
const lines = (text) => (text || "").split("\n").map((l) => l.trim()).filter(Boolean);

/** What to offer next, by what VEDA just did. Each chip is sent as if you had said it. */
export const CHIPS = {
  disk_usage: ["Clean junk", "Largest files", "Old files"], largest_files: ["Clean junk", "Old files"],
  system_health: ["Top processes", "Temperatures"], top_processes: ["System health"], find_junk: ["Clean junk"],
  set_reminder: ["List my reminders"], list_reminders: ["Add a reminder"], list_todos: ["Add a to-do"],
  weather: ["Weather tomorrow"], open_app: ["Take a screenshot"], study_today: ["Start studying", "What did I miss", "Study progress"],
  study_missed: ["Start studying", "Study progress"],
  study_start: ["Mark this task done", "Study progress"], study_done: ["Start studying", "Study progress"],
  history_recall: ["Forget our conversations"], fun_joke: ["Another joke", "Tell me something wise"],
  web_search: ["Research this topic"], open_site: [], voice_switch: ["Use a male voice", "Change your voice"],
  routine_briefing: ["What's my study plan"], llm: [],
};

function Weather({ d }) {
  return (
    <div className="card" data-testid="card-weather">
      <div className="flex items-end justify-between gap-3">
        <div>
          <div className="label">{d.city}</div>
          <div className="num text-5xl font-semibold leading-none" style={{ color: "var(--a)" }}>{d.temp_c}&deg;</div>
          <div className="mt-1 text-sm capitalize">{d.desc}</div>
        </div>
        <div className="num space-y-0.5 text-right text-xs text-dim">
          <div>feels {d.feels_c}&deg;</div><div>{d.lo_c}&deg; / {d.hi_c}&deg;</div>
          <div>rain {d.rain_chance}%</div><div>humidity {d.humidity}%</div><div>wind {d.wind_kmph} km/h</div>
        </div>
      </div>
    </div>
  );
}

function Link({ title, url, sub, open }) {
  return (
    <li className="flex items-start justify-between gap-3 border-t border-[rgb(var(--glow)/.14)] py-1.5 first:border-0">
      <div className="min-w-0">
        <div className="truncate text-sm">{title}</div>
        <div className="truncate text-xs text-dim">{sub || host(url)}</div>
      </div>
      <button className="chip shrink-0" onClick={() => open(url)} aria-label={`Open ${title}`}>Open</button>
    </li>
  );
}

function Files({ d }) {
  const rows = (d.files || []).slice(0, 6);
  return (
    <ul className="card space-y-1 text-sm" data-testid="card-files">
      {rows.map((f) => (
        <li key={f.path} className="flex justify-between gap-3"><span className="truncate" title={f.path}>{f.path.split(/[\\/]/).pop()}</span>
          <span className="num shrink-0 text-dim">{formatBytes(f.size)}</span></li>
      ))}
    </ul>
  );
}

function Health({ live }) {
  const m = live?.metrics;
  if (!m) return null;
  return (
    <div className="card space-y-2" data-testid="card-health">
      <Bar label="CPU" value={m.cpu} /><Bar label="Memory" value={m.ram} /><Bar label={`Disk ${m.disk_mount || ""}`} value={m.disk} warn={80} bad={92} />
    </div>
  );
}

function Study({ load, post, onChange }) {
  const [st, setSt] = useState(null);
  const refresh = () => load("/panel/study").then(setSt).catch(() => {});
  useEffect(() => { refresh(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!st || !st.loaded) return null;
  const tick = async (t) => { await post("/study/task", { date: st.day.date, index: t.index, done: !t.done }); refresh(); onChange?.(); };
  const start = async () => { await post("/study/start"); onChange?.(); };
  return (
    <div className="card" data-testid="card-study">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="label">Day {st.day?.number} of {st.total_days} - {st.progress.percent}% done</div>
        {st.day && !st.day.off && <button className="chip" onClick={start}>Start studying</button>}
      </div>
      <ul className="space-y-1.5 text-sm">
        {st.tasks.slice(0, 7).map((t) => (
          <li key={t.index} className="flex items-start gap-2">
            <button className="mt-0.5 h-4 w-4 shrink-0 border" style={{ borderColor: "var(--a)", background: t.done ? "var(--a)" : "transparent" }}
              aria-label={`${t.done ? "Untick" : "Tick"} ${t.track}`} aria-pressed={t.done} onClick={() => tick(t)} />
            <span className={t.done ? "text-dim line-through" : t.state === "now" ? "font-semibold" : ""}>
              <span className="num text-xs text-dim">{t.time.split("-")[0]}</span> {t.track}: {t.task}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function List({ text }) {
  const rows = lines(text).slice(0, 9);
  return (
    <ul className="card space-y-1 text-sm" data-testid="card-list">
      {rows.map((r, i) => <li key={i}>{r.replace(/^\d+[.)]\s*/, "- ")}</li>)}
    </ul>
  );
}

function Proposal({ p, post, onChange }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const act = async (kind) => {
    setBusy(true);
    try {
      const r = await post(`/proposals/${p.id}/${kind}`, kind === "approve" ? { second_confirm: false } : undefined);
      setMsg(r.text || r.message || "Done.");
    } catch { setMsg("Can't reach VEDA."); }
    setBusy(false);
    onChange?.();
  };
  return (
    <div className="card" style={{ borderColor: "var(--warn)" }} data-testid="card-proposal">
      <div className="label" style={{ color: "var(--warn)" }}>Needs your approval</div>
      <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-xs">{p.summary}</pre>
      {msg ? <p className="mt-2 text-xs text-dim">{msg}</p> : (
        <div className="mt-2 flex gap-2">
          <button className="btn btn-on" disabled={busy} onClick={() => act("approve")} data-testid="approve">Approve</button>
          <button className="btn btn-bad" disabled={busy} onClick={() => act("reject")} data-testid="reject">Reject</button>
        </div>
      )}
    </div>
  );
}

/** The part of the panel that changes with the answer. */
export default function Cards({ turn, live, load = getJson, post, open, send, onChange }) {
  if (!turn) return null;
  const { intent, data, proposal, reply } = turn;
  const d = data && typeof data === "object" ? data : null;
  const out = [];
  if (proposal && proposal.id != null) out.push(<Proposal key="p" p={proposal} post={post} onChange={onChange} />);
  else if (intent === "weather" && d && d.temp_c != null) out.push(<Weather key="w" d={d} />);
  else if (intent === "web_search" && d && Array.isArray(d.results) && d.results.length) {
    out.push(<ul key="s" className="card" data-testid="card-results">{d.results.slice(0, 5).map((r) => <Link key={r.url} title={r.title} url={r.url} sub={host(r.url)} open={open} />)}</ul>);
  } else if (intent === "open_site" && d && d.url) {
    out.push(<ul key="o" className="card" data-testid="card-site"><Link title={`${d.name}${d.query ? `: ${d.query}` : ""}`} url={d.url} open={open} /></ul>);
  } else if ((intent === "largest_files" || intent === "disk_usage") && d && Array.isArray(d.files) && d.files.length) {
    out.push(<Files key="f" d={d} />);
  } else if (intent === "system_health") out.push(<Health key="h" live={live} />);
  else if (intent && intent.startsWith("study_") && !["study_topic_add", "study_topic_remove", "study_switch"].includes(intent)) {
    out.push(<Study key="st" load={load} post={post} onChange={onChange} />);
  } else if (intent === "history_recall" && d && Array.isArray(d.conversation)) {
    out.push(<ul key="c" className="card space-y-1.5 text-sm" data-testid="card-history">{d.conversation.map((c) => (
      <li key={c.ts}><span className="label mr-2">You</span>{c.you}<br /><span className="label mr-2">VEDA</span><span className="text-dim">{(c.veda || "").split("\n")[0]}</span></li>
    ))}</ul>);
  } else if (intent === "voice_switch" && d && Array.isArray(d.voices)) {
    out.push(<div key="v" className="card flex flex-wrap gap-2" data-testid="card-voices">{d.voices.map((v) => <button key={v} className="chip" onClick={() => send(`use the ${v} voice`)}>{v}</button>)}</div>);
  } else if (lines(reply).length >= 3 && intent && !["llm", "smalltalk", "help"].includes(intent)) {
    out.push(<List key="l" text={reply.split("\n").slice(1).join("\n") || reply} />);
  }
  const chips = intent && !proposal ? (CHIPS[intent] || []) : [];
  return (
    <>
      {out}
      {chips.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid="chips">{chips.map((c) => <button key={c} className="chip" onClick={() => send(c)}>{c}</button>)}</div>
      )}
    </>
  );
}
