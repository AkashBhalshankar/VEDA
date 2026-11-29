"""Processes: list the heaviest and find by name or PID (killing goes through veda.safety)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import psutil


def _rows(ps: Any) -> list[dict]:
    rows = []
    for proc in ps.process_iter(["pid", "name", "memory_info"]):
        info = proc.info
        mem = info.get("memory_info")
        rows.append({"pid": info["pid"], "name": info.get("name") or "?", "memory": mem.rss if mem else 0,
                     "proc": proc})
    return rows


def top_processes(sort: str = "memory", limit: int = 10, ps: Any = psutil, sample_sec: float = 0.5,
                  sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Heaviest processes by 'memory' (bytes) or 'cpu' (percent over a short sample)."""
    rows = _rows(ps)
    if sort == "cpu":
        for r in rows:
            try:
                r["proc"].cpu_percent(None)  # first call primes the counter
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                r["skip"] = True
        sleep(sample_sec)
        for r in rows:
            try:
                r["cpu"] = 0.0 if r.get("skip") else r["proc"].cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                r["cpu"] = 0.0
        rows.sort(key=lambda r: r["cpu"], reverse=True)
    else:
        rows.sort(key=lambda r: r["memory"], reverse=True)
    rows = [r for r in rows if r["pid"] not in (0, 4)][:limit]
    return [{k: v for k, v in r.items() if k not in ("proc", "skip")} for r in rows]


def find_processes(query: str | int, ps: Any = psutil) -> list[dict]:
    """Processes matching a PID or a (partial, case-insensitive) name, biggest memory first."""
    rows = _rows(ps)
    text = str(query).strip().lower()
    if text.isdigit():
        hits = [r for r in rows if r["pid"] == int(text)]
    else:
        stem = text.removesuffix(".exe")
        exact = [r for r in rows if r["name"].lower().removesuffix(".exe") == stem]
        hits = exact or [r for r in rows if stem and stem in r["name"].lower()]
    hits.sort(key=lambda r: r["memory"], reverse=True)
    return [{k: v for k, v in r.items() if k != "proc"} for r in hits]
