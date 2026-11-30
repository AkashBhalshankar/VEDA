"""`veda doctor`: quick readiness checks. Every check returns a result and never raises."""

from __future__ import annotations

import importlib
import json
import logging
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from veda import db
from veda.log import setup_logging

log = logging.getLogger("veda.doctor")

OK, WARN, FAIL = "ok", "warn", "fail"
GB = 1024**3

HttpFn = Callable[[str, dict | None, float], dict]


@dataclass
class CheckResult:
    """Outcome of one check: status is ok / warn / fail, detail is one short line."""

    name: str
    status: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


def http_json(url: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    """GET (no payload) or POST JSON to url and return the decoded JSON reply."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - local Ollama URL from config
        return json.loads(resp.read().decode("utf-8"))


# ---- config / logging / database -------------------------------------------------------------

def check_config(cfg: dict) -> CheckResult:
    """Report which config file is in use."""
    if cfg.get("config_found"):
        return CheckResult("config", OK, f"loaded {cfg['config_file']}")
    return CheckResult("config", WARN, "veda.yaml not found, using built-in defaults")


def check_logging(cfg: dict) -> CheckResult:
    """Set up logging and report the log file."""
    try:
        log_file = setup_logging(cfg)
    except OSError as exc:
        return CheckResult("logging", FAIL, f"cannot write logs: {exc}")
    return CheckResult("logging", OK, f"writing to {log_file}", {"log_file": str(log_file)})


def check_database(cfg: dict) -> CheckResult:
    """Create/migrate the SQLite database and report its schema version."""
    path = cfg["paths"]["db_file"]
    try:
        version = db.init_db(path)
        tables = db.list_tables(path)
    except Exception as exc:  # sqlite3.Error, OSError, RuntimeError (newer schema)
        return CheckResult("database", FAIL, f"{path}: {exc}")
    missing = [t for t in db.TABLES if t not in tables]
    if missing:
        return CheckResult("database", FAIL, f"missing tables: {', '.join(missing)}")
    return CheckResult("database", OK, f"schema v{version}, {len(tables)} tables at {path}",
                       {"path": str(path), "version": version})


# ---- ollama -------------------------------------------------------------------------------------

def check_ollama(cfg: dict, http: HttpFn = http_json) -> tuple[CheckResult, list[str] | None]:
    """Check the Ollama server responds; also return the installed model names (None if down)."""
    host = cfg["ollama"]["host"].rstrip("/")
    try:
        reply = http(f"{host}/api/tags", None, 5.0)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        detail = f"not reachable at {host} ({_reason(exc)}); start it with 'ollama serve'"
        return CheckResult("ollama", FAIL, detail), None
    names = [m.get("name", "") for m in reply.get("models", []) if isinstance(m, dict)]
    return CheckResult("ollama", OK, f"running at {host} ({len(names)} models)", {"models": names}), names


def _has_model(installed: list[str], wanted: str) -> bool:
    """Match 'qwen2.5:7b' exactly, or a bare name like 'nomic-embed-text' against ':latest'."""
    if ":" not in wanted:
        wanted += ":latest"
    return wanted in installed


def check_models(cfg: dict, installed: list[str] | None) -> list[CheckResult]:
    """Brain model is required; router model is optional (warn only)."""
    if installed is None:
        return [CheckResult("models", FAIL, "skipped: Ollama is not reachable")]
    brain, router = cfg["ollama"].get("brain_model"), cfg["ollama"].get("router_model")
    results = []
    if _has_model(installed, brain):
        results.append(CheckResult("brain model", OK, f"{brain} installed"))
    else:
        results.append(CheckResult("brain model", FAIL, f"{brain} missing; run 'ollama pull {brain}'"))
    if router:
        if _has_model(installed, router):
            results.append(CheckResult("router model", OK, f"{router} installed"))
        else:
            results.append(CheckResult("router model", WARN, f"{router} missing (optional); 'ollama pull {router}'"))
    embed = (cfg.get("rag") or {}).get("embed_model")
    if embed:
        if _has_model(installed, embed):
            results.append(CheckResult("embedding model", OK, f"{embed} installed (file search)"))
        else:
            results.append(CheckResult("embedding model", WARN,
                                       f"{embed} missing (file search uses keywords only); 'ollama pull {embed}'"))
    return results


def check_llm(cfg: dict, http: HttpFn = http_json, clock: Callable[[], float] = time.monotonic) -> CheckResult:
    """Ask the brain model for a tiny reply to prove it loads and answers."""
    host, model = cfg["ollama"]["host"].rstrip("/"), cfg["ollama"]["brain_model"]
    payload = {"model": model, "prompt": "Reply with the single word OK.", "stream": False,
               "options": {"num_predict": 5, "temperature": 0}}
    start = clock()
    try:
        reply = http(f"{host}/api/generate", payload, float(cfg["ollama"].get("timeout_sec", 180)))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return CheckResult("llm reply", FAIL, f"{model} did not answer ({_reason(exc)})")
    seconds = clock() - start
    text = str(reply.get("response", "")).strip()
    if not text:
        return CheckResult("llm reply", FAIL, f"{model} returned an empty reply")
    return CheckResult("llm reply", OK, f"{model} answered '{text[:20]}' in {seconds:.1f}s",
                       {"seconds": round(seconds, 2)})


def _reason(exc: Exception) -> str:
    """Short human reason for a network error."""
    return str(getattr(exc, "reason", None) or exc)[:80]


# ---- disk ---------------------------------------------------------------------------------------

def system_drive() -> Path:
    """Root of the OS drive (C:\\ on Windows, / elsewhere)."""
    if os.name == "nt":
        return Path(os.environ.get("SystemDrive", "C:") + "\\")
    return Path("/")


def _existing_parent(path: Path) -> Path:
    """Nearest existing folder at or above path (data dir may not exist yet)."""
    path = Path(path)
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def check_disk(cfg: dict, usage: Callable = shutil.disk_usage) -> list[CheckResult]:
    """Free space for the data dir's drive and the system drive (each drive reported once)."""
    warn_gb = float(cfg["disk"].get("min_free_gb", 10))
    crit_gb = float(cfg["disk"].get("critical_free_gb", 2))
    targets = [("disk (data)", _existing_parent(cfg["paths"]["data_dir"])), ("disk (system)", system_drive())]
    results, seen = [], set()
    for name, path in targets:
        anchor = path.anchor.upper() or str(path)
        if anchor in seen:
            continue
        seen.add(anchor)
        try:
            total, _used, free = usage(str(path))
        except OSError as exc:
            results.append(CheckResult(name, WARN, f"cannot read {path}: {exc}"))
            continue
        free_gb, pct_used = free / GB, 100 * (total - free) / total if total else 0
        detail = f"{anchor} {free_gb:.1f} GB free of {total / GB:.0f} GB ({pct_used:.0f}% used)"
        status = FAIL if free_gb < crit_gb else WARN if free_gb < warn_gb else OK
        results.append(CheckResult(name, status, detail, {"path": str(path), "free_gb": round(free_gb, 2)}))
    return results


# ---- microphone ---------------------------------------------------------------------------------

def check_mic(sd: Any = None) -> CheckResult:
    """Look for an audio input device via sounddevice (warn, not fail: typed chat always works)."""
    if sd is None:
        try:
            sd = importlib.import_module("sounddevice")
        except (ImportError, OSError) as exc:
            return CheckResult("microphone", WARN, f"unknown: sounddevice unavailable ({exc})")
    try:
        devices = list(sd.query_devices())
        default_in = sd.default.device[0] if sd.default.device else -1
    except Exception as exc:  # PortAudioError and friends
        return CheckResult("microphone", WARN, f"unknown: audio query failed ({exc})")
    inputs = [d for d in devices if int(d.get("max_input_channels", 0)) > 0]
    if not inputs:
        return CheckResult("microphone", WARN, "no input device found; typed chat still works")
    name = inputs[0]["name"]
    if isinstance(default_in, int) and 0 <= default_in < len(devices):
        name = devices[default_in]["name"]
    return CheckResult("microphone", OK, f"{name} ({len(inputs)} input devices)", {"default": name})


# ---- voice models -------------------------------------------------------------------------------

def check_voice_models(cfg: dict) -> CheckResult:
    """Speech models (Whisper, NLLB, Piper voices) present under voice.models_dir."""
    voice = cfg.get("voice") or {}
    root = Path(voice.get("models_dir", "models"))
    stt = voice.get("stt") or {}
    wanted = [stt.get("model"), *(stt.get("models") or {}).values(), voice.get("translate_model"),
              *(voice.get("voices") or {}).values()]
    missing = [w for w in wanted if w and not (root / w).exists()]
    if missing:
        return CheckResult("voice models", WARN, f"missing in {root}: {', '.join(missing)} (see README)",
                           {"missing": missing})
    return CheckResult("voice models", OK, f"{len(wanted)} models in {root}")


# ---- runner -------------------------------------------------------------------------------------

def run_doctor(cfg: dict, skip_llm: bool = False, http: HttpFn = http_json, mic_module: Any = None,
               usage: Callable = shutil.disk_usage) -> list[CheckResult]:
    """Run every check in order and return the results."""
    results = [check_config(cfg), check_logging(cfg), check_database(cfg)]
    ollama, installed = check_ollama(cfg, http)
    results.append(ollama)
    model_results = check_models(cfg, installed)
    results.extend(model_results)
    brain_ok = any(r.name == "brain model" and r.status == OK for r in model_results)
    if skip_llm:
        results.append(CheckResult("llm reply", WARN, "skipped (--skip-llm)"))
    elif brain_ok:
        results.append(check_llm(cfg, http))
    else:
        results.append(CheckResult("llm reply", FAIL, "skipped: brain model not available"))
    results.extend(check_disk(cfg, usage))
    results.append(check_mic(mic_module))
    results.append(check_voice_models(cfg))
    for r in results:
        log.log(logging.ERROR if r.status == FAIL else logging.INFO, "doctor %s: %s - %s", r.name, r.status, r.detail)
    return results


def has_failures(results: list[CheckResult]) -> bool:
    """True if any check failed."""
    return any(r.status == FAIL for r in results)


def format_report(results: list[CheckResult]) -> str:
    """Plain-ASCII table, one line per check, plus a one-line summary."""
    tags = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]"}
    width = max(len(r.name) for r in results) if results else 0
    lines = [f"{tags.get(r.status, '[ ?? ]')} {r.name.ljust(width)}  {r.detail}" for r in results]
    fails = sum(r.status == FAIL for r in results)
    warns = sum(r.status == WARN for r in results)
    lines.append("All systems ready." if not fails and not warns else f"{fails} failed, {warns} warnings.")
    return "\n".join(lines)


def to_json(results: list[CheckResult]) -> str:
    """Machine-readable report."""
    return json.dumps({"ok": not has_failures(results), "checks": [asdict(r) for r in results]}, indent=2)


def safe_print(text: str) -> None:
    """Print without crashing on consoles that cannot encode some characters (Windows cp1252)."""
    enc = sys.stdout.encoding or "utf-8"
    print(text.encode(enc, errors="replace").decode(enc, errors="replace"))
