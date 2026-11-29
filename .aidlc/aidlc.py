#!/usr/bin/env python3
"""AIDLC Software Factory kit.  Drop the .aidlc/ folder into any project, then ONE command:

  python .aidlc/aidlc.py go @dropsync.md            idea -> spec -> plan -> build -> test -> heal -> quality -> deploy -> report

Everyday:  go | status | approve <gate> | correct "hint" | learn | doctor
Factory:   queue add|list|run|resume | blueprints | metrics | trace | bench | prompts
"""
import argparse
import importlib.util
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import bench, blueprints, intake, metrics  # noqa: E402
from core.agents import Runner  # noqa: E402
from core.config import Config  # noqa: E402
from core.context import ContextBuilder  # noqa: E402
from core.factory import Backlog  # noqa: E402
from core.harness import Harness  # noqa: E402
from core.learner import Learner  # noqa: E402
from core.llm import get_provider  # noqa: E402
from core.orchestrator import Orchestrator  # noqa: E402
from core.state import State  # noqa: E402


class LazyProvider:
    """Only creates the LLM client when an agent is actually called, so approve/status/learn/etc. need no SDK or API key."""

    def __init__(self, cfg, dry):
        self.cfg, self.dry, self._p = cfg, dry, None

    def complete(self, **kw):
        if self._p is None:
            self._p = get_provider(self.cfg, self.dry)
        return self._p.complete(**kw)


def build(args):
    cfg = Config(getattr(args, "root", None), getattr(args, "run", None))
    if getattr(args, "budget", None):
        cfg.harness.setdefault("budget", {})["total_tokens"] = int(args.budget)
    st = State(cfg)
    if getattr(args, "dry_run", False):
        st.data["dry_run"] = True
        st.save()
    harness = Harness(cfg, st)
    learner = Learner(cfg, st)
    provider = LazyProvider(cfg, st.data.get("dry_run", False))
    runner = Runner(cfg, st, harness, provider, ContextBuilder(cfg, st, learner, harness))
    return cfg, st, harness, learner, runner


def do_go(args, resume=False):
    """init (if needed) + run. Returns final state status."""
    cfg, st, harness, learner, runner = build(args)
    if st.data.get("dry_run"):
        print("[DRY RUN] fake agents - nothing real is built. For a real run:  python .aidlc/aidlc.py reset  then  go (without --dry-run)")
    interactive = sys.stdin.isatty() and not args.yes
    if not resume and not (cfg.spec_path.exists() and cfg.project):
        path = intake.run(cfg, st, runner, getattr(args, "file", None), interactive=interactive, blueprint=getattr(args, "blueprint", None))
        print(f"Spec written: {path}")
    if resume:
        st.data["heal"], st.data["pause_reason"] = {}, None
        st.save()
    Orchestrator(cfg, st, harness, runner, learner, interactive=sys.stdin.isatty(), auto=args.yes).run(until=getattr(args, "until", None))
    return st.data["status"], st, cfg


def ns(**kw):
    return argparse.Namespace(**kw)


def cmd_queue(args):
    cfg0 = Config(getattr(args, "root", None))
    bl = Backlog(cfg0)
    if args.qcmd == "add":
        it = bl.add(args.file, args.budget, args.blueprint)
        print(f"queued {it['id']} ({it['slug']}) budget {it['budget_tokens']:,} tokens")
    elif args.qcmd == "list":
        items = bl.load()
        wip = cfg0.h("factory", "wip_limit", default=1)
        print(f"WIP: {len(bl.open_items())}/{wip} open")
        for i in items:
            print(f"{i['id']:4} {i['status']:11} {i['slug']:34} tokens {i['tokens']:>9,}/{i['budget_tokens']:,}  {i.get('live_url') or ''}")
        if not items:
            print("(empty) add ideas with:  queue add @idea.md")
    elif args.qcmd in ("run", "resume"):
        wip = cfg0.h("factory", "wip_limit", default=1)
        while True:
            if args.qcmd == "resume":
                it, resume = bl.get(args.ident), True
                if not it:
                    raise SystemExit(f"unknown idea {args.ident}")
            else:
                it, resume = bl.next_queued(), False
                if not it:
                    print("queue empty")
                    break
                if len(bl.open_items()) >= wip:
                    print(f"WIP limit {wip} reached - finish or resume open ideas first:")
                    for o in bl.open_items():
                        print(f"  {o['id']} {o['status']} {o['slug']}  ->  queue resume {o['id']}")
                    break
            bl.update(it["id"], status="in_progress")
            a = ns(root=None, run=it["slug"], file=it["idea"], yes=args.yes, dry_run=args.dry_run, blueprint=it.get("blueprint"),
                   budget=it["budget_tokens"], until=None)
            status, st, cfg = do_go(a, resume=resume)
            total = st.data["tokens"]["in"] + st.data["tokens"]["out"]
            bl.update(it["id"], status={"done": "done", "escalated": "escalated", "paused": "paused"}.get(status, "failed"),
                      tokens=total, live_url=st.data.get("live_url"))
            print(f"--- {it['id']} -> {status}")
            if args.qcmd == "resume":
                break


def cmd_doctor(args):
    ok = lambda c, msg, fix="": print(("[ok]   " if c else "[WARN] ") + msg + ("" if c else f"  -> {fix}"))
    ok(sys.version_info >= (3, 10), f"python {sys.version.split()[0]}", "need Python 3.10+")
    ok(importlib.util.find_spec("yaml") is not None, "pyyaml", "pip install pyyaml")
    ok(importlib.util.find_spec("anthropic") is not None, "anthropic SDK", "pip install anthropic  (or use --dry-run)")
    import os
    ok(bool(os.environ.get("ANTHROPIC_API_KEY")), "ANTHROPIC_API_KEY set", "export ANTHROPIC_API_KEY=...  (or use --dry-run)")
    for tool, why in (("git", "commits, branches, traceability"), ("node", "Node projects"), ("npm", "Node projects"), ("docker", "container deploys"),
                      ("vercel", "Vercel deploys"), ("flyctl", "Fly.io deploys"), ("gh", "GitHub")):
        ok(shutil.which(tool) is not None, f"{tool} ({why})", "optional: install if you need it")
    cfg = Config(getattr(args, "root", None))
    ok(len(blueprints.list_blueprints(cfg)) > 0, f"{len(blueprints.list_blueprints(cfg))} blueprints available")


def main():
    ap = argparse.ArgumentParser(prog="aidlc", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="project root (default: parent of .aidlc)")
    ap.add_argument("--run", help="named run (factory mode: separate state + workspace per idea)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, file=True):
        if file:
            p.add_argument("file", nargs="?")
        p.add_argument("--yes", action="store_true", help="auto-approve gates")
        p.add_argument("--dry-run", action="store_true", help="fake agents, no API key needed")
        p.add_argument("--blueprint", help="golden-path scaffold (see: blueprints)")
        p.add_argument("--budget", type=int, help="token budget for this run")

    p = sub.add_parser("go", help="init + run in one command"); common(p); p.add_argument("--until")
    p = sub.add_parser("init"); common(p)
    p = sub.add_parser("run"); common(p, file=False); p.add_argument("--resume", action="store_true"); p.add_argument("--until")
    p = sub.add_parser("approve"); p.add_argument("gate")
    sub.add_parser("status")
    p = sub.add_parser("correct"); p.add_argument("text")
    p = sub.add_parser("learn"); p.add_argument("--reflect", action="store_true"); p.add_argument("--approve"); p.add_argument("--reject")
    sub.add_parser("reset"); sub.add_parser("doctor"); sub.add_parser("blueprints"); sub.add_parser("metrics"); sub.add_parser("trace")
    p = sub.add_parser("bench"); p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("prompts"); p.add_argument("action", nargs="?", default="status", choices=["status", "lock"])
    q = sub.add_parser("queue"); qs = q.add_subparsers(dest="qcmd", required=True)
    p = qs.add_parser("add"); p.add_argument("file"); p.add_argument("--budget", type=int); p.add_argument("--blueprint")
    qs.add_parser("list")
    p = qs.add_parser("run"); p.add_argument("--yes", action="store_true"); p.add_argument("--dry-run", action="store_true")
    p = qs.add_parser("resume"); p.add_argument("ident"); p.add_argument("--yes", action="store_true"); p.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.cmd == "queue":
        return cmd_queue(args)
    if args.cmd == "doctor":
        return cmd_doctor(args)
    if args.cmd == "go":
        do_go(args)
        return
    if args.cmd == "run":
        do_go(args, resume=args.resume)
        return
    cfg, st, harness, learner, runner = build(args) if args.cmd not in ("bench", "prompts", "metrics", "blueprints") else (Config(args.root, args.run), None, None, None, None)

    if args.cmd == "init":
        path = intake.run(cfg, st, runner, args.file, interactive=sys.stdin.isatty() and not args.yes, blueprint=args.blueprint)
        print(f"Spec written: {path}\nProject config: {cfg.project_path.name}\nNext: python .aidlc/aidlc.py run")
    elif args.cmd == "approve":
        if args.gate not in st.data["approved_gates"]:
            st.data["approved_gates"].append(args.gate)
            st.save()
        print(f"approved: {args.gate}")
    elif args.cmd == "status":
        d = st.data
        counts = {}
        for t in d["tasks"]:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        print(f"status={d['status']} phase={d['phase']} tasks={counts} tokens={d['tokens']} live_url={d['live_url']} paused={d['pause_reason']}")
        print(f"quality={d.get('quality', {}).get('checks')} deployments={[(x['env'], x['url']) for x in d['deployments']]} commits={len(d['commits'])}")
    elif args.cmd == "correct":
        learner.record_correction(args.text, context="cli")
        print("noted: injected into builder/healer context and queued for learning")
    elif args.cmd == "learn":
        if args.reflect:
            for l in learner.reflect(runner):
                print(f"new lesson ({l['id']}): {l['text']}")
        if args.approve:
            learner.set_status("all" if args.approve == "all" else args.approve.split(","), "approved")
        if args.reject:
            learner.set_status(args.reject.split(","), "rejected")
        for l in learner.load():
            print(f"[{l['status']:8}] ({l['id']}) x{l.get('evidence', 1)} {l['text']}")
    elif args.cmd == "reset":
        st.reset()
        print("state reset (spec, lessons and project config are kept)")
    elif args.cmd == "blueprints":
        for b in blueprints.list_blueprints(cfg):
            print(f"{b['name']:20} [{b['language']}] {b['description']}")
        print("\nUse: go @dropsync.md --blueprint <name>   (or let the Clarifier pick one)")
    elif args.cmd == "metrics":
        print(metrics.summary(cfg))
    elif args.cmd == "trace":
        p = cfg.state_dir / "TRACE.md"
        print(p.read_text() if p.exists() else "No TRACE.md yet (finish a run first).")
    elif args.cmd == "prompts":
        if args.action == "lock":
            d = bench.lock(cfg)
            print(f"locked version {d['version']} digest {d['digest']} ({len(d['files'])} files)")
        else:
            print(bench.status(cfg))
    elif args.cmd == "bench":
        results, regress = bench.run(cfg, args.dry_run)
        for r in results:
            print(f"{r['idea']:28} {r['status']:10} tokens {r['tokens']:>9,} heals {r['heals']} {r['seconds']}s {' '.join(r['flags'])}")
        print(f"prompts {results[0]['prompts']} (v{results[0]['version']})  ->  {'REGRESSION' if regress else 'no regression'}")
        sys.exit(1 if regress else 0)


if __name__ == "__main__":
    main()
