import { useEffect, useState } from "react";
import { getJson } from "../api.js";

const loadBriefing = () => getJson("/briefing"); // stable identity for the effect below

export default function Briefing({ load = loadBriefing, refreshMs = 300000 }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let alive = true;
    const run = () => load().then((d) => { if (alive) { setData(d); setError(false); } })
      .catch(() => alive && setError(true));
    run();
    const t = setInterval(run, refreshMs);
    return () => { alive = false; clearInterval(t); };
  }, [load, refreshMs]);
  return (
    <section className="rounded-2xl bg-white dark:bg-slate-800/70 p-4 shadow-sm">
      <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-3">Briefing</h2>
      {error && !data && <p className="text-sm text-slate-500">Briefing unavailable.</p>}
      {!error && !data && <p className="text-sm text-slate-500">Loading...</p>}
      {data && (
        <>
          <p className="font-medium mb-2">{data.greeting}</p>
          <ul className="text-sm space-y-1 text-slate-600 dark:text-slate-300">
            {data.lines.map((line) => <li key={line}>{line}</li>)}
          </ul>
        </>
      )}
    </section>
  );
}
