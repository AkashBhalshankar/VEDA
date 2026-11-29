"""DORA-style + agent KPIs from events.jsonl; history across runs in .aidlc/metrics/history.jsonl."""
import json
import statistics
import time
from datetime import datetime


def _ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").timestamp()


def _events(state):
    if not state.events_path.exists():
        return []
    return [json.loads(l) for l in state.events_path.read_text().splitlines() if l.strip()]


def compute(cfg, state):
    ev, d = _events(state), state.data
    t0 = _ts(ev[0]["ts"]) if ev else time.time()
    dep = [e for e in ev if e["type"] == "phase_done" and e.get("phase") == "deploy"]
    t1 = _ts(dep[-1]["ts"]) if dep else (_ts(ev[-1]["ts"]) if ev else t0)
    first_heal, recoveries = {}, []
    for e in ev:
        if e["type"] == "heal_attempt":
            first_heal.setdefault(e["key"], _ts(e["ts"]))
        elif e["type"] == "heal_success" and e["key"] in first_heal:
            recoveries.append(_ts(e["ts"]) - first_heal.pop(e["key"]))
    price = cfg.h("pricing", default={}) or {}
    cost, priced = 0.0, False
    for e in ev:
        if e["type"] == "agent_call":
            p = price.get(e.get("tier"), {}) or {}
            if p.get("in") or p.get("out"):
                priced = True
            cost += e["tokens_in"] * (p.get("in") or 0) / 1e6 + e["tokens_out"] * (p.get("out") or 0) / 1e6
    healed_keys = {e["key"] for e in ev if e["type"] == "heal_attempt"}
    steps = len(d.get("features", [])) + 2
    nfeat = max(1, len(d.get("features", [])))
    tokens = d["tokens"]["in"] + d["tokens"]["out"]
    return {"started_at": ev[0]["ts"] if ev else None, "lead_time_s": round(t1 - t0),
            "heal_attempts": sum(1 for e in ev if e["type"] == "heal_attempt"),
            "heal_successes": sum(1 for e in ev if e["type"] == "heal_success"),
            "escalations": sum(1 for e in ev if e["type"] in ("run_escalated",)),
            "rollbacks": sum(1 for e in ev if e["type"] == "rollback"),
            "mttr_s": round(statistics.mean(recoveries)) if recoveries else 0,
            "first_pass_rate": round(max(0.0, 1 - len(healed_keys) / steps), 2),
            "tokens_in": d["tokens"]["in"], "tokens_out": d["tokens"]["out"], "tokens_per_feature": round(tokens / nfeat),
            "cost_usd": round(cost, 4) if priced else None, "audit_rounds": d.get("audit_rounds", 0),
            "features": len(d.get("features", [])), "tasks": len(d.get("tasks", []))}


def write(cfg, state, outcome):
    m = compute(cfg, state)
    m["outcome"] = outcome
    L = [f"# Metrics - run `{cfg.run_id}` ({outcome})", "",
         f"- Lead time (idea -> deploy): {m['lead_time_s']}s", f"- Self-heal attempts / successes: {m['heal_attempts']} / {m['heal_successes']}",
         f"- First-pass rate (steps green without healing): {m['first_pass_rate']:.0%}", f"- MTTR (mean time to heal a failure): {m['mttr_s']}s",
         f"- Escalations: {m['escalations']}   Rollbacks: {m['rollbacks']}   Audit rework rounds: {m['audit_rounds']}",
         f"- Tokens: in {m['tokens_in']:,} / out {m['tokens_out']:,}  ({m['tokens_per_feature']:,} per feature)",
         f"- Cost estimate: {('$' + format(m['cost_usd'], '.2f')) if m['cost_usd'] is not None else 'n/a (set pricing in harness.yaml)'}"]
    (cfg.state_dir / "METRICS.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    hist = cfg.aidlc / "metrics"
    hist.mkdir(exist_ok=True)
    with open(hist / "history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": cfg.run_id, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **m}) + "\n")
    return m


def summary(cfg):
    path = cfg.aidlc / "metrics" / "history.jsonl"
    if not path.exists():
        return "No runs recorded yet."
    latest = {}
    for l in path.read_text().splitlines():
        if l.strip():
            r = json.loads(l)
            latest[(r["run_id"], r.get("started_at"))] = r   # last record per run wins
    runs = list(latest.values())
    done = [r for r in runs if r["outcome"] == "done"]
    now = time.time()
    in_days = lambda r, n: now - _ts(r["ts"]) <= n * 86400
    deployed = [r for r in done]
    cfr = (sum(1 for r in runs if r["rollbacks"] > 0) / len(runs)) if runs else 0
    out = [f"Runs: {len(runs)}   completed: {len(done)} ({len(done) / len(runs):.0%})   escalated: {sum(1 for r in runs if r['outcome'] == 'escalated')}",
           f"Deployment frequency: {sum(1 for r in deployed if in_days(r, 7))} in last 7d, {sum(1 for r in deployed if in_days(r, 30))} in last 30d",
           f"Lead time (median, completed): {int(statistics.median([r['lead_time_s'] for r in done]))}s" if done else "Lead time: n/a",
           f"Change failure rate (runs needing rollback): {cfr:.0%}",
           f"MTTR (mean heal time): {int(statistics.mean([r['mttr_s'] for r in runs]))}s",
           f"Avg tokens/run: {int(statistics.mean([r['tokens_in'] + r['tokens_out'] for r in runs])):,}   avg heals/run: {statistics.mean([r['heal_attempts'] for r in runs]):.1f}   avg first-pass: {statistics.mean([r['first_pass_rate'] for r in runs]):.0%}"]
    return "\n".join(out)
