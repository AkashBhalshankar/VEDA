"""Persona (POV) coverage: deterministic checks so no feature, screen or persona can be silently missed.
Everything here is plain code (zero tokens). Spec format it understands:

  ## Personas
  - P1 - Admin: manages catalogue
  ## Feature: F1 - Orders
  - Personas: P1, P2
  ## Screen: S1 - Order list (persona P1, feature F1)
"""
import re
from pathlib import Path

LANES = {"ux", "frontend", "backend", "data", "qa", "devops", "security"}
SHARED_LANES = {"backend", "data", "devops", "security"}   # shared infra: serves every persona of its feature
IGNORE = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".aidlc"}


def parse_spec(text):
    personas, features, screens, bad = {}, {}, {}, []
    for c in re.split(r"(?m)^(?=## )", text):
        head = c.splitlines()[0] if c.strip() else ""
        if head.startswith("## Personas"):
            for m in re.finditer(r"(?m)^\s*-\s*(P\d+)\s*[-:\u2013]\s*([^:\n]+)", c):
                personas[m.group(1)] = m.group(2).strip()
        elif head.startswith("## Feature"):
            m = re.match(r"## Feature:?\s*(F\d+)\s*[-:\u2013]?\s*(.*)", head)
            if m:
                ps = re.search(r"(?mi)^\s*-\s*Personas?:\s*(.+)$", c)
                features[m.group(1)] = {"name": m.group(2).strip(), "personas": re.findall(r"P\d+", ps.group(1)) if ps else []}
            else:
                bad.append(head)
        elif head.startswith("## Screen"):
            m = re.match(r"## Screen:?\s*(S\d+)\s*[-:\u2013]?\s*([^(]*)\((.*)\)", head)
            if m:
                screens[m.group(1)] = {"name": m.group(2).strip(), "personas": re.findall(r"P\d+", m.group(3)),
                                       "features": re.findall(r"F\d+", m.group(3))}
            else:
                bad.append(head)
    return {"personas": personas, "features": features, "screens": screens, "bad": bad}


def lint_spec(model):
    errs = [f"unparseable header: {h}" for h in model["bad"]]
    if not model["personas"]:
        errs.append("no '## Personas' section with '- P1 - Name: ...' entries")
    if not model["features"]:
        errs.append("no '## Feature: F1 - Name' sections")
    used = set()
    for fid, f in model["features"].items():
        if not f["personas"]:
            errs.append(f"{fid} has no '- Personas: P1, P2' line")
        for p in f["personas"]:
            used.add(p)
            if p not in model["personas"]:
                errs.append(f"{fid} references unknown persona {p}")
    for p in model["personas"]:
        if p not in used:
            errs.append(f"persona {p} is not served by any feature")
    if model["screens"]:  # a product with a UI: every persona must own at least one screen (no invisible roles)
        with_screen = {p for sc in model["screens"].values() for p in sc["personas"]}
        for p in model["personas"]:
            if p not in with_screen:
                errs.append(f"persona {p} has no screen (add '## Screen: Sx - name (persona {p}, feature Fx)')")
    for sid, s in model["screens"].items():
        if not s["personas"] or any(p not in model["personas"] for p in s["personas"]):
            errs.append(f"{sid} needs known persona(s) in its header")
        if not s["features"] or any(f not in model["features"] for f in s["features"]):
            errs.append(f"{sid} needs known feature(s) in its header")
    return errs


def normalize_plan(model, plan):
    """Fill safe defaults: lane=backend; shared lanes serve all personas of their feature; screens=[]."""
    for t in plan.get("tasks", []):
        t["lane"] = (t.get("lane") or "backend").lower()
        t.setdefault("screens", [])
        t.setdefault("deps", [])
        if not t.get("personas") and t["lane"] in SHARED_LANES:
            t["personas"] = list(model["features"].get(t.get("feature"), {}).get("personas", []))
        t.setdefault("personas", [])
    for f in plan.get("features", []):
        f["personas"] = model["features"].get(f["id"], {}).get("personas", [])


def plan_gaps(model, plan):
    errs, tasks = [], plan.get("tasks", [])
    spec_f, plan_f = set(model["features"]), {f["id"] for f in plan.get("features", [])}
    for fid in sorted(spec_f - plan_f):
        errs.append(f"plan drops spec feature {fid}")
    for fid in sorted(plan_f - spec_f):
        errs.append(f"plan invents feature {fid} (not in spec)")
    for fid in spec_f & plan_f:
        if not any(t.get("feature") == fid for t in tasks):
            errs.append(f"{fid} has no tasks")
    for t in tasks:
        if t["lane"] not in LANES:
            errs.append(f"{t.get('id')}: unknown lane '{t['lane']}' (use {sorted(LANES)})")
        for p in t.get("personas", []):
            if p not in model["personas"]:
                errs.append(f"{t.get('id')}: unknown persona {p}")
        for s in t.get("screens", []):
            if s not in model["screens"]:
                errs.append(f"{t.get('id')}: unknown screen {s}")
    for fid, f in model["features"].items():
        for p in f["personas"]:
            if not any(t.get("feature") == fid and p in t.get("personas", []) for t in tasks):
                errs.append(f"{fid} has no task for persona {p}")
    for sid in model["screens"]:
        ts = [t for t in tasks if sid in t.get("screens", [])]
        ux = {t["id"] for t in ts if t["lane"] == "ux"}
        if not ux:
            errs.append(f"screen {sid} has no 'ux' lane task (design first)")
        if not any(t["lane"] == "frontend" for t in ts):
            errs.append(f"screen {sid} has no 'frontend' lane task")
        for t in ts:
            if t["lane"] == "frontend" and ux and not (set(t["deps"]) & ux):
                errs.append(f"{t['id']} (frontend for {sid}) must depend on the ux task")
    return errs


def test_markers(root):
    return [ids for _, ids in test_files(root)]


def test_files(root):
    """Each test file declares what it proves with a comment line: `# covers: F1, P1, S2`. Returns [(relpath, ids)]."""
    out = []
    for p in Path(root).rglob("*"):
        rel = p.relative_to(root)
        if not p.is_file() or any(part in IGNORE for part in rel.parts):
            continue
        if not re.search(r"(^|/)(tests?|__tests__)/|test_|\.test\.|\.spec\.", str(rel).replace("\\", "/")):
            continue
        try:
            txt = p.read_text(errors="ignore")
        except Exception:
            continue
        ids = set()
        for m in re.finditer(r"covers:\s*([^\n]+)", txt):
            ids |= set(re.findall(r"\b[FPS]\d+\b", m.group(1)))
        if ids:
            out.append((str(rel).replace("\\", "/"), ids))
    return out


def matrix(model, tasks, markers):
    rows = []
    for fid, f in model["features"].items():
        for p in f["personas"]:
            ts = [t for t in tasks if t.get("feature") == fid and (p in t.get("personas", []) or t.get("lane") in SHARED_LANES)]
            rows.append({"kind": "feature x persona", "feature": fid, "persona": p, "tasks": [t["id"] for t in ts],
                         "built": bool(ts) and all(t["status"] == "done" for t in ts),
                         "tested": any({fid, p} <= m for m in markers)})
    for sid, s in model["screens"].items():
        ts = [t for t in tasks if sid in t.get("screens", [])]
        rows.append({"kind": "screen", "screen": sid, "persona": ",".join(s["personas"]), "tasks": [t["id"] for t in ts],
                     "built": bool(ts) and all(t["status"] == "done" for t in ts),
                     "tested": any(sid in m for m in markers)})
    return rows


def gaps(rows):
    return [r for r in rows if not (r["built"] and r["tested"])]
