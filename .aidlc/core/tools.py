"""File and repo helpers shared by all agents."""
import re
from pathlib import Path

FILE_RE = re.compile(r'<file path="([^"]+)">\n?(.*?)\n?</file>', re.S)
RUN_RE = re.compile(r"<run>(.*?)</run>", re.S)
SUM_RE = re.compile(r"<summary>(.*?)</summary>", re.S)
IGNORE = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".aidlc", ".next", ".pytest_cache"}


def parse_files(text):
    return [(m.group(1).strip(), m.group(2) + "\n") for m in FILE_RE.finditer(text)]


def parse_runs(text):
    return [m.group(1).strip() for m in RUN_RE.finditer(text) if m.group(1).strip()]


def parse_summary(text):
    m = SUM_RE.search(text)
    return m.group(1).strip() if m else ""


def _is_test(rel):
    return bool(re.search(r"(^|/)(tests?|__tests__)/|test_|\.test\.|\.spec\.", rel))


def _asserts(t):
    return len(re.findall(r"assert|expect\(", t))


def write_files(harness, files):
    """Writes agent output inside the sandbox. Rejects anything that weakens existing tests
    (fewer assertions than before). Returns (applied_paths, rejected[(path, reason)])."""
    applied, rejected = [], []
    for rel, content in files:
        try:
            p = harness.safe_path(rel, write=True)
        except Exception as e:
            rejected.append((rel, str(e)))
            continue
        if _is_test(rel) and p.exists() and _asserts(content) < _asserts(p.read_text(errors="ignore")):
            rejected.append((rel, "would reduce number of assertions (test weakening)"))
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if p.suffix == ".py":  # drop stale bytecode so a same-size, same-second fix is never masked by an old .pyc
            for pyc in (p.parent / "__pycache__").glob(f"{p.stem}.*.pyc"):
                pyc.unlink(missing_ok=True)
        applied.append(rel)
    return applied, rejected


def read_files(harness, rels, max_chars):
    out = []
    for rel in rels:
        try:
            p = harness.safe_path(rel, write=False)
        except Exception:
            continue
        if p.is_file():
            txt = p.read_text(errors="ignore")
            if len(txt) > max_chars:
                txt = txt[:max_chars] + "\n...[truncated]"
            out.append(f"--- {rel}\n{txt}")
    return "\n".join(out)


def files_mentioned(root, text, limit=4):
    found = []
    for m in re.finditer(r"([\w./\\-]+\.(?:py|js|ts|tsx|jsx|json|ya?ml|toml|cfg|ini|html|css))", text):
        rel = m.group(1).replace("\\", "/")
        try:
            p = (Path(root) / rel).resolve() if not rel.startswith("/") else Path(rel).resolve()
            r = p.relative_to(Path(root).resolve())
        except Exception:
            continue
        if p.is_file() and r.parts and r.parts[0] not in IGNORE and str(r) not in found:
            found.append(str(r))
        if len(found) >= limit:
            break
    return found


def repo_map(root, max_entries=120):
    """Compact map: file paths plus top-level signatures, instead of dumping whole files."""
    root = Path(root)
    lines = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(part in IGNORE or part.startswith(".") and part not in (".env.example",) for part in rel.parts):
            continue
        sigs = []
        if p.suffix in (".py", ".js", ".ts", ".tsx", ".jsx") and p.stat().st_size < 200_000:
            pat = r"^\s*(def |class |async def )" if p.suffix == ".py" else r"^\s*export (default )?(async )?(function|const|class) "
            for l in p.read_text(errors="ignore").splitlines():
                if re.match(pat, l):
                    sigs.append(l.strip()[:80])
                if len(sigs) >= 8:
                    break
        lines.append(f"{rel}" + (("  :: " + " | ".join(sigs)) if sigs else ""))
        if len(lines) >= max_entries:
            lines.append("...[map truncated]")
            break
    return "\n".join(lines) or "(empty project)"
