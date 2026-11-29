"""Quality gates: policy-as-code (deterministic, zero tokens) + tool availability for lint/audit/coverage."""
import fnmatch
import importlib.util
import json
import re
import shlex
import shutil
from pathlib import Path

IGNORE = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".aidlc", ".next", ".pytest_cache", ".github"}
SKIP_SCAN = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock"}


def tool_available(cmd):
    args = shlex.split(cmd)
    if not args:
        return False
    if args[0] in ("python", "python3"):
        if len(args) >= 3 and args[1] == "-m":
            return importlib.util.find_spec(args[2].split(".")[0]) is not None
        return True
    return shutil.which(args[0]) is not None


def run_policies(cfg):
    pol, root, viol = cfg.policies or {}, cfg.root, []

    def add(rule, file, detail, sev="block"):
        viol.append({"rule": rule, "file": file, "detail": detail, "severity": sev})

    for rf in pol.get("required_files", []):
        if not (root / rf).exists():
            add("required-file", rf, "file is missing")
    gi = root / ".gitignore"
    lines = {l.strip() for l in gi.read_text(errors="ignore").splitlines()} if gi.exists() else set()
    for entry in pol.get("required_gitignore", []):
        if entry not in lines:
            add("gitignore", ".gitignore", f"must ignore '{entry}'")
    max_kb = pol.get("max_file_kb")
    denied = {x.lower() for x in pol.get("denied_licenses", [])}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(part in IGNORE for part in rel.parts):
            continue
        r = str(rel).replace("\\", "/")
        if max_kb and p.stat().st_size > max_kb * 1024 and p.name not in SKIP_SCAN:
            add("max-file-size", r, f"larger than {max_kb} KB")
        if any(fnmatch.fnmatch(p.name, g) for g in pol.get("forbidden_files", [])):
            add("forbidden-file", r, "must not be in the project (secrets/keys)")
        if p.name in SKIP_SCAN or p.stat().st_size > 400_000:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            continue  # binary
        for rule in pol.get("forbidden_patterns", []):
            if rule.get("extensions") and p.suffix not in rule["extensions"]:
                continue
            if any(fnmatch.fnmatch(r, g) for g in rule.get("exclude", [])):
                continue
            m = re.search(rule["regex"], text)
            if m:  # never echo the match itself (it may be a secret)
                add(rule["name"], r, f"line {text[:m.start()].count(chr(10)) + 1}", rule.get("severity", "block"))
        if p.name == "package.json":
            try:
                lic = str(json.loads(text).get("license", "")).lower()
                if lic in denied:
                    add("denied-license", r, lic)
            except Exception:
                pass
        if p.name == "pyproject.toml":
            m = re.search(r'(?mi)^license\s*=\s*["{]?[^"\n]*?([A-Za-z0-9.\-]+)["}]?', text)
            if m and m.group(1).lower() in denied:
                add("denied-license", r, m.group(1))
        if p.name == "requirements.txt" and pol.get("warn_unpinned_requirements", True):
            for l in text.splitlines():
                l = l.strip()
                if l and not l.startswith(("#", "-")) and not re.search(r"[=<>~!]", l):
                    add("unpinned-dependency", r, l, "warn")
    return viol
