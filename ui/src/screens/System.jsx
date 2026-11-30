import { Bar, Empty, Loading, Panel, Spark, Stat, level, mem } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

export default function System({ live, load, bump }) {
  const { data, error } = usePanel("system", { load, bump, refreshMs: 6000 });
  const m = live.metrics || {};
  const h = live.history;
  const temps = m.temps && m.temps.available ? m.temps.sensors : [];
  const up = m.uptime_sec;
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-system">
      <Panel title="Processor" right={m.cpu != null ? `${Math.round(m.cpu)}%` : ""}>
        <Bar label="CPU" value={m.cpu} />
        <div className="mt-3"><Spark values={h.map((p) => p.cpu)} label="CPU history" testId="spark-cpu" /></div>
      </Panel>
      <Panel title="Memory" right={m.ram != null ? `${Math.round(m.ram)}%` : ""} delay={50}>
        <Bar label="RAM" value={m.ram} />
        <div className="mt-3"><Spark values={h.map((p) => p.ram)} color="var(--a2)" label="RAM history" testId="spark-ram" /></div>
      </Panel>
      <Panel title={`Disk ${(m.disk_mount || "").replace("\\", "")}`.trim()} right={m.disk != null ? `${Math.round(m.disk)}%` : ""} delay={100}>
        <Bar label="Used" value={m.disk} warn={80} bad={92} />
        <div className="mt-3"><Spark values={h.map((p) => p.disk)} color="var(--warn)" label="Disk history" testId="spark-disk" /></div>
      </Panel>
      <Panel title="Health" delay={150}>
        <Stat label="Score" value={m.score != null ? `${m.score} / 100` : "--"} color={level(100 - (m.score ?? 100), 25, 40)} />
        <ul className="mt-2 space-y-0.5 text-sm text-dim">
          {(m.score_reasons || []).map((r) => <li key={r}>- {r}</li>)}
          {(m.score_reasons || []).length === 0 && <li>Nothing is dragging the score down.</li>}
        </ul>
        <div className="mt-3 grid grid-cols-2 gap-3">
          <Stat label="Battery" value={m.battery ? `${m.battery.percent}%` : "-"} sub={m.battery?.plugged ? "charging" : m.battery ? "on battery" : ""} />
          <Stat label="Uptime" value={up != null ? `${Math.floor(up / 86400)}d ${Math.floor((up % 86400) / 3600)}h` : "-"} />
        </div>
      </Panel>
      <Panel title="Temperatures" delay={200}>
        {temps.length === 0 ? <Empty>No sensors available on this PC.</Empty> : (
          <ul className="space-y-1 text-sm">{temps.map((s) => (
            <li key={s.label} className="flex justify-between"><span>{s.label}</span><span className="num" style={{ color: level(s.celsius, 70, 85) }}>{s.celsius}°C</span></li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="Heaviest programs" right="by memory" delay={250}>
        {!data ? <Loading error={error} /> : data.processes.length === 0 ? <Empty>No data.</Empty> : (
          <ul className="space-y-1.5 text-sm" data-testid="processes">{data.processes.map((p) => (
            <li key={p.pid} className="flex justify-between gap-2"><span className="truncate">{p.name}</span><span className="num text-dim">{mem(p.memory)}</span></li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="Housekeeping" className="lg:col-span-3" delay={300}>
        {!data ? <Loading error={error} /> : (
          <div className="grid gap-3 text-sm md:grid-cols-3">
            <div><div className="label mb-1">Junk</div>{data.junk || "-"}</div>
            <div><div className="label mb-1">Security</div>{data.defender || "Say 'is defender on' to check."}</div>
            <div><div className="label mb-1">Windows updates</div>{data.updates || "Say 'check for windows updates'."}</div>
          </div>
        )}
      </Panel>
    </div>
  );
}
