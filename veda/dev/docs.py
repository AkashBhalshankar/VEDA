"""Standup summaries from git history and a README draft from what the project folder contains."""

from __future__ import annotations

import os
from pathlib import Path

from veda.dev.projects import detect, stack_text

SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", ".idea", ".vscode",
        ".pytest_cache", ".ruff_cache", "htmlcov", ".mypy_cache", "egg-info"}
ABOUT = {"tests": "tests", "test": "tests", "docs": "documentation", "scripts": "helper scripts", "src": "source code",
         "ui": "user interface", "design": "design notes", "data": "local data (not committed)",
         "models": "downloaded models (not committed)", "logs": "log files", "reports": "generated reports",
         "assets": "images and static files", "public": "static files", "app": "application code",
         "README.md": "this file", "LICENSE": "license", "pyproject.toml": "Python project settings",
         "requirements.txt": "Python dependencies", "package.json": "Node project settings",
         ".gitignore": "files git ignores", "CHANGELOG.md": "what changed in each version"}


def unique_name(folder: Path, name: str) -> Path:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, n = folder / name, 2
    while candidate.exists():
        candidate = folder / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def standup(entries: list[tuple[str, str, list[str], int]], hours: int = 24) -> str:
    """entries: (project name, branch, commit lines, uncommitted file count)."""
    busy = [e for e in entries if e[2] or e[3]]
    if not busy:
        return f"Nothing to report: no commits or open changes in your projects in the last {hours} hours."
    lines = [f"Standup, last {hours} hours:"]
    for name, branch, commits, dirty in busy:
        head = f"  {name} ({branch}): {len(commits)} commit{'s' if len(commits) != 1 else ''}"
        head += f", {dirty} uncommitted file{'s' if dirty != 1 else ''}" if dirty else ""
        lines.append(head)
        lines += [f"    - {c}" for c in commits[:6]]
        if len(commits) > 6:
            lines.append(f"    ... and {len(commits) - 6} more")
    return "\n".join(lines)


def readme_draft(path: Path) -> str:
    """A README skeleton from the stack, scripts and folder layout. Fill in the human parts."""
    info = detect(path)
    title = path.name.replace("-", " ").replace("_", " ").strip().title() or "Project"
    blurb = info["description"] or "_One sentence about what this project does and who it is for._"
    out = [f"# {title}", "", blurb, ""]
    if info["languages"] or info["libs"]:
        out += ["## Stack", "", f"{stack_text(info)}.", ""]
    out += ["## Getting started", ""]
    steps = []
    if "Python" in info["languages"]:
        steps += ["python -m venv .venv", ".venv\\Scripts\\activate",
                  "pip install -r requirements.txt" if (path / "requirements.txt").exists() else "pip install -e ."]
    if "JavaScript/Node" in info["languages"]:
        steps += ["npm install"]
    if "Rust" in info["languages"]:
        steps += ["cargo build"]
    if steps:
        out += ["```powershell", *steps, "```", ""]
    if info["run_hint"]:
        out += ["Run it:", "", "```powershell", info["run_hint"], "```", ""]
    if info["test_cmd"]:
        shown = " ".join(Path(info["test_cmd"][0]).name if i == 0 else a for i, a in enumerate(info["test_cmd"]))
        out += ["## Tests", "", "```powershell", shown.replace("python.exe", "python"), "```", ""]
    entries = sorted((e for e in os.scandir(path) if e.name not in SKIP and not e.name.endswith(".egg-info")),
                     key=lambda e: (not e.is_dir(), e.name.lower()))[:16]
    if entries:
        out += ["## Project layout", ""]
        for e in entries:
            about = ABOUT.get(e.name, "")
            out.append(f"- `{e.name}{'/' if e.is_dir() else ''}`" + (f" - {about}" if about else ""))
        out.append("")
    if (path / "LICENSE").exists():
        out += ["## License", "", "See the LICENSE file.", ""]
    return "\n".join(out)
