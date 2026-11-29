const STRIPE = { high: "bg-red-400", warn: "bg-amber-400" };

export default function Alerts({ alerts, onAction, busy }) {
  return (
    <section className="rounded-2xl bg-white dark:bg-slate-800/70 p-4 shadow-sm">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-3">Alerts</h2>
      {!alerts || alerts.length === 0 ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">All good. No alerts.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {alerts.map((a) => (
            <li key={a.id} className="flex gap-3 animate-fade-in">
              <span className={`w-1 rounded ${STRIPE[a.level] || STRIPE.warn}`} />
              <div className="flex-1">
                <div className="font-medium">{a.title}</div>
                <div className="text-xs text-slate-500 dark:text-slate-400">{a.detail}</div>
                <div className="mt-2 flex flex-wrap gap-2">
                  {a.actions.map((act) => (
                    <button key={act.command} disabled={busy} onClick={() => onAction(act.command)}
                      className="rounded-lg border border-slate-300 dark:border-slate-600 px-3 py-1 text-sm hover:bg-slate-100 dark:hover:bg-slate-700 disabled:opacity-50">
                      {act.label}
                    </button>
                  ))}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
