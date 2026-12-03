import { useState } from "react";
import { Bar, Empty, Loading, Panel, Tag, mmss } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

const STATE_TAG = { now: ["Now", "a"], missed: ["Missed", "warn"], done: ["Done", "dim"] };

/** Your day-by-day study plan: today's schedule, a Start button, tick-offs and overall progress. */
export default function Study({ load, bump, post }) {
  const [view, setView] = useState(null); // a past or future day opened from the timeline (null = today)
  const { data, error, reload } = usePanel(view ? `study?date=${view}` : "study", { load, bump, refreshMs: 4000 });
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [name, setName] = useState("");
  const [minutes, setMinutes] = useState(30);
  if (!data) return <Panel title="Study"><Loading error={error} /></Panel>;
  if (!data.loaded) {
    return (
      <Panel title="Study plan" testId="screen-study">
        <Empty>No study plan found. Put your plan file at <span className="num">{data.file || "study_plan.json"}</span> and it appears here.</Empty>
      </Panel>
    );
  }
  const day = data.day;
  const f = data.focus || {};
  const act = async (fn) => {
    setBusy(true);
    try { await fn(); } catch { setNote("Couldn't reach VEDA."); }
    setBusy(false);
    reload();
  };
  const start = () => act(async () => { const r = await post("/study/start"); setNote(r.text || ""); });
  const addTopic = (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    act(async () => { await post("/study/topic", { name: name.trim(), minutes: Number(minutes) || 30 }); setName(""); });
  };
  const removeTopic = (t) => act(() => post("/study/topic/remove", { id: t.id }));
  const usePlan = (p) => act(async () => { await post("/study/plan", { name: p.name }); setNote(`Switched to ${p.title}.`); });
  const tick = (t) => act(() => post("/study/task", { date: day.date, index: t.index, done: !t.done }));
  const tickOld = (b) => act(() => post("/study/task", { date: b.date, index: b.index, done: true }));
  const markDay = (done) => act(async () => { await post("/study/day", { date: day.date, done }); setNote(done ? "Whole day marked done." : "Day reset."); });
  const behind = data.behind || [];
  const timeline = data.timeline || [];
  const banner = { upcoming: `Your plan starts on ${data.start}. You can begin Day 1 now.`, finished: "The plan has ended.",
    gap: "No study planned today. Showing the next study day." }[data.mode];

  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-study">
      <Panel title={data.plan} right={day ? `${day.weekday} ${day.date}` : ""} className="lg:col-span-3">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div>
            <div className="label">{day ? `Day ${day.number} of ${data.total_days} - week ${day.week}` : "No study day"}</div>
            <div className="mt-1 text-xl font-medium" data-testid="study-focus">{day ? (day.off ? "Rest day. No study today." : day.focus) : ""}</div>
            {data.viewing && (
              <p className="mt-1 text-sm" style={{ color: "var(--warn)" }} data-testid="study-viewing">
                Looking at {day.date} {day.date < data.today_date ? "(earlier)" : "(coming up)"}. Tick what you finished.{" "}
                <button className="btn" onClick={() => setView(null)} data-testid="study-back">Back to today</button>
              </p>
            )}
            {!data.viewing && banner && <p className="mt-1 text-sm" style={{ color: "var(--warn)" }} data-testid="study-banner">{banner}</p>}
          </div>
          <div className="flex items-center gap-4">
            {f.phase && f.phase !== "idle" && (
              <div className="text-right">
                <div className="label">{f.phase === "work" ? "Focus" : "Break"}</div>
                <div className="num text-4xl font-semibold" style={{ color: f.phase === "work" ? "var(--a)" : "var(--warn)" }} data-testid="study-timer">{mmss(f.remaining)}</div>
              </div>
            )}
            {day && !day.off && !data.viewing && (
              <button className="btn btn-on px-6 py-3 text-base" onClick={start} disabled={busy} data-testid="study-start">Start studying</button>
            )}
          </div>
        </div>
        {data.plans && data.plans.length > 1 && (
          <div className="mt-3 flex flex-wrap items-center gap-2" data-testid="study-plans">
            <span className="label">Plan</span>
            {data.plans.map((p) => (
              <button key={p.name} className={`btn ${p.active ? "btn-on" : ""}`} aria-pressed={p.active} onClick={() => usePlan(p)} disabled={busy}
                data-testid={`plan-${p.name}`}>{p.title.length > 34 ? `${p.title.slice(0, 32)}...` : p.title}</button>
            ))}
          </div>
        )}
        {note && <p className="mt-2 text-sm text-dim" role="status" data-testid="study-note">{note}</p>}
      </Panel>

      <Panel title={data.viewing ? `Day ${day.number}` : "Today"} right={day ? `${day.done} of ${day.total} done` : ""} className="lg:col-span-2" delay={60}>
        {day && !day.off && data.tasks.length > 0 && (
          <div className="mb-3 flex gap-2">
            <button className="btn" onClick={() => markDay(true)} disabled={busy || day.done === day.total} data-testid="day-complete">Mark whole day done</button>
            {day.done > 0 && <button className="btn" onClick={() => markDay(false)} disabled={busy} data-testid="day-reset">Reset day</button>}
          </div>
        )}
        {data.tasks.length === 0 ? <Empty>{day && day.off ? "Rest day." : "No tasks."}</Empty> : (
          <ul className="space-y-2" data-testid="study-tasks">
            {data.tasks.map((t) => {
              const tag = STATE_TAG[t.state];
              return (
                <li key={t.index} data-state={t.state}
                  className={`flex items-start gap-3 border p-2.5 ${t.state === "now" ? "border-[var(--a)] bg-[rgb(var(--glow)/.12)]" : "border-[rgb(var(--glow)/.18)]"}`}>
                  <button className="mt-0.5 h-5 w-5 shrink-0 border" aria-label={`${t.done ? "Untick" : "Tick"} ${t.track}`} aria-pressed={t.done}
                    onClick={() => tick(t)} disabled={busy} data-testid={`tick-${t.index}`}
                    style={{ borderColor: "var(--a)", background: t.done ? "var(--a)" : "transparent", color: "#04101a" }}>{t.done ? "✓" : ""}</button>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="num text-sm" style={{ color: "var(--a)" }}>{t.time}</span>
                      <span className="label">{t.track}</span>
                      {tag && <Tag tone={tag[1]}>{tag[0]}</Tag>}
                      {t.extra && <Tag tone="dim">My topic</Tag>}
                    </div>
                    <div className={`mt-0.5 text-sm ${t.done ? "text-dim line-through" : ""}`}>{t.task}</div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      <Panel title="Progress" delay={120}>
        <div className="space-y-4">
          <Bar label="Whole plan" value={data.progress.percent} color="var(--a)" testId="study-progress"
            sub={`${data.progress.done} of ${data.progress.total} tasks`} />
          {data.tracks.map((t) => (
            <Bar key={t.name} label={t.name} value={t.total ? (100 * t.done) / t.total : 0} color="var(--a2)" sub={`${t.done} of ${t.total}`} />
          ))}
        </div>
      </Panel>

      <Panel title="Catch up" right={behind.length ? `${behind.length} left` : "all done"} className="lg:col-span-2" delay={150}>
        {behind.length === 0 ? <Empty>Nothing left from earlier days.</Empty> : (
          <ul className="max-h-72 space-y-1.5 overflow-auto text-sm" data-testid="study-behind">
            {behind.slice(0, 40).map((b) => (
              <li key={`${b.date}-${b.index}`} className="flex items-start gap-2">
                <button className="mt-0.5 h-4 w-4 shrink-0 border" style={{ borderColor: "var(--a)", background: "transparent" }}
                  aria-label={`Mark ${b.track} from ${b.date} done`} onClick={() => tickOld(b)} disabled={busy} data-testid={`behind-${b.date}-${b.index}`} />
                <button className="text-left hover:underline" onClick={() => setView(b.date)}>
                  <span className="num text-xs text-dim">{b.weekday} {b.date.slice(5)}</span> {b.track}: {b.task}
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <Panel title="All days" right={`${timeline.filter((d) => d.status === "done").length} of ${timeline.length} complete`} delay={165}>
        <ul className="grid max-h-72 grid-cols-5 gap-1.5 overflow-auto" data-testid="study-timeline">
          {timeline.map((d) => {
            const color = { done: "var(--a)", partial: "var(--warn)", missed: "var(--bad)", today: "var(--a)", later: "rgb(var(--glow)/.25)" }[d.status];
            return (
              <li key={d.date}>
                <button className="num w-full border p-1 text-center text-xs" onClick={() => setView(d.date === data.today_date ? null : d.date)}
                  title={`${d.date}: ${d.focus} (${d.done}/${d.total})`} aria-label={`Day ${d.number}, ${d.status}, ${d.done} of ${d.total}`}
                  data-testid={`day-${d.date}`} data-status={d.status}
                  style={{ borderColor: color, background: d.status === "done" ? "var(--a)" : "transparent", color: d.status === "done" ? "#04101a" : "inherit",
                    outline: day && d.date === day.date ? "2px solid var(--a)" : "none" }}>
                  {d.number}
                </button>
              </li>
            );
          })}
        </ul>
        <p className="mt-2 text-xs text-dim">Green done, amber partly, red missed. Click a day to open it.</p>
      </Panel>

      <Panel title="This week" className="lg:col-span-2" delay={180}>
        <ul className="grid grid-cols-7 gap-2" data-testid="study-week">
          {data.week.map((d) => (
            <li key={d.date} className={`border p-2 text-center ${d.today ? "border-[var(--a)]" : "border-[rgb(var(--glow)/.18)]"}`}>
              <div className="label">{d.weekday}</div>
              <div className="num mt-1 text-lg">{d.off ? "off" : `${d.done}/${d.total}`}</div>
            </li>
          ))}
        </ul>
      </Panel>

      <Panel title="My topics" right={`${(data.topics || []).length}`} className="lg:col-span-2" delay={210}>
        {(data.topics || []).length === 0 ? <Empty>No extra topics yet. Add one below, or say "add a study topic, chess, 30 minutes".</Empty> : (
          <ul className="mb-3 flex flex-wrap gap-2" data-testid="study-topics">
            {data.topics.map((t) => (
              <li key={t.id} className="flex items-center gap-2 border border-[rgb(var(--glow)/.3)] px-2.5 py-1 text-sm">
                <span>{t.name}</span><span className="num text-dim">{t.minutes} min</span>
                <button className="text-dim hover:text-[var(--bad)]" aria-label={`Remove ${t.name}`} onClick={() => removeTopic(t)} disabled={busy}
                  data-testid={`topic-remove-${t.id}`}>x</button>
              </li>
            ))}
          </ul>
        )}
        <form className="flex flex-wrap items-center gap-2" onSubmit={addTopic}>
          <input className="min-w-[14rem] flex-1 border border-[rgb(var(--glow)/.4)] bg-black/30 px-3 py-1.5 text-sm outline-none focus:border-[var(--a)]"
            placeholder="New topic, e.g. Spanish" aria-label="New topic" value={name} onChange={(e) => setName(e.target.value)} data-testid="topic-name" />
          <input className="num w-20 border border-[rgb(var(--glow)/.4)] bg-black/30 px-2 py-1.5 text-sm outline-none focus:border-[var(--a)]" type="number" min="5"
            max="480" step="5" aria-label="Minutes a day" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
          <span className="text-xs text-dim">min / day</span>
          <button className="btn btn-on" type="submit" disabled={busy || !name.trim()} data-testid="topic-add">Add topic</button>
        </form>
      </Panel>

      <Panel title="Coming up" delay={240}>
        {data.upcoming.length === 0 ? <Empty>Nothing more planned.</Empty> : (
          <ul className="space-y-1.5 text-sm">{data.upcoming.map((u) => (
            <li key={u.date}><span className="num text-dim">{u.weekday} {u.date.slice(5)}</span> {u.focus}</li>
          ))}</ul>
        )}
      </Panel>
    </div>
  );
}
