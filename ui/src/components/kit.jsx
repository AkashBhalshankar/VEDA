// Small building blocks of the HUD: panel, segmented bar, sparkline, equalizer, stat, tag, empty line.
import { formatBytes } from "../api.js";

export function Panel({ title, right, children, className = "", delay = 0, testId }) {
  return (
    <section className={`panel rise ${className}`} style={{ animationDelay: `${delay}ms` }} data-testid={testId}>
      {(title || right) && (
        <header className="mb-3 flex items-center justify-between gap-3">
          <h2 className="panel-title">{title}</h2>
          {right && <div className="text-xs text-dim">{right}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export const level = (pct, warn = 70, bad = 90) => (pct >= bad ? "var(--bad)" : pct >= warn ? "var(--warn)" : "var(--a)");

/** A gauge made of 40 slanted segments. */
export function Bar({ value, label, sub, color, testId, warn, bad }) {
  const pct = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  const on = Math.round((pct / 100) * 40);
  const c = color || level(pct, warn, bad);
  return (
    <div className="space-y-1" aria-label={`${label} ${Math.round(pct)} percent`} data-testid={testId}>
      <div className="flex items-baseline justify-between">
        <span className="label">{label}</span>
        <span className="num text-lg font-semibold" style={{ color: c }}>{Math.round(pct)}<small className="text-xs text-dim">%</small></span>
      </div>
      <div className="seg" style={{ "--c": c }}>
        {Array.from({ length: 40 }, (_, i) => <i key={i} className={i < on ? "on" : ""} />)}
      </div>
      {sub && <div className="text-xs text-dim">{sub}</div>}
    </div>
  );
}

/** A thin line graph of recent values (0-100). Straight segments only: no curves, no circles. */
export function Spark({ values, color = "var(--a)", height = 56, label, testId }) {
  const pts = (values || []).filter((v) => Number.isFinite(v));
  const w = 240;
  if (pts.length < 2) return <div className="text-xs text-dim" style={{ height }}>collecting...</div>;
  const step = w / (pts.length - 1);
  const y = (v) => height - 3 - (Math.max(0, Math.min(100, v)) / 100) * (height - 6);
  const line = pts.map((v, i) => `${(i * step).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${height}`} className="w-full" style={{ height }} role="img" aria-label={label} data-testid={testId}
      preserveAspectRatio="none">
      <polyline points={`0,${height} ${line} ${w},${height}`} fill={color} opacity=".12" />
      <polyline points={line} fill="none" stroke={color} strokeWidth="1.6" strokeLinejoin="miter" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

const BARS = 18;
export function Equalizer({ state }) {
  return <div className="eq" data-state={state} aria-hidden="true">{Array.from({ length: BARS }, (_, i) => <i key={i} />)}</div>;
}

export function Stat({ label, value, sub, color, testId }) {
  return (
    <div data-testid={testId}>
      <div className="label">{label}</div>
      <div className="num text-2xl font-semibold leading-tight" style={color ? { color } : undefined}>{value}</div>
      {sub && <div className="text-xs text-dim">{sub}</div>}
    </div>
  );
}

export function Tag({ children, tone = "a" }) {
  const c = { a: "var(--a)", warn: "var(--warn)", bad: "var(--bad)", dim: "var(--dim)" }[tone];
  return <span className="border px-1.5 py-px text-[10px] font-semibold uppercase tracking-widest" style={{ color: c, borderColor: c }}>{children}</span>;
}

export const Empty = ({ children }) => <p className="text-sm text-dim">{children}</p>;

export const Loading = ({ error }) => (
  <p className="text-sm text-dim" role="status">{error ? "Data unavailable. Retrying..." : "Loading..."}</p>
);

export const mem = (n) => formatBytes(n || 0);
export const when = (iso) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso || "";
  return d.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
};
export const mmss = (sec) => `${String(Math.floor((sec || 0) / 60)).padStart(2, "0")}:${String((sec || 0) % 60).padStart(2, "0")}`;
