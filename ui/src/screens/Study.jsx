import { useState } from "react";
import { Bar, Empty, Loading, Panel, Tag, mmss } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

const STATE_TAG = { now: ["Now", "a"], missed: ["Missed", "warn"], done: ["Done", "dim"] };

/** Your day-by-day study plan: today's schedule, a Start button, tick-offs and overall progress. */
export default function Study({ load, bump, post }) {
  const { data, error, reload } = usePanel("study", { load, bump, refreshMs: 4000 });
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
  const banner = { upcoming: `Your plan starts on ${data.start}. You can begin Day 1 now.`, finished: "The plan has ended.",
    gap: "No study planned today. Showing the next study day." }[data.mode];

  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-study">
      <Panel title={data.plan} right={day ? `${day.weekday} ${day.date}` : ""} className="lg:col-span-3">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div>
            <div className="label">{day ? `Day ${day.number} of ${data.total_days} - week ${day.week}` : "No study day"}</div>
            <div className="mt-1 text-xl font-medium" data-testid="study-focus">{day ? (day.off ? "Rest day. No study today." : day.focus) : ""}</div>
            {banner && <p className="mt-1 text-sm" style={{ color: "var(--warn)" }} data-testid="study-banner">{banner}</p>}
          </div>
          <div className="flex items-center gap-4">
            {f.phase && f.phase !== "idle" && (
              <div className="text-right">
                <div className="label">{f.phase === "work" ? "Focus" : "Break"}</div>
                <div className="num text-4xl font-semibold" style={{ color: f.phase === "work" ? "var(--a)" : "var(--warn)" }} data-testid="study-timer">{mmss(f.remaining)}</div>
              </div>
            )}
            {day && !day.off && (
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

      <Panel title="Today" right={day ? `${day.done} of ${day.total} done` : ""} className="lg:col-span-2" delay={60}>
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
