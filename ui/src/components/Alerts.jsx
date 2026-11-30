import { Empty, Panel, Tag } from "./kit.jsx";

export default function Alerts({ alerts, onAction, busy }) {
  const count = alerts ? alerts.length : 0;
  return (
    <Panel title="Alerts" right={count ? `${count} active` : "all clear"} testId="alerts">
      {count === 0 ? <Empty>All good. No alerts.</Empty> : (
        <ul className="flex flex-col gap-3">
          {alerts.map((a) => (
            <li key={a.id} className="flex gap-3">
              <span className="w-1 shrink-0" style={{ background: a.level === "high" ? "var(--bad)" : "var(--warn)" }} />
              <div className="flex-1">
                <div className="flex items-center gap-2 font-medium">{a.title}<Tag tone={a.level === "high" ? "bad" : "warn"}>{a.level}</Tag></div>
                <div className="text-xs text-dim">{a.detail}</div>
                <div className="mt-2 flex flex-wrap gap-2">
                  {a.actions.map((act) => (
                    <button key={act.command} className="btn" disabled={busy} onClick={() => onAction(act.command)}>{act.label}</button>
                  ))}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
