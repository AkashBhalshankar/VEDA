import { Bar, Empty, Loading, Panel, Stat, Tag, mmss, when } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

const rs = (n) => `Rs ${Number(n || 0).toLocaleString("en-IN")}`;

export default function Day({ load, bump }) {
  const { data, error } = usePanel("day", { load, bump, refreshMs: 4000 });
  if (!data) return <Panel title="My day"><Loading error={error} /></Panel>;
  const f = data.focus;
  const maxCat = Math.max(1, ...data.expenses.categories.map((c) => c.amount));
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-day">
      <Panel title="Focus timer" right={f.minutes_today ? `${f.minutes_today} min today` : ""}>
        {f.phase === "idle" ? <Empty>No focus session. Say "start a pomodoro".</Empty> : (
          <div>
            <div className="label">{f.phase === "work" ? "Focus" : "Break"} - block {f.block} of {f.cycles}</div>
            <div className="num text-6xl font-semibold" style={{ color: f.phase === "work" ? "var(--a)" : "var(--warn)" }} data-testid="focus-time">{mmss(f.remaining)}</div>
          </div>
        )}
      </Panel>
      <Panel title="Reminders" right={`${data.reminders.length}`} delay={50}>
        {data.reminders.length === 0 ? <Empty>No reminders. Say "remind me in 20 minutes to ...".</Empty> : (
          <ul className="space-y-1.5 text-sm" data-testid="reminders">{data.reminders.map((r) => (
            <li key={r.id} className="flex items-baseline justify-between gap-3">
              <span>{r.text} {r.repeat && <Tag tone="dim">{r.repeat}</Tag>}</span><span className="num text-dim">{when(r.at)}</span>
            </li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="To-do" right={`${data.todos.length} open`} delay={100}>
        {data.todos.length === 0 ? <Empty>Nothing open.</Empty> : (
          <ul className="space-y-1.5 text-sm" data-testid="todos">{data.todos.map((t) => (
            <li key={t.id} className="flex justify-between gap-3"><span>- {t.text}</span>{t.due && <span className="num text-dim">{when(t.due)}</span>}</li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="Preparation" right={data.streak ? `${data.streak}-day streak` : ""} className="lg:col-span-2" delay={150}>
        {data.prep.length === 0 ? <Empty>No goals yet. Say "start preparing for GATE by 15 March".</Empty> : (
          <div className="space-y-4" data-testid="prep">{data.prep.map((p) => (
            <div key={p.goal.id}>
              <Bar label={p.goal.name} value={p.percent} color="var(--a)"
                sub={`${p.done} of ${p.topics} topics${p.days_left != null ? ` - ${p.days_left} days left` : ""} - ${Math.round(p.week_minutes / 6) / 10} h this week${p.suggest.length ? ` - next: ${p.suggest.join(", ")}` : ""}`} />
            </div>
          ))}</div>
        )}
      </Panel>
      <Panel title="Money" right="this month" delay={200}>
        <div className="grid grid-cols-2 gap-3">
          <Stat label="This week" value={rs(data.expenses.week)} testId="spent-week" />
          <Stat label="This month" value={rs(data.expenses.month)} />
        </div>
        <ul className="mt-3 space-y-2 text-sm">{data.expenses.categories.map((c) => (
          <li key={c.name}>
            <div className="flex justify-between"><span>{c.name}</span><span className="num text-dim">{rs(c.amount)}</span></div>
            <div className="h-1 bg-white/10"><div className="h-full" style={{ width: `${(100 * c.amount) / maxCat}%`, background: "var(--a2)" }} /></div>
          </li>
        ))}</ul>
        {data.expenses.categories.length === 0 && <Empty>No spending recorded. Say "spent 200 on lunch".</Empty>}
      </Panel>
      <Panel title="Notes" className="lg:col-span-3" delay={250}>
        {data.notes.length === 0 ? <Empty>No notes yet. Say "note that ...".</Empty> : (
          <ul className="grid gap-2 text-sm md:grid-cols-2 xl:grid-cols-3" data-testid="notes">{data.notes.map((n) => (
            <li key={n.id} className="border border-[rgb(var(--glow)/.2)] p-2"><span className="label">{n.ts.slice(0, 10)}</span><br />{n.text}</li>
          ))}</ul>
        )}
      </Panel>
    </div>
  );
}
