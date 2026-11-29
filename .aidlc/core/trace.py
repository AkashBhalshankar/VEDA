"""Traceability: spec item -> task -> commit -> test -> deployment. Written to state/TRACE.md and trace.json."""
import json

from . import coverage


def _commit_for(commits, path):
    hit = [c["sha"] for c in commits if path in c.get("files", [])]
    return hit[-1] if hit else None


def build(cfg, state):
    d = state.data
    model, commits = d.get("spec_model") or {"personas": {}, "features": {}, "screens": {}}, d.get("commits", [])
    tests = coverage.test_files(cfg.root)
    tr = {"run": cfg.run_id, "branch": d.get("branch"), "personas": model["personas"], "features": {}, "screens": {},
          "deployments": d.get("deployments", []), "live_url": d.get("live_url")}
    for fid, f in model["features"].items():
        tr["features"][fid] = {
            "name": f["name"], "personas": f["personas"],
            "tasks": [{"id": t["id"], "lane": t.get("lane"), "title": t["title"], "status": t["status"], "files": t.get("written", []),
                       "commit": t.get("commit")} for t in d["tasks"] if t.get("feature") == fid],
            "tests": [{"file": rel, "commit": _commit_for(commits, rel), "covers": sorted(ids)} for rel, ids in tests if fid in ids]}
    for sid, s in model["screens"].items():
        tr["screens"][sid] = {"name": s["name"], "personas": s["personas"],
                              "tasks": [t["id"] for t in d["tasks"] if sid in t.get("screens", [])],
                              "tests": [rel for rel, ids in tests if sid in ids]}
    return tr


def write(cfg, state):
    tr = build(cfg, state)
    (cfg.state_dir / "trace.json").write_text(json.dumps(tr, indent=2), encoding="utf-8")
    L = [f"# Traceability - run `{tr['run']}`", f"Branch: {tr['branch'] or 'n/a (git off)'}   Live: {tr['live_url'] or 'n/a'}", ""]
    for pid, name in tr["personas"].items():
        L.append(f"- {pid} {name}")
    for fid, f in tr["features"].items():
        L += ["", f"## {fid} {f['name']}  (personas: {', '.join(f['personas'])})", "Tasks:"]
        L += [f"- {t['id']} [{t['lane']}] {t['title']} -> {', '.join(t['files']) or '-'}  commit {t['commit'] or '-'}  ({t['status']})" for t in f["tasks"]]
        L.append("Tests:")
        L += [f"- {t['file']}  commit {t['commit'] or '-'}  covers {', '.join(t['covers'])}" for t in f["tests"]] or ["- (none)"]
    if tr["screens"]:
        L += ["", "## Screens"]
        L += [f"- {sid} {s['name']} ({', '.join(s['personas'])}): tasks {', '.join(s['tasks'])}; tests {', '.join(s['tests']) or '(none)'}" for sid, s in tr["screens"].items()]
    L += ["", "## Deployments"] + ([f"- {x['env']}: {x['url'] or 'n/a'} @ {x.get('sha') or '-'} ({x['ts']})" for x in tr["deployments"]] or ["- none"])
    (cfg.state_dir / "TRACE.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return tr
