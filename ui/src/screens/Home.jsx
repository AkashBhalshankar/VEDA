import { useEffect, useState } from "react";
import Alerts from "../components/Alerts.jsx";
import { Bar, Empty, Loading, Panel, Stat, level, mmss, when } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(t); }, []);
  const hm = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  return (
    <div data-testid="clock">
      <div className="num text-6xl font-semibold leading-none tracking-tight" style={{ color: "var(--a)", textShadow: "0 0 24px rgb(var(--glow) / .5)" }}>
        {hm}<span className="text-2xl text-dim">:{String(now.getSeconds()).padStart(2, "0")}</span>
      </div>
      <div className="label mt-2">{now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</div>
    </div>
  );
}

export default function Home({ live, load, onAlert, busy, bump }) {
  const { data, error } = usePanel("home", { load, bump });
  const m = live.metrics || {};
  const battery = m.battery ? `${m.battery.percent}%${m.battery.plugged ? " charging" : ""}` : "-";
  return (
    <div className="grid gap-4 xl:grid-cols-3" data-testid="screen-home">
      <Panel className="xl:col-span-2" title="Welcome">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <Clock />
          <div className="max-w-md">
            <p className="text-lg font-medium">{data ? data.briefing.greeting : ""}</p>
            {!data ? <Loading error={error} /> : (
              <ul className="mt-1 space-y-0.5 text-sm text-dim">{data.briefing.lines.map((l) => <li key={l}>- {l}</li>)}</ul>
            )}
          </div>
        </div>
      </Panel>
      <Panel title="Vitals" right={m.uptime_sec != null ? `up ${Math.floor(m.uptime_sec / 3600)} h` : ""} delay={60}>
        <Stat label="Health" value={m.score != null ? `${m.score}` : "--"} sub={(m.score_reasons || [])[0] || "all good"}
          color={level(100 - (m.score ?? 100), 25, 40)} testId="score" />
        <div className="mt-3 space-y-3">
          <Bar label="CPU" value={m.cpu} testId="bar-cpu" />
          <Bar label="RAM" value={m.ram} testId="bar-ram" />
          <Bar label={`Disk ${(m.disk_mount || "").replace("\\", "")}`.trim()} value={m.disk} testId="bar-disk" warn={80} bad={92} />
          <div className="flex justify-between text-xs text-dim"><span className="label">Battery</span><span className="num">{battery}</span></div>
        </div>
      </Panel>
      <Panel title="Next up" right={data && data.focus.phase !== "idle" ? "focus running" : ""} delay={120}>
        {!data ? <Loading error={error} /> : (
          <div className="space-y-3">
            {data.focus.phase !== "idle" && (
              <div className="flex items-baseline justify-between border border-[rgb(var(--glow)/.3)] px-3 py-2">
                <span className="label">{data.focus.phase === "work" ? "Focus" : "Break"} {data.focus.block}/{data.focus.cycles}</span>
                <span className="num text-2xl text-a">{mmss(data.focus.remaining)}</span>
              </div>
            )}
            <div>
              <div className="label mb-1">Reminders</div>
              {data.reminders.length === 0 ? <Empty>None coming up.</Empty> : (
                <ul className="space-y-1 text-sm">{data.reminders.map((r) => (
                  <li key={r.id} className="flex justify-between gap-3"><span>{r.text}</span><span className="num text-dim">{when(r.at)}</span></li>
                ))}</ul>
              )}
            </div>
            <div>
              <div className="label mb-1">To-do</div>
              {data.todos.length === 0 ? <Empty>Nothing open.</Empty> : (
                <ul className="space-y-1 text-sm">{data.todos.map((t) => <li key={t.id}>- {t.text}</li>)}</ul>
              )}
            </div>
          </div>
        )}
      </Panel>
      <div className="xl:col-span-2"><Alerts alerts={m.alerts} onAction={onAlert} busy={busy} /></div>
    </div>
  );
}
