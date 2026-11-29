"""The Orchestrator: a deterministic state machine over pipeline.yaml that delegates work to role agents.
Deterministic control = fewer tokens and no 'agent decides to loop forever'. LLMs do the work, code does the routing."""
import hashlib
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import coverage, intake, metrics, quality, trace
from .harness import Escalate, Pause
from .healer import Healer
from .tools import parse_files, write_files
from .vcs import Vcs

SEV = {"high": 0, "medium": 1, "low": 2}


def validate_plan(plan, max_tasks):
    errs = []
    feats = {f["id"] for f in plan.get("features", [])}
    tasks = plan.get("tasks", [])
    ids = [t.get("id") for t in tasks]
    if not feats or not tasks:
        errs.append("plan needs features and tasks")
    if len(tasks) > max_tasks:
        errs.append(f"too many tasks ({len(tasks)} > {max_tasks}); merge small ones")
    if len(set(ids)) != len(ids):
        errs.append("duplicate task ids")
    for t in tasks:
        if t.get("feature") not in feats:
            errs.append(f"{t.get('id')}: unknown feature")
        for d in t.get("deps", []):
            if d not in ids:
                errs.append(f"{t.get('id')}: unknown dep {d}")
    done, left = set(), list(tasks)  # cycle check
    while left:
        step = [t for t in left if all(d in done for d in t.get("deps", []))]
        if not step:
            errs.append("dependency cycle")
            break
        done |= {t["id"] for t in step}
        left = [t for t in left if t not in step]
    return errs


class Orchestrator:
    def __init__(self, cfg, state, harness, runner, learner, interactive=True, auto=False):
        self.cfg, self.st, self.harness, self.runner, self.learner = cfg, state, harness, runner, learner
        self.interactive, self.auto = interactive, auto
        self.vcs = Vcs(cfg, state, harness)
        self.healer = Healer(cfg, state, harness, runner, self.commit)

    # ------------------------------------------------------------ helpers
    def commit(self, msg, files, ref=None):
        sha = self.vcs.commit(msg, files)
        if sha:
            with self.st.lock:
                self.st.data["commits"].append({"sha": sha, "msg": msg, "files": list(files), "phase": self.st.data.get("phase")})
                self.st.save()
        return sha

    def _manifest_digest(self):
        h = hashlib.sha1()
        for name in ("requirements.txt", "requirements-dev.txt", "package.json", "pyproject.toml"):
            p = self.cfg.root / name
            if p.exists():
                h.update(p.read_bytes())
        return h.hexdigest()

    def ensure_install(self):
        """Dependencies are installed before the first test run and whenever a manifest changes."""
        cmd = self.cfg.cmd("install")
        if not cmd or self.st.data.get("installed") == self._manifest_digest():
            return
        self.healer.run("install", cmd)
        self.st.data["installed"] = self._manifest_digest()
        self.st.save()

    def smoke(self, url):
        target = url.rstrip("/") + (self.cfg.project.get("smoke_path") or "")
        tries = self.cfg.h("deploy", "smoke_retries", default=3)
        for i in range(tries):
            try:
                if urllib.request.urlopen(target, timeout=15).status < 400:
                    return True
            except Exception:
                pass
            if i < tries - 1:
                time.sleep(3)
        return False

    # ------------------------------------------------------------ main loop
    def run(self, until=None):
        phases = self.cfg.pipeline["phases"]
        d = self.st.data
        if not self.st.events_path.exists() or self.st.events_path.stat().st_size == 0:
            self.st.log("run_started", run=self.cfg.run_id)
        d["status"], d["pause_reason"] = "running", None
        self.vcs.start()
        i = 0
        try:
            while i < len(phases):
                ph = phases[i]
                if ph["id"] in d["completed_phases"]:
                    i += 1
                    continue
                d["phase"] = ph["id"]
                self.st.save()
                print(f"\n=== phase: {ph['id']} - {ph['description']}")
                if ph.get("gate") is True:      # approval BEFORE the phase
                    self.gate(ph["id"])
                result = getattr(self, f"phase_{ph['id']}")()
                if ph.get("gate") == "after":   # approval AFTER the phase (e.g. review the generated plan)
                    self.gate(ph["id"])
                if result == "REWORK":
                    keep = {"intake", "plan"}
                    d["completed_phases"] = [p for p in d["completed_phases"] if p in keep]
                    i = next(n for n, p in enumerate(phases) if p["id"] == "build")
                    continue
                d["completed_phases"].append(ph["id"])
                self.st.log("phase_done", phase=ph["id"])
                self.st.save()
                if until and ph["id"] == until:
                    d["status"] = "stopped_at_until"
                    self.st.save()
                    return
                i += 1
            d["status"] = "done"
            self.st.save()
            self.finalize()
            print("\nDONE. See .aidlc/state/REPORT.md (also TRACE.md and METRICS.md)")
        except Pause as e:
            d["status"], d["pause_reason"] = "paused", str(e)
            self.st.save()
            print(f"\nPAUSED: {e}")
        except Escalate as e:
            d["status"], d["pause_reason"] = "escalated", e.reason
            self.st.save()
            self.st.log("run_escalated", reason=e.reason, phase=d.get("phase"))
            self.write_escalation(e)
            try:
                metrics.write(self.cfg, self.st, "escalated")
            except Exception:
                pass
            print(f"\nESCALATED: {e.reason}\nSee .aidlc/state/ESCALATION.md. Fix or add a hint:  python .aidlc/aidlc.py correct \"...\"  then  run --resume")

    # ------------------------------------------------------------ gates
    def gate(self, name):
        d = self.st.data
        if self.auto or name in d["approved_gates"]:
            return
        summary = self.gate_summary(name)
        if not self.interactive or not sys.stdin.isatty():
            (self.cfg.state_dir / "GATE.md").write_text(f"# Approval needed: {name}\n\n{summary}\n\nApprove with:\n  python .aidlc/aidlc.py approve {name}\n  python .aidlc/aidlc.py run --resume\n")
            raise Pause(f"waiting for approval of '{name}' (see state/GATE.md)")
        while True:
            print(summary)
            ans = input(f"[{name}] approve? (y / type feedback / q to pause): ").strip()
            if ans.lower() in ("y", "yes"):
                d["approved_gates"].append(name)
                self.st.save()
                return
            if ans.lower() in ("q", "quit", ""):
                raise Pause(f"paused at gate '{name}'")
            self.learner.record_correction(ans, context=name)
            if name == "intake":
                intake.revise_spec(self.cfg, self.runner, ans)
            elif name == "plan":
                self.plan(feedback=ans)

    def gate_summary(self, name):
        if name == "intake":
            return "SPEC:\n" + (self.cfg.spec_path.read_text() if self.cfg.spec_path.exists() else "(missing - run init)")
        if name == "plan":
            return "PLAN:\n" + "\n".join(f"- {t['id']} [{t['feature']}/{t.get('lane')}] {t['title']} personas={t.get('personas')} screens={t.get('screens')} deps={t['deps']}"
                                         for t in self.st.data["tasks"]) if self.st.data["tasks"] else "PLAN: (will be created)"
        if name == "deploy":
            envs = [e for e, c in (("staging", self.cfg.cmd("deploy_staging")), ("prod", self.cfg.cmd("deploy"))) if c]
            return f"All gates passed. Deploy stages: {' -> '.join(envs) if envs else '(no deploy command configured - deploy files only)'}"
        if name == "promote_prod":
            dep = [x for x in self.st.data["deployments"] if x["env"] == "staging"]
            return f"Staging is healthy at {dep[-1]['url'] if dep else '?'}. Promote to production?"
        return name

    # ------------------------------------------------------------ phases
    def phase_intake(self):
        if not self.cfg.spec_path.exists():
            raise Escalate("No spec.md. Run:  python .aidlc/aidlc.py init @dropsync.md")
        errs = coverage.lint_spec(coverage.parse_spec(self.cfg.spec_path.read_text(encoding="utf-8")))
        if errs:
            raise Escalate("Spec is missing personas / feature mapping", detail="; ".join(errs))
        sc = self.cfg.project.get("scaffolded") or []
        if sc and not self.st.data.get("scaffold_committed"):
            self.commit(f"chore: scaffold from blueprint {self.cfg.project.get('blueprint')}", sc)
            self.st.data["scaffold_committed"] = True
            self.st.save()

    def plan(self, feedback=None):
        model = coverage.parse_spec(self.cfg.spec_path.read_text(encoding="utf-8"))
        extra = {"max_tasks": self.cfg.h("plan", "max_tasks", default=40)}
        if feedback:
            extra["user_feedback"] = feedback
        errs = ["x"]
        for attempt in (1, 2):  # plan + one repair round, then stop
            plan = self.runner.call_json("planner", extra=extra)
            coverage.normalize_plan(model, plan)
            errs = validate_plan(plan, extra["max_tasks"]) or coverage.plan_gaps(model, plan)
            if not errs:
                break
            extra["plan_errors"] = "; ".join(errs)
        if errs:
            raise Escalate("Planner could not produce a plan that covers every feature, persona and screen", detail="; ".join(errs))
        d = self.st.data
        d["spec_model"] = model
        d["features"] = [{**f, "merged": False, "unit_tested": False} for f in plan["features"]]
        d["tasks"] = [{**t, "status": "todo", "written": []} for t in plan["tasks"]]
        by = {t["id"]: t for t in d["tasks"]}
        for t in d["tasks"]:  # frontend/QA tasks automatically READ the design files of their ux dependencies
            t["reads"] = sorted({f for dep in t["deps"] if by[dep]["lane"] == "ux" for f in by[dep].get("files", [])})
        self.st.save()
        self.st.log("planned", features=len(d["features"]), tasks=len(d["tasks"]), personas=len(model["personas"]), screens=len(model["screens"]))

    def phase_plan(self):
        if not self.st.data["tasks"]:
            self.plan()

    def phase_build(self):
        par = self.cfg.h("parallel", default=1)
        while True:
            ready = self.st.ready_tasks()
            if not ready:
                break
            batch, used = [], set()
            for t in ready:
                fs = set(t.get("files") or [])
                if fs and fs & used:
                    continue
                batch.append(t)
                used |= fs
                if len(batch) >= par:
                    break
            for t in batch:
                self.st.set_task(t["id"], status="doing")
            with ThreadPoolExecutor(max_workers=len(batch)) as ex:
                list(ex.map(self.build_task, batch))
            self.merge_ready_features()
        pending = [t["id"] for t in self.st.data["tasks"] if t["status"] != "done"]
        if pending:
            raise Escalate("Tasks blocked or not done", detail=", ".join(pending))

    def build_task(self, task):
        for attempt in (1, 2):
            reply = self.runner.call("builder", task=task, extra={"retry_note": "You returned no <file> blocks. Return files."} if attempt == 2 else None)
            applied, rejected = write_files(self.harness, parse_files(reply))
            if applied:
                sha = self.commit(f"feat({task['feature']}/{task['id']}): {task['title']}", applied)
                self.st.set_task(task["id"], status="done", written=applied, commit=sha)
                self.st.log("task_done", task=task["id"], files=applied, rejected=rejected, commit=sha)
                return
        self.st.set_task(task["id"], status="failed")
        raise Escalate(f"Builder produced no files for {task['id']}", key=task["id"])

    def merge_ready_features(self):
        """A feature 'merges' once all its tasks are done and the cheap static check passes (healed if needed)."""
        for f in self.st.data["features"]:
            if f["merged"]:
                continue
            ts = [t for t in self.st.data["tasks"] if t["feature"] == f["id"]]
            if ts and all(t["status"] == "done" for t in ts):
                if self.cfg.cmd("check"):
                    self.healer.run(f"merge:{f['id']}", self.cfg.cmd("check"), feature=f)
                f["merged"] = True
                self.st.save()
                self.st.log("feature_merged", feature=f["id"])

    def _test_cmd(self):
        cmd = self.cfg.cmd("test")
        if not cmd:
            raise Escalate("No test command configured (project.yaml commands.test)")
        return cmd

    def phase_unit_test(self):
        self.ensure_install()
        for f in self.st.data["features"]:
            if f["unit_tested"]:
                continue
            reply = self.runner.call("tester", feature=f, extra={"mode": "unit"})
            applied, _ = write_files(self.harness, parse_files(reply))
            self.commit(f"test({f['id']}): unit tests", applied)
            self.st.log("tests_written", feature=f["id"], files=applied)
            self.healer.run(f"unit:{f['id']}", self._test_cmd(), feature=f)
            f["unit_tested"] = True
            self.st.save()

    def phase_integration_test(self):
        """One journey test file per persona (their point of view), then close any coverage gaps."""
        self.ensure_install()
        model = self.st.data["spec_model"]
        for pid, pname in model["personas"].items():
            feats = [fid for fid, f in model["features"].items() if pid in f["personas"]]
            scr = [sid for sid, sc in model["screens"].items() if pid in sc["personas"]]
            reply = self.runner.call("tester", extra={"mode": "journey", "persona": json.dumps({"id": pid, "name": pname}),
                                                      "features": json.dumps(feats), "screens": json.dumps(scr)})
            applied, _ = write_files(self.harness, parse_files(reply))
            self.commit(f"test({pid}): persona journey", applied)
        self.healer.run("integration", self._test_cmd())
        self.close_test_gaps()

    def coverage_rows(self):
        d = self.st.data
        return coverage.matrix(d["spec_model"], d["tasks"], coverage.test_markers(self.cfg.root))

    def close_test_gaps(self):
        """Deterministic guarantee: every feature x persona and every screen is named in a `covers:` marker of a passing test."""
        for attempt in range(3):
            gaps = [r for r in self.coverage_rows() if not r["tested"]]
            if not gaps:
                return
            if attempt == 2:
                raise Escalate("Some features/personas/screens have no test", detail=json.dumps(gaps)[:1500])
            reply = self.runner.call("tester", extra={"mode": "fill_gaps", "gaps": json.dumps(gaps)})
            applied, _ = write_files(self.harness, parse_files(reply))
            self.commit("test: fill coverage gaps", applied)
            self.healer.run("integration-gaps", self._test_cmd())

    def phase_system_test(self):
        self.ensure_install()
        if self.cfg.cmd("build"):
            self.healer.run("build", self.cfg.cmd("build"))
        self.healer.run("system", self._test_cmd())

    def phase_review(self):
        recs = self.runner.call_json("reviewer", extra={"test_tail": (self.st.data.get("last_cmd") or {}).get("tail", "")})
        recs = sorted([r for r in recs if isinstance(r, dict)], key=lambda r: SEV.get(r.get("severity", "low"), 2))
        recs = recs[: self.cfg.h("review", "max_fixes", default=5)]
        self.st.log("review", recommendations=len(recs))
        if not recs:
            return
        reply = self.runner.call("builder", extra={"mode": "self_correct", "recommendations": json.dumps(recs)})
        applied, _ = write_files(self.harness, parse_files(reply))
        self.commit("refactor: apply review recommendations", applied)
        self.st.log("self_correction", files=applied)
        if applied:  # a correction must never break the build
            self.healer.run("review", self._test_cmd())

    def phase_audit(self):
        d = self.st.data
        board = [{"id": t["id"], "feature": t["feature"], "status": t["status"]} for t in d["tasks"]]
        res = self.runner.call_json("auditor", extra={"board": json.dumps(board), "features": json.dumps(d["features"]),
                                                      "coverage": json.dumps(self.coverage_rows()),
                                                      "last_test": (d.get("last_cmd") or {}).get("tail", "")})
        if res.get("complete") or not res.get("missing"):
            return
        if d["audit_rounds"] >= self.cfg.h("audit", "max_rounds", default=2):
            raise Escalate("Audit still finds missing work after max rounds", detail=json.dumps(res.get("missing"))[:1500])
        d["audit_rounds"] += 1
        existing = {t["id"] for t in d["tasks"]}
        for m in res["missing"]:
            fid = m.get("feature")
            feat = self.st.feature(fid)
            if feat:
                feat["merged"] = feat["unit_tested"] = False
            for t in m.get("tasks", []):
                if t["id"] in existing:
                    t["id"] += f"-r{d['audit_rounds']}"
                t.update(status="todo", deps=[x for x in t.get("deps", []) if x in existing], written=[], feature=fid)
                t.setdefault("lane", "backend")
                t.setdefault("personas", [])
                d["tasks"].append(t)
                existing.add(t["id"])
        self.st.save()
        self.st.log("audit_rework", round=d["audit_rounds"])
        return "REWORK"

    def phase_quality_gate(self):
        """Lint, dependency audit, coverage threshold (tool-based, healed) + policy-as-code (fixed by builder, max 2 rounds)."""
        q = self.cfg.h("quality", default={}) or {}
        qd = self.st.data["quality"] = {"checks": {}, "warnings": []}
        for name in ("lint", "audit", "coverage"):
            cmd = self.cfg.cmd(name)
            if not q.get(name, True) or not cmd:
                qd["checks"][name] = "not configured"
            elif not quality.tool_available(cmd):
                qd["checks"][name] = f"skipped ({cmd.split()[0]} not installed)"
            else:
                self.healer.run(f"quality:{name}", cmd)
                qd["checks"][name] = "passed"
        if q.get("policy", True):
            for rnd in range(3):
                viol = quality.run_policies(self.cfg)
                blocking = [v for v in viol if v["severity"] == "block"]
                qd["warnings"] = [f"{v['rule']}: {v['file']} {v['detail']}" for v in viol if v["severity"] == "warn"]
                if not blocking:
                    qd["checks"]["policy"] = f"passed ({len(qd['warnings'])} warnings)"
                    break
                if rnd == 2:
                    raise Escalate("Policy violations remain after 2 fix rounds", detail=json.dumps(blocking)[:1500])
                reply = self.runner.call("builder", extra={"mode": "self_correct", "violations": json.dumps(blocking)})
                applied, _ = write_files(self.harness, parse_files(reply))
                if not applied:
                    raise Escalate("Builder could not fix policy violations", detail=json.dumps(blocking)[:1500])
                self.commit("fix: policy violations", applied)
                self.healer.run("quality:policy-retest", self._test_cmd())
        self.st.save()
        self.st.log("quality_gate", checks=qd["checks"], warnings=len(qd["warnings"]))

    def phase_deploy(self):
        d = self.st.data
        if not d.get("deploy_files"):   # resuming after the promote gate must not repeat work (or spend tokens again)
            reply = self.runner.call("deployer", extra={"deploy_command": self.cfg.cmd("deploy") or "none"})
            applied, _ = write_files(self.harness, parse_files(reply))
            self.commit("chore: deployment files", applied)
            d["deploy_files"] = True
            self.st.save()
        stages = [(e, c) for e, c in (("staging", self.cfg.cmd("deploy_staging")), ("prod", self.cfg.cmd("deploy"))) if c]
        for env, cmd in stages:
            if any(x["env"] == env for x in d["deployments"]):
                continue  # already deployed in an earlier pass
            if env == "prod" and len(stages) > 1:
                self.gate("promote_prod")
            out = self.healer.run(f"deploy:{env}", cmd)
            urls = re.findall(r"https?://[^\s\"'<>]+", out)
            url = urls[-1] if urls else None
            if url and not self.smoke(url):
                rb = self.cfg.cmd("rollback")
                if rb:
                    try:
                        self.harness.run_cmd(rb)
                    except Exception:
                        pass
                self.st.log("rollback", env=env, url=url)
                raise Escalate(f"Smoke test failed after deploying to {env}" + (" (rollback command was run)" if rb else ""), key=f"deploy:{env}", detail=url)
            sha = self.commit_head()
            d["deployments"].append({"env": env, "url": url, "sha": sha, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
            if url:
                d["live_url"] = url
            self.st.save()
        if stages:
            self.vcs.tag(f"aidlc-{self.cfg.run_id}-deployed")
        self.st.save()

    def commit_head(self):
        if not self.vcs.on:
            return None
        rc, out = self.vcs._git("rev-parse --short HEAD")
        return out.strip() if rc == 0 else None

    def phase_final_check(self):
        d = self.st.data
        problems = [f"task {t['id']} is {t['status']}" for t in d["tasks"] if t["status"] != "done"]
        problems += [f"feature {f['id']} not merged/tested" for f in d["features"] if not (f["merged"] and f["unit_tested"])]
        rows = self.coverage_rows()
        problems += [f"not complete: {r.get('feature') or r.get('screen')} / {r['persona']} (built={r['built']}, tested={r['tested']})" for r in coverage.gaps(rows)]
        if (d.get("last_cmd") or {}).get("rc", 0) != 0:
            problems.append("last command did not pass")
        d["smoke"] = None
        if d.get("live_url"):
            d["smoke"] = "ok" if self.smoke(d["live_url"]) else "failed"
            if d["smoke"] == "failed":
                problems.append(f"smoke test failed for {d['live_url']}")
        if problems:
            raise Escalate("Final check failed", detail="; ".join(problems))
        try:
            d["new_lessons"] = self.learner.reflect(self.runner)
        except Exception as e:  # learning must never break a finished run
            self.st.log("reflect_failed", error=str(e))
        self.st.save()

    # ------------------------------------------------------------ outputs
    def finalize(self):
        self.st.log("run_done")
        m = metrics.write(self.cfg, self.st, "done")
        trace.write(self.cfg, self.st)
        self.write_report(m, self.coverage_rows())

    def write_report(self, m, rows):
        d = self.st.data
        q = d.get("quality") or {}
        lines = ["# AIDLC Run Report", "", "- Status: **complete**", f"- Live URL: {d.get('live_url') or 'n/a (see DEPLOY.md / deploy files)'}",
                 f"- Smoke test: {d.get('smoke') or 'n/a'}", f"- Git branch: {d.get('branch') or 'git off'}  ({len(d['commits'])} commits)",
                 f"- Tokens: in {m['tokens_in']:,} / out {m['tokens_out']:,}   Cost: {('$%.2f' % m['cost_usd']) if m['cost_usd'] is not None else 'n/a'}",
                 f"- Self-heal attempts: {m['heal_attempts']}   First-pass rate: {m['first_pass_rate']:.0%}   Audit rework rounds: {d['audit_rounds']}",
                 "- Details: `TRACE.md` (spec -> task -> commit -> test -> deploy), `METRICS.md`", "", "## Quality gate"]
        lines += [f"- {k}: {v}" for k, v in (q.get("checks") or {}).items()] + [f"- warning: {w}" for w in q.get("warnings", [])]
        lines += ["", "## Deployments"] + ([f"- {x['env']}: {x['url'] or 'n/a'} @ {x.get('sha') or '-'}" for x in d["deployments"]] or ["- none (deploy files only)"])
        lines += ["", "## Features"]
        for f in d["features"]:
            lines.append(f"- [x] {f['id']} {f.get('name', '')}: merged={f['merged']} unit_tested={f['unit_tested']}")
        lines += ["", "## Coverage (feature x persona, screens) - built / tested"]
        for r in rows:
            what = f"{r['feature']} x {r['persona']}" if r["kind"] == "feature x persona" else f"screen {r['screen']} ({r['persona']})"
            lines.append(f"- [{'x' if r['built'] and r['tested'] else ' '}] {what}: built={r['built']} tested={r['tested']} tasks={r['tasks']}")
        lines += ["", "## Tasks"] + [f"- [{'x' if t['status'] == 'done' else ' '}] {t['id']} [{t.get('lane')}] {t['title']} -> {', '.join(t.get('written', []))}" for t in d["tasks"]]
        if d.get("new_lessons"):
            lines += ["", "## New lessons proposed (approve with `python .aidlc/aidlc.py learn --approve all`)"] + [f"- ({l['id']}) {l['text']}" for l in d["new_lessons"]]
        (self.cfg.state_dir / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_escalation(self, e):
        d = self.st.data
        txt = f"""# Escalation: {e.reason}

- Step: {e.key or d.get('phase')}
- Tokens used: in {d['tokens']['in']:,} / out {d['tokens']['out']:,}

## Last error / detail
```
{e.detail}
```

## What to do
1. Fix the cause yourself, or give the agents a hint:  `python .aidlc/aidlc.py correct "your hint"`
2. Resume:  `python .aidlc/aidlc.py run --resume`  (heal counters reset; your hint is injected into builder/healer context)
3. Your hint is also recorded so the learn module can turn it into a lesson.
"""
        (self.cfg.state_dir / "ESCALATION.md").write_text(txt, encoding="utf-8")
