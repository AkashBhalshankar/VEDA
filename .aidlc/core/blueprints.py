"""Golden paths: tested starter scaffolds (blueprints) + reusable component packs. Reuse beats regeneration."""
import shutil
import re
from pathlib import Path

import yaml


def _dirs(cfg, kind):
    base = cfg.aidlc / ("blueprints" if kind == "blueprints" else "blueprints/components")
    return [p for p in sorted(base.iterdir()) if p.is_dir() and (p / ("blueprint.yaml" if kind == "blueprints" else "component.yaml")).exists()] if base.exists() else []


def list_blueprints(cfg):
    out = []
    for d in _dirs(cfg, "blueprints"):
        meta = yaml.safe_load((d / "blueprint.yaml").read_text()) or {}
        out.append({"name": meta.get("name", d.name), "description": meta.get("description", ""), "language": meta.get("language")})
    return out


def _copy_tree(src, dst, slug, written):
    if not src.exists():
        return
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        target = dst / rel
        if target.exists():
            continue  # never overwrite the user's files
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(p.read_text(encoding="utf-8").replace("{{name}}", slug), encoding="utf-8")
        except UnicodeDecodeError:
            shutil.copy2(p, target)
        written.append(str(rel).replace("\\", "/"))


def apply(cfg, name, extra_components=()):
    """Copies blueprint (+components) into the project root. Returns project.yaml fragments."""
    bdir = cfg.aidlc / "blueprints" / name
    if not (bdir / "blueprint.yaml").exists():
        raise SystemExit(f"Unknown blueprint '{name}'. Run:  python .aidlc/aidlc.py blueprints")
    meta = yaml.safe_load((bdir / "blueprint.yaml").read_text()) or {}
    slug = re.sub(r"[^a-z0-9-]+", "-", cfg.run_id.lower()).strip("-") or "app"
    written = []
    _copy_tree(bdir / "files", cfg.root, slug, written)
    for comp in list(meta.get("components", [])) + [c for c in extra_components if c not in meta.get("components", [])]:
        cdir = cfg.aidlc / "blueprints" / "components" / comp
        if (cdir / "component.yaml").exists():
            _copy_tree(cdir / "files", cfg.root, slug, written)
    return {"blueprint": name, "language": meta.get("language"), "skills": meta.get("skills", []),
            "commands": meta.get("commands", {}), "smoke_path": meta.get("smoke_path", ""),
            "blueprint_notes": meta.get("notes", ""), "scaffolded": sorted(set(written))}
