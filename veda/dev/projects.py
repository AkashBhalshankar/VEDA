"""Project memory: which projects you work on, their stack, notes and decisions, and the active one."""

from __future__ import annotations

import json
import os
import re
import shutil
from contextlib import closing
from datetime import datetime
from pathlib import Path

from veda import db

KNOWN_LIBS = {
    "fastapi": "FastAPI", "django": "Django", "flask": "Flask", "pytest": "pytest", "langchain": "LangChain",
    "langgraph": "LangGraph", "torch": "PyTorch", "tensorflow": "TensorFlow", "numpy": "NumPy", "pandas": "pandas",
    "scikit-learn": "scikit-learn", "streamlit": "Streamlit", "transformers": "Transformers", "openai": "OpenAI SDK",
    "anthropic": "Anthropic SDK", "react": "React", "vite": "Vite", "next": "Next.js", "vue": "Vue",
    "express": "Express", "tailwindcss": "Tailwind", "typescript": "TypeScript", "vitest": "Vitest", "jest": "Jest",
    "spring-boot": "Spring Boot", "electron": "Electron",
}


def _read(path: Path, limit: int = 40000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def detect(path: Path) -> dict:
    """{'languages': [...], 'libs': [...], 'test_cmd': [...] | None, 'run_hint': str | None, 'description': str}."""
    path = Path(path)
    langs: list[str] = []
    libs: set[str] = set()
    test_cmd: list[str] | None = None
    run_hint: str | None = None
    description = ""

    def scan(text: str) -> None:
        tokens = set(re.findall(r"[a-z0-9][a-z0-9_.\-]*", text.lower()))
        for key, nice in KNOWN_LIBS.items():
            if key in tokens or any(t.startswith(key + "-") for t in tokens):
                libs.add(nice)

    py_files = [path / n for n in ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile") if (path / n).exists()]
    if py_files:
        langs.append("Python")
        text = "\n".join(_read(f) for f in py_files)
        scan(text)
        m = re.search(r'^description\s*=\s*"([^"]+)"', text, re.M)
        description = m.group(1) if m else description
        venv_py = path / ".venv" / "Scripts" / "python.exe"
        python = str(venv_py) if venv_py.exists() else "python"
        if (path / "tests").is_dir() or "pytest" in text.lower():
            test_cmd = [python, "-m", "pytest", "-q"]
        main_mod = next((p.parent.name for p in path.glob("*/__main__.py")), None)
        run_hint = f"python -m {main_mod}" if main_mod else None
    pkg = path / "package.json"
    if pkg.exists():
        langs.append("JavaScript/Node")
        text = _read(pkg)
        scan(text)
        try:
            data = json.loads(text)
            scripts = data.get("scripts", {})
            description = description or data.get("description", "")
            if "test" in scripts and test_cmd is None:
                test_cmd = ["npm", "test"]
            run_hint = run_hint or (f"npm run {'dev' if 'dev' in scripts else 'start'}" if scripts else None)
        except ValueError:
            pass
    if (path / "pom.xml").exists():
        langs.append("Java (Maven)")
        libs.update(["Spring Boot"] if "spring-boot" in _read(path / "pom.xml").lower() else [])
        test_cmd = test_cmd or ["mvn", "-q", "test"]
        run_hint = run_hint or "mvn spring-boot:run" if "Spring Boot" in libs else run_hint
    if (path / "build.gradle").exists() or (path / "build.gradle.kts").exists():
        langs.append("Java/Kotlin (Gradle)")
        test_cmd = test_cmd or [str(path / "gradlew.bat") if (path / "gradlew.bat").exists() else "gradle", "test"]
    if (path / "Cargo.toml").exists():
        langs.append("Rust")
        test_cmd = test_cmd or ["cargo", "test"]
        run_hint = run_hint or "cargo run"
    if (path / "go.mod").exists():
        langs.append("Go")
        test_cmd = test_cmd or ["go", "test", "./..."]
    if list(path.glob("*.sln")) or list(path.glob("*.csproj")):
        langs.append(".NET")
        test_cmd = test_cmd or ["dotnet", "test"]
    return {"languages": langs, "libs": sorted(libs), "test_cmd": test_cmd, "run_hint": run_hint,
            "description": description}


def stack_text(info: dict) -> str:
    parts = info["languages"] + [lib for lib in info["libs"]]
    return ", ".join(parts) if parts else "unknown stack"


def _blocked(path: Path) -> str | None:
    p = Path(os.path.abspath(path))
    if len(p.parts) <= 1:
        return "that is a whole drive; pick a project folder"
    for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        root = os.environ.get(name)
        if root and os.path.normcase(str(p)).startswith(os.path.normcase(root)):
            return "that is a system folder"
    return None


class ProjectStore:
    ACTIVE = "dev.active"

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        db.init_db(self.db_path)

    def _conn(self):
        return closing(db.connect(self.db_path))

    def add(self, path: str | Path) -> dict:
        p = Path(os.path.abspath(path))
        if not p.is_dir():
            raise ValueError(f"{p} is not a folder")
        why = _blocked(p)
        if why:
            raise ValueError(why)
        info = detect(p)
        with self._conn() as conn, conn:
            row = conn.execute("SELECT id FROM projects WHERE lower(path) = lower(?)", (str(p),)).fetchone()
            if row:
                conn.execute("UPDATE projects SET stack = ? WHERE id = ?", (stack_text(info), row["id"]))
            else:
                conn.execute("INSERT INTO projects(path, stack, notes) VALUES(?,?,?)", (str(p), stack_text(info), ""))
        return self.get(p.name) or {}

    def all(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY id").fetchall()
        return [dict(r, name=Path(r["path"]).name) for r in rows]

    def get(self, text: str) -> dict | None:
        """Project named (or whose folder name is mentioned) in `text`; the longest matching name wins."""
        low = text.lower()
        hits = [p for p in self.all() if p["name"].lower() in low or low in p["name"].lower() and len(low) >= 3]
        return max(hits, key=lambda p: len(p["name"])) if hits else None

    def remove(self, name: str) -> bool:
        proj = self.get(name)
        if not proj:
            return False
        with self._conn() as conn, conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (proj["id"],))
        if (self.active() or {}).get("id") == proj["id"]:
            db.set_setting(self.db_path, self.ACTIVE, "")
        return True

    def set_active(self, project: dict) -> None:
        db.set_setting(self.db_path, self.ACTIVE, str(project["path"]))

    def active(self) -> dict | None:
        path = db.get_setting(self.db_path, self.ACTIVE, "") or ""
        return next((p for p in self.all() if p["path"].lower() == path.lower()), None) if path else None

    def add_note(self, project: dict, text: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d')}: {text.strip()}"
        with self._conn() as conn, conn:
            row = conn.execute("SELECT notes FROM projects WHERE id = ?", (project["id"],)).fetchone()
            notes = ((row["notes"] if row else "") or "").strip()
            conn.execute("UPDATE projects SET notes = ? WHERE id = ?", ((notes + "\n" + line).strip(), project["id"]))

    def notes(self, project: dict) -> list[str]:
        fresh = next((p for p in self.all() if p["id"] == project["id"]), project)
        return [n for n in (fresh.get("notes") or "").splitlines() if n.strip()]


def open_in_vscode(path: Path, which=shutil.which, popen=None) -> bool:
    """Open a folder in VS Code (`code <folder>`); False if the `code` command is not on PATH."""
    import subprocess

    exe = which("code")
    if not exe:
        return False
    (popen or subprocess.Popen)([exe, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    return True
