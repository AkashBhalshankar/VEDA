"""Ollama model manager: list, benchmark, pull and switch the brain model."""

from __future__ import annotations

import json
import re
import shutil
import urllib.error
import urllib.request
from pathlib import Path

BENCH_PROMPT = "Explain in two sentences what a Python virtual environment is."
MIN_FREE_GB = 10


def _http(url: str, body: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - local Ollama
        return json.loads(resp.read())


def list_models(cfg: dict, http=_http) -> list[dict]:
    """[{'name', 'size', 'roles': ['brain', 'router', 'embeddings']}] for the installed models."""
    host = cfg["ollama"]["host"].rstrip("/")
    roles = {cfg["ollama"].get("brain_model"): "brain", cfg["ollama"].get("router_model"): "router",
             cfg.get("rag", {}).get("embed_model"): "file search"}
    out = []
    for m in http(f"{host}/api/tags").get("models", []):
        name = m.get("name", "")
        short = name.removesuffix(":latest")
        role = roles.get(name) or roles.get(short) or ""
        out.append({"name": name, "size": int(m.get("size", 0)), "role": role})
    return sorted(out, key=lambda r: r["name"])


def has_model(models: list[dict], name: str) -> dict | None:
    want = name.lower().removesuffix(":latest")
    return next((m for m in models if m["name"].lower().removesuffix(":latest") == want), None)


def benchmark(cfg: dict, names: list[str], http=_http, prompt: str = BENCH_PROMPT, tokens: int = 48,
              timeout: float = 240) -> list[dict]:
    """Generate a short answer with each model: tokens per second, and the load time the first call needed."""
    host = cfg["ollama"]["host"].rstrip("/")
    rows = []
    for name in names:
        try:
            r = http(f"{host}/api/generate", {"model": name, "prompt": prompt, "stream": False,
                                              "options": {"num_predict": tokens, "temperature": 0}}, timeout)
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            rows.append({"name": name, "error": str(exc)[:80]})
            continue
        evals, dur = r.get("eval_count", 0), r.get("eval_duration", 0)
        rows.append({"name": name, "tokens_per_sec": round(evals / (dur / 1e9), 1) if dur else 0.0,
                     "load_sec": round(r.get("load_duration", 0) / 1e9, 1), "tokens": evals})
    return rows


def free_gb(path: Path | str) -> float:
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free / 1024**3
    except OSError:
        return 0.0


def models_dir() -> Path:
    import os

    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def pull(cfg: dict, name: str, http=_http, timeout: float = 7200) -> str:
    """Download a model through Ollama (blocking; run it in a thread)."""
    host = cfg["ollama"]["host"].rstrip("/")
    r = http(f"{host}/api/pull", {"model": name, "stream": False}, timeout)
    return r.get("status", "done")


def set_brain_model(cfg: dict, name: str) -> str:
    """Change `ollama.brain_model` in veda.yaml (keeping a .bak copy and every comment) and in memory.
    Returns the previous model."""
    old = cfg["ollama"]["brain_model"]
    file = cfg.get("config_file")
    if file:
        file = Path(file)
        text = file.read_text(encoding="utf-8")
        new_text, n = re.subn(r"(?m)^(\s*brain_model:\s*)[^\s#]+", lambda m: m.group(1) + name, text, count=1)
        if n:
            shutil.copy2(file, file.with_suffix(file.suffix + ".bak"))
            file.write_text(new_text, encoding="utf-8")
    cfg["ollama"]["brain_model"] = name
    return old
