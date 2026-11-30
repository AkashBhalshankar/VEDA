import { Bar, Empty, Loading, Panel, Stat, Tag, when } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

const TONE = { research: "a", weekly: "warn", other: "dim" };

export default function Files({ load, bump, send }) {
  const { data, error } = usePanel("files", { load, bump, refreshMs: 4000 });
  if (!data) return <Panel title="Files and reports"><Loading error={error} /></Panel>;
  const ix = data.index;
  const r = data.research;
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-files">
      <Panel title="Reports" className="lg:col-span-2" right={`${data.reports.length} saved`}>
        {data.reports.length === 0 ? <Empty>No reports yet. Say "research solar panels" or "startup ideas for students".</Empty> : (
          <ul className="divide-y divide-[rgb(var(--glow)/.15)] text-sm" data-testid="reports">{data.reports.map((p) => (
            <li key={p.name} className="flex items-center justify-between gap-3 py-2">
              <span className="flex min-w-0 items-center gap-2"><Tag tone={TONE[p.kind]}>{p.kind}</Tag><span className="truncate" title={p.path}>{p.title}</span></span>
              <span className="num shrink-0 text-xs text-dim">{when(p.when)} - {p.kb} KB</span>
            </li>
          ))}</ul>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="btn" onClick={() => send("weekly report")}>Weekly report</button>
          <button className="btn" onClick={() => send("research status")}>Research status</button>
        </div>
      </Panel>
      <div className="grid gap-4 content-start">
        <Panel title="Research" delay={60}>
          {r.running ? (
            <div className="space-y-1 text-sm" data-testid="research-running">
              <div className="blink label">working</div><div>{r.topic}</div><div className="text-dim">{r.stage} - {r.sources} sources read</div>
            </div>
          ) : <Empty>Idle. Say "research ..." to start a report.</Empty>}
        </Panel>
        <Panel title="File search index" delay={120}>
          <div className="grid grid-cols-2 gap-3"><Stat label="Files" value={ix.files ?? 0} /><Stat label="Passages" value={ix.chunks ?? 0} /></div>
          {ix.running ? <div className="mt-3"><Bar label="Indexing" value={ix.total ? (100 * ix.done) / ix.total : 0} sub={`${ix.done} of ${ix.total} files`} /></div>
            : <div className="mt-2 text-xs text-dim">{ix.last_indexed ? `Last indexed ${when(ix.last_indexed)}` : "Not indexed yet."}</div>}
          <button className="btn mt-3" onClick={() => send("index my files")}>Update index</button>
        </Panel>
      </div>
    </div>
  );
}
