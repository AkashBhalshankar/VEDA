import { Empty, Loading, Panel, Tag } from "../components/kit.jsx";
import { usePanel } from "../usePanel.js";

export const ACCENTS = [["arc", "Arc blue"], ["stark", "Stark gold"], ["violet", "Violet"]];

export default function Control({ load, bump, send, accent, setAccent, muted, toggleMute }) {
  const { data, error } = usePanel("control", { load, bump, refreshMs: 5000 });
  if (!data) return <Panel title="Control"><Loading error={error} /></Panel>;
  const friend = data.persona === "buddy";
  return (
    <div className="grid gap-4 lg:grid-cols-3" data-testid="screen-control">
      <Panel title="Voice">
        <div className="space-y-3">
          <div className="flex items-center justify-between"><span className="label">Microphone</span>
            <button className={`btn ${muted ? "btn-bad" : ""}`} onClick={toggleMute} aria-pressed={muted} data-testid="control-mute">{muted ? "Muted - unmute" : "Listening - mute"}</button></div>
          <div className="flex items-center justify-between"><span className="label">Personality</span>
            <span className="flex gap-2">
              <button className={`btn ${friend ? "btn-on" : ""}`} onClick={() => send("talk to me like a friend")}>Friend</button>
              <button className={`btn ${!friend ? "btn-on" : ""}`} onClick={() => send("be formal")}>Jarvis</button>
            </span></div>
          <div className="flex items-center justify-between"><span className="label">Colour</span>
            <span className="flex gap-2" data-testid="accents">{ACCENTS.map(([key, name]) => (
              <button key={key} className={`btn ${accent === key ? "btn-on" : ""}`} onClick={() => setAccent(key)}>{name}</button>
            ))}</span></div>
          <div className="text-xs text-dim">Speed: streaming speech {data.stream_speech ? "on" : "off"} - code mode {data.code_mode ? "on" : "off"} (edit in veda.yaml)</div>
        </div>
      </Panel>
      <Panel title="Modes" className="lg:col-span-2" delay={60}>
        {data.modes.length === 0 ? <Empty>No modes set up (modes: in veda.yaml).</Empty> : (
          <ul className="grid gap-2 md:grid-cols-2" data-testid="modes">{data.modes.map((m) => (
            <li key={m.name} className="flex items-center justify-between gap-3 border border-[rgb(var(--glow)/.2)] px-3 py-2">
              <span><span className="text-sm font-medium capitalize">{m.name.replace("-", " ")}</span><br /><span className="text-xs text-dim">{m.does.join("; ")}</span></span>
              <button className={`btn ${m.active ? "btn-on" : ""}`} onClick={() => send(m.active ? "exit mode" : `switch to ${m.name} mode`)}>{m.active ? "Active" : "Start"}</button>
            </li>
          ))}</ul>
        )}
      </Panel>
      <Panel title="Routines" delay={120}>
        <ul className="space-y-3 text-sm" data-testid="routines">{data.routines.map((r) => (
          <li key={r.name} className="flex items-center justify-between gap-3">
            <span>{r.label}<br /><span className="num text-xs text-dim">{r.time}{r.day ? ` ${r.day}` : ""}{r.last ? ` - last ${r.last}` : ""}</span></span>
            <button className={`btn ${r.enabled ? "btn-on" : ""}`} onClick={() => send(`turn ${r.enabled ? "off" : "on"} the ${r.name.replace("_", " ")}`)}>{r.enabled ? "On" : "Off"}</button>
          </li>
        ))}</ul>
      </Panel>
      <Panel title="Connections" delay={160}>
        <div className="space-y-2 text-sm">
          <div><div className="label">Telegram</div>{data.telegram}</div>
          <div><div className="label">Taught routines</div>{data.macros.length ? data.macros.join(", ") : "none yet"}</div>
        </div>
      </Panel>
      <Panel title="Plugins" right={`${data.plugins.length}`} delay={200}>
        {data.plugins.length === 0 ? <Empty>None. Drop a .py file in plugins/.</Empty> : (
          <ul className="space-y-1 text-sm">{data.plugins.map((p) => <li key={p.name}>{p.name} <Tag tone="dim">{p.plugin}</Tag></li>)}</ul>
        )}
      </Panel>
    </div>
  );
}
