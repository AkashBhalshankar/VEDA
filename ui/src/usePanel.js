import { useCallback, useEffect, useState } from "react";
import { getJson } from "./api.js";

const fetchPanel = (name) => getJson(`/panel/${name}`); // stable identity for the effect below

/** One screen's data, refreshed while the screen is shown. `bump` (a number) forces an immediate refresh. */
export function usePanel(name, { load = fetchPanel, refreshMs = 5000, bump = 0 } = {}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const reload = useCallback(() => load(name).then((d) => { setData(d); setError(false); }).catch(() => setError(true)),
    [load, name]);
  useEffect(() => {
    let alive = true;
    const run = () => load(name).then((d) => { if (alive) { setData(d); setError(false); } })
      .catch(() => alive && setError(true));
    setData(null);
    run();
    const t = setInterval(run, refreshMs);
    return () => { alive = false; clearInterval(t); };
  }, [load, name, refreshMs, bump]);
  return { data, error, reload };
}
