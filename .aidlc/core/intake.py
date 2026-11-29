"""Phase 0: read the idea file (dropsync.md / plan.md / idea.md), scan the project, ask only the gaps, write spec.md."""
import json
from pathlib import Path

from . import blueprints, coverage

DEFAULT_NAMES = ["dropsync.md", "idea.md", "plan.md"]


def resolve_input(cfg, ref):
    cands = []
    if ref:
        r = ref.lstrip("@")
        cands += [Path(r), cfg.root / r.lstrip("/"), cfg.context_dir / Path(r).name]
    for n in DEFAULT_NAMES:
        cands += [cfg.root / n, cfg.context_dir / n]
    return next((c for c in cands if c.is_file()), None)


def scan_project(cfg):
    root = cfg.root
    names = {p.name for p in root.iterdir() if not p.name.startswith(".")} if root.exists() else set()
    info = {"existing_files": sorted(names)[:40], "language": None, "skills": [], "commands": {}}
    if "package.json" in names:
        pkg = {}
        try:
            pkg = json.loads((root / "package.json").read_text())
        except Exception:
            pass
        scripts = pkg.get("scripts", {})
        info.update(language="node", skills=["node-web"])
        info["commands"] = {k: v for k, v in {
            "install": "npm install", "test": "npm test" if "test" in scripts else None,
            "build": "npm run build" if "build" in scripts else None,
            "check": "npm run lint" if "lint" in scripts else None}.items() if v}
    elif names & {"requirements.txt", "pyproject.toml"} or any(n.endswith(".py") for n in names):
        reqs = (root / "requirements.txt").read_text() if "requirements.txt" in names else ""
        info.update(language="python", skills=["python"])
        info["commands"] = {"test": "pytest -q" if "pytest" in reqs else "python -m unittest discover -s tests -t ."}
        if "requirements.txt" in names:
            info["commands"]["install"] = "pip install -r requirements.txt"
    return info


def run(cfg, state, runner, ref=None, interactive=True, blueprint=None):
    src = resolve_input(cfg, ref)
    if not src:
        raise SystemExit("No idea file found. Create dropsync.md (or plan.md / idea.md) in the project root and run:\n"
                         "  python .aidlc/aidlc.py init @dropsync.md")
    idea = src.read_text(encoding="utf-8")
    scan = scan_project(cfg)
    bps = json.dumps(blueprints.list_blueprints(cfg))
    first = runner.call_json("clarifier", extra={"phase": "questions", "idea": idea, "project_scan": json.dumps(scan), "blueprints": bps})
    answers = {}
    for q in (first.get("questions") or [])[:5]:
        if interactive:
            a = input(f"? {q}\n> ").strip()
        else:
            a = ""
        answers[q] = a or "decide for me, pick sensible defaults"
    second = runner.call_json("clarifier", extra={"phase": "spec", "idea": idea, "project_scan": json.dumps(scan),
                                                 "answers": json.dumps(answers), "blueprints": bps})
    spec = second["spec"]
    errs = coverage.lint_spec(coverage.parse_spec(spec))
    if errs:  # one repair round so the spec always has personas, feature->persona mapping and well-formed screens
        spec = runner.call("clarifier", extra={"phase": "revise", "current_spec": spec,
                                               "feedback": "Fix these spec problems: " + "; ".join(errs)}).strip() + "\n"
        errs = coverage.lint_spec(coverage.parse_spec(spec))
        if errs:
            cfg.spec_path.write_text(spec, encoding="utf-8")
            raise SystemExit("Spec still has problems - edit .aidlc/context/spec.md or your idea file:\n- " + "\n- ".join(errs))
    cfg.spec_path.write_text(spec, encoding="utf-8")
    proj = dict(scan)
    ai = second.get("project", {})
    chosen = blueprint or ai.get("blueprint")
    bp = {}
    if chosen and chosen != "none":
        bp = blueprints.apply(cfg, chosen, ai.get("components") or [])   # golden path: reuse tested scaffolds
        print(f"Blueprint '{chosen}' applied: {len(bp['scaffolded'])} files scaffolded")
    proj.update({k: v for k, v in ai.items() if k not in ("commands", "blueprint", "components")})
    proj.update({k: v for k, v in bp.items() if k not in ("commands", "skills") and v})
    proj["skills"] = list(dict.fromkeys(list(scan.get("skills", [])) + list(bp.get("skills", [])) + list(ai.get("skills", []))))
    proj["commands"] = {**scan.get("commands", {}), **(bp.get("commands") or {}), **(ai.get("commands") or {})}
    proj.pop("existing_files", None)
    cfg.save_project(proj)
    state.log("intake_done", source=str(src), questions=len(answers))
    state.data["status"] = "intake_done"
    state.save()
    return cfg.spec_path


def revise_spec(cfg, runner, feedback):
    cur = cfg.spec_path.read_text(encoding="utf-8")
    new = runner.call("clarifier", extra={"phase": "revise", "current_spec": cur, "feedback": feedback})
    cfg.spec_path.write_text(new.strip() + "\n", encoding="utf-8")
    return new
