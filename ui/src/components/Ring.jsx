// Animated SVG ring with the percentage in the middle.
export default function Ring({ label, value, color, sub, size = 150 }) {
  const stroke = 12;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const pct = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  return (
    <figure className="flex flex-col items-center gap-2" aria-label={`${label} ${Math.round(pct)} percent`}>
      <div className="relative" style={{ width: size, height: size }}>
        <svg width={size} height={size} className="-rotate-90">
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke}
            className="stroke-slate-200 dark:stroke-slate-700" />
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} strokeLinecap="round"
            stroke={color} strokeDasharray={c} strokeDashoffset={c * (1 - pct / 100)}
            style={{ transition: "stroke-dashoffset .8s ease" }} data-testid={`ring-${label}`} />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-3xl font-semibold tabular-nums">{Math.round(pct)}%</span>
        </div>
      </div>
      <figcaption className="text-center">
        <div className="text-sm font-medium tracking-wide" style={{ color }}>{label}</div>
        {sub && <div className="text-xs text-slate-500 dark:text-slate-400">{sub}</div>}
      </figcaption>
    </figure>
  );
}
