"""Versioned prompts + regression benchmark: change a prompt/skill/policy, run `bench`, see if quality/cost regressed."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WATCH = ["agents", "skills", "pipeline.yaml", "harness.yaml", "policies.yaml"]


def _files(cfg):
    out = {}
    for w in WATCH:
        p = cfg.aidlc / w
        for f in ([p] if p.is_file() else sorted(p.rglob("*")) if p.exists() else []):
            if f.is_file():
                out[str(f.relative_to(cfg.aidlc)).replace("\\", "/")] = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
    return out


def digest(cfg):
    return hashlib.sha256(json.dumps(_files(cfg), sort_keys=True).encode()).hexdigest()[:12]


def version(cfg):
    p = cfg.aidlc / "VERSION"
    return p.read_text().strip() if p.exists() else "0"


def lock(cfg):
    data = {"version": version(cfg), "digest": digest(cfg), "files": _files(cfg)}
    (cfg.aidlc / "prompts.lock.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def status(cfg):
    lk = cfg.aidlc / "prompts.lock.json"
    cur = _files(cfg)
    if not lk.exists():
        return f"version {version(cfg)} digest {digest(cfg)} (no lock yet: run `prompts lock`)"
    old = json.loads(lk.read_text())
    ch = [f"changed: {f}" for f in cur if f in old["files"] and cur[f] != old["files"][f]]
    ch += [f"added:   {f}" for f in cur if f not in old["files"]] + [f"removed: {f}" for f in old["files"] if f not in cur]
    head = f"version {version(cfg)} (locked {old['version']}), digest {digest(cfg)}"
    return head + ("\n" + "\n".join(ch) if ch else "\nprompts unchanged since lock")


def run(cfg, dry_run):
    ideas = sorted((cfg.aidlc / "bench" / "ideas").glob("*.md"))
    if not ideas:
        raise SystemExit("No benchmark ideas in .aidlc/bench/ideas/")
    resfile = cfg.aidlc / "bench" / "results.jsonl"
    prev = [json.loads(l) for l in resfile.read_text().splitlines() if l.strip()] if resfile.exists() else []
    results, regress = [], False
    for idea in ideas:
        tmp = Path(tempfile.mkdtemp(prefix="aidlc-bench-"))
        shutil.copytree(cfg.aidlc, tmp / ".aidlc", ignore=shutil.ignore_patterns(
            "state", "runs", "workspace", "backlog", "metrics", "bench", "__pycache__", "learn", "project.yaml", "spec.md"))
        shutil.copy(idea, tmp / "dropsync.md")
        t0 = time.time()
        cmd = [sys.executable, str(tmp / ".aidlc" / "aidlc.py"), "go", "@dropsync.md", "--yes"] + (["--dry-run"] if dry_run else [])
        try:
            subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            pass
        run_json = tmp / ".aidlc" / "state" / "run.json"
        d = json.loads(run_json.read_text()) if run_json.exists() else {"status": "crashed", "tokens": {"in": 0, "out": 0}}
        ev = tmp / ".aidlc" / "state" / "events.jsonl"
        heals = sum('"heal_attempt"' in l for l in ev.read_text().splitlines()) if ev.exists() else 0
        r = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "idea": idea.name, "dry_run": dry_run, "status": d["status"],
             "tokens": d["tokens"]["in"] + d["tokens"]["out"], "heals": heals, "seconds": round(time.time() - t0),
             "prompts": digest(cfg), "version": version(cfg)}
        base = next((p for p in reversed(prev) if p["idea"] == r["idea"] and p["dry_run"] == dry_run and p["prompts"] != r["prompts"]), None) \
            or next((p for p in reversed(prev) if p["idea"] == r["idea"] and p["dry_run"] == dry_run), None)
        flags = []
        if base:
            if base["status"] == "done" and r["status"] != "done":
                flags.append("STATUS REGRESSION")
            if base["tokens"] and r["tokens"] > base["tokens"] * 1.3:
                flags.append(f"tokens +{r['tokens'] / base['tokens'] - 1:.0%}")
            if r["heals"] > base["heals"] + 2:
                flags.append(f"heals {base['heals']}->{r['heals']}")
        r["flags"] = flags
        regress = regress or bool(flags)
        results.append(r)
        shutil.rmtree(tmp, ignore_errors=True)
    resfile.parent.mkdir(exist_ok=True)
    with open(resfile, "a", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
    return results, regress
