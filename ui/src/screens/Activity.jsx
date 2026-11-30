import { Empty, Loading, Panel, Tag } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

const TONE = { applied: "a", proposed: "warn", undone: "dim", rejected: "dim", partial: "warn", failed: "bad" };

export default function Activity({ load, bump, onUndo }) {
  const { data, error } = usePanel("activity", { load, bump, refreshMs: 4000 });
  if (!data) return <Panel title="Activity"><Loading error={error} /></Panel>;
  return (
    <div className="grid gap-4" data-testid="screen-activity">
      <Panel title="What VEDA did" right="newest first" testId="history">
        {data.recent.length === 0 ? <Empty>Nothing yet. Everything VEDA changes on your PC is listed here, and can be undone.</Empty> : (
          <table className="w-full text-sm">
            <thead className="label text-left"><tr><th className="pb-2 font-normal">When</th><th className="font-normal">Action</th><th className="font-normal">Status</th></tr></thead>
            <tbody>{data.recent.map((r) => (
              <tr key={r.id} className="border-t border-[rgb(var(--glow)/.12)]">
                <td className="num py-1.5 pr-4 text-dim">{r.ts}</td><td className="pr-4">{r.label}</td>
                <td><Tag tone={TONE[r.status] || "dim"}>{r.status}</Tag></td>
              </tr>
            ))}</tbody>
          </table>
        )}
        <div className="mt-3"><button className="btn" onClick={onUndo}>Undo last action</button></div>
      </Panel>
      <Panel title="Our conversations" right="newest first - say 'forget our conversations' to clear" testId="conversation">
        {!data.conversation || data.conversation.length === 0 ? <Empty>No saved conversations yet. Ask "what was my last conversation?" any time.</Empty> : (
          <ul className="space-y-2.5 text-sm">{data.conversation.map((c) => (
            <li key={c.id} className="border-t border-[rgb(var(--glow)/.12)] pt-2">
              <span className="num text-xs text-dim">{c.ts}</span>
              <div><span className="label mr-2">You</span>{c.you}</div>
              <div className="text-dim"><span className="label mr-2">VEDA</span>{c.veda}</div>
            </li>
          ))}</ul>
        )}
      </Panel>
    </div>
  );
}
