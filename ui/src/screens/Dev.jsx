import { Empty, Loading, Panel, Stat, Tag, mem } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

export default function Dev({ load, bump, send }) {
  const { data, error } = usePanel("dev", { load, bump, refreshMs: 8000 });
  if (!data) return <Panel title="Developer"><Loading error={error} /></Panel>;
  const a = data.active;
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-dev">
      <Panel title="Projects" right={`${data.projects.length}`}>
        {data.projects.length === 0 ? <Empty>No projects. Say "add project D:\path\to\folder".</Empty> : (
          <ul className="space-y-2 text-sm" data-testid="projects">{data.projects.map((p) => (
            <li key={p.name} className="flex items-center justify-between gap-2">
              <button className="text-left hover:text-a" onClick={() => send(`switch to project ${p.name}`)} title={p.path}>{p.name}</button>
              {p.active ? <Tag>active</Tag> : <span className="text-xs text-dim">{p.stack}</span>}
            </li>
          ))}</ul>
        )}
      </Panel>
      <Panel title={a ? a.name : "Active project"} className="lg:col-span-2" delay={60}>
        {!a ? <Empty>No active project.</Empty> : (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Branch" value={a.git ? a.git.branch : "-"} />
              <Stat label="Changes" value={a.git ? a.git.changes : "-"} sub="uncommitted files" color={a.git && a.git.changes ? "var(--warn)" : undefined} />
              <Stat label="Ahead / behind" value={a.git ? `${a.git.ahead} / ${a.git.behind}` : "-"} />
              <Stat label="Last tests" value={a.last_test || "not run"} />
            </div>
            <div className="text-xs text-dim">{a.path}</div>
            <div className="flex flex-wrap gap-2">
              <button className="btn" onClick={() => send("run the tests")}>Run tests</button>
              <button className="btn" onClick={() => send("make a checkpoint")}>Checkpoint</button>
              <button className="btn" onClick={() => send("what changed")}>Status</button>
            </div>
          </div>
        )}
      </Panel>
      <Panel title="Recent commits" delay={120}>
        {!a || a.commits.length === 0 ? <Empty>No recent commits.</Empty> : (
          <ul className="space-y-1 text-sm">{a.commits.map((c) => <li key={c} className="truncate" title={c}>- {c}</li>)}</ul>
        )}
      </Panel>
      <Panel title="Checkpoints" delay={160}>
        {!a || a.checkpoints.length === 0 ? <Empty>None yet. Say "make a checkpoint".</Empty> : (
          <ul className="space-y-1 text-sm">{a.checkpoints.map((c) => (
            <li key={c.ref} className="flex justify-between gap-2"><span className="truncate">{c.label || "checkpoint"}</span><span className="num text-dim">{c.when}</span></li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="Project notes" delay={200}>
        {!a || a.notes.length === 0 ? <Empty>No notes. Say "remember that ... for this project".</Empty> : (
          <ul className="space-y-1 text-sm">{a.notes.map((n) => <li key={n}>- {n}</li>)}</ul>
        )}
      </Panel>
      <Panel title="Local models" className="lg:col-span-3" right={`brain ${data.brain}${data.chat ? ` - chat ${data.chat}` : ""}`} delay={240}>
        {data.models.length === 0 ? <Empty>Ollama is not answering.</Empty> : (
          <ul className="grid gap-2 text-sm md:grid-cols-3" data-testid="models">{data.models.map((m) => (
            <li key={m.name} className="flex justify-between border border-[rgb(var(--glow)/.2)] px-3 py-2">
              <span>{m.name} {m.role && <Tag tone="dim">{m.role}</Tag>}</span><span className="num text-dim">{mem(m.size)}</span>
            </li>
          ))}</ul>
        )}
      </Panel>
    </div>
  );
}
