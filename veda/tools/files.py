"""Read-only file finders: disk usage, largest files, junk, duplicates, old files.

Nothing here deletes anything; cleanup goes through `veda.safety`.
"""

from __future__ import annotations

import hashlib
import heapq
import os
import shutil
import time
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIR_NAMES = {"$recycle.bin", "system volume information"}
INSTALLER_EXTS = {".exe", ".msi", ".msix", ".msixbundle", ".appx"}
_CHUNK = 1024 * 1024


@dataclass
class ScanStats:
    """How much a scan covered."""

    scanned: int = 0
    errors: int = 0
    truncated: bool = False


@dataclass
class Entry:
    """A file found by a scan. `top` is the first folder below the scan root ('' for files in the root)."""

    path: str
    size: int
    mtime: float
    top: str = ""


@dataclass
class _Walk:
    root: Path
    max_files: int | None = None
    stats: ScanStats = field(default_factory=ScanStats)

    def __iter__(self) -> Iterator[Entry]:
        stack: list[tuple[str, str]] = [(str(self.root), "")]
        while stack:
            folder, top = stack.pop()
            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                self.stats.errors += 1
                continue
            for entry in entries:
                try:
                    if entry.is_symlink() or _is_junction(entry):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in SKIP_DIR_NAMES:
                            stack.append((entry.path, top or entry.name))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    self.stats.errors += 1
                    continue
                if self.max_files is not None and self.stats.scanned >= self.max_files:
                    self.stats.truncated = True
                    return
                self.stats.scanned += 1
                yield Entry(entry.path, st.st_size, st.st_mtime, top)


def _is_junction(entry: os.DirEntry) -> bool:
    is_junction = getattr(entry, "is_junction", None)  # Python 3.12+
    return bool(is_junction and is_junction())


def walk(root: str | os.PathLike, max_files: int | None = None) -> _Walk:
    """Iterate files under root (no symlinks/junctions, unreadable folders skipped). Check `.stats` afterwards."""
    return _Walk(Path(root), max_files)


def _stats_dict(stats: ScanStats) -> dict:
    return {"scanned": stats.scanned, "errors": stats.errors, "truncated": stats.truncated}


# ---- disk usage --------------------------------------------------------------------------------

def disk_summary(root: str | os.PathLike, top_n: int = 10, max_files: int | None = None) -> dict:
    """What's eating the disk: drive usage, biggest top-level folders and biggest files under root (one pass)."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"folder not found: {root}")
    w = walk(root, max_files)
    folders: dict[str, int] = defaultdict(int)
    biggest: list[tuple[int, str]] = []
    for e in w:
        folders[e.top or "(files in this folder)"] += e.size
        if len(biggest) < top_n:
            heapq.heappush(biggest, (e.size, e.path))
        elif e.size > biggest[0][0]:
            heapq.heapreplace(biggest, (e.size, e.path))
    total, used, free = shutil.disk_usage(root)
    top_folders = sorted(folders.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    return {
        "root": str(root),
        "drive": {"total": total, "used": used, "free": free},
        "folders": [{"path": str(root / name) if not name.startswith("(") else str(root), "name": name, "size": size}
                    for name, size in top_folders],
        "files": [{"path": p, "size": s} for s, p in sorted(biggest, reverse=True)],
        "total_size": sum(folders.values()),
        **_stats_dict(w.stats),
    }


def largest_files(root: str | os.PathLike, top_n: int = 10, max_files: int | None = None) -> dict:
    """The biggest files under root, largest first."""
    summary = disk_summary(root, top_n, max_files)
    return {"root": summary["root"], "files": summary["files"], "scanned": summary["scanned"],
            "truncated": summary["truncated"]}


# ---- junk --------------------------------------------------------------------------------------

def junk_sources(cfg: Mapping, env: Mapping[str, str] | None = None) -> list[tuple[str, Path]]:
    """(category, folder) pairs searched for junk."""
    env = os.environ if env is None else env
    junk = cfg["junk"]
    temps = list(junk.get("temp_dirs") or [])
    if not temps and env.get("TEMP"):
        temps = [Path(env["TEMP"])]
    sources = [("temp", Path(t)) for t in temps]
    if env.get("LOCALAPPDATA"):
        sources.append(("crash dumps", Path(env["LOCALAPPDATA"]) / "CrashDumps"))
    sources += [("extra", Path(d)) for d in junk.get("extra_dirs") or []]
    return sources


def find_junk(cfg: Mapping, env: Mapping[str, str] | None = None, now: float | None = None,
              max_files: int | None = None) -> dict:
    """Temp files, crash dumps, extra junk folders and old installers in Downloads."""
    now = time.time() if now is None else now
    junk = cfg["junk"]
    min_age = float(junk.get("min_age_hours", 24)) * 3600
    files: list[dict] = []
    stats = ScanStats()
    for category, folder in junk_sources(cfg, env):
        if not folder.is_dir():
            continue
        w = walk(folder, max_files)
        for e in w:
            if category == "crash dumps" or now - e.mtime >= min_age:
                files.append({"path": e.path, "size": e.size, "category": category})
        stats.scanned += w.stats.scanned
        stats.errors += w.stats.errors
        stats.truncated |= w.stats.truncated

    downloads = Path(junk["downloads_dir"])
    installer_age = float(junk.get("installer_age_days", 30)) * 86400
    if downloads.is_dir():
        try:
            for entry in os.scandir(downloads):
                if not entry.is_file(follow_symlinks=False) or Path(entry.name).suffix.lower() not in INSTALLER_EXTS:
                    continue
                st = entry.stat(follow_symlinks=False)
                stats.scanned += 1
                if now - st.st_mtime >= installer_age:
                    files.append({"path": entry.path, "size": st.st_size, "category": "old installers"})
        except OSError:
            stats.errors += 1

    by_cat: dict[str, dict] = {}
    for f in files:
        c = by_cat.setdefault(f["category"], {"count": 0, "size": 0})
        c["count"] += 1
        c["size"] += f["size"]
    files.sort(key=lambda f: f["size"], reverse=True)
    return {"files": files, "total_size": sum(f["size"] for f in files), "by_category": by_cat,
            **_stats_dict(stats)}


# ---- duplicates --------------------------------------------------------------------------------

def _digest(path: str, limit: int | None = None) -> str | None:
    """SHA-256 of the first `limit` bytes (or the whole file)."""
    h = hashlib.sha256()
    remaining = limit
    try:
        with open(path, "rb") as fh:
            while remaining is None or remaining > 0:
                chunk = fh.read(_CHUNK if remaining is None else min(_CHUNK, remaining))
                if not chunk:
                    break
                h.update(chunk)
                if remaining is not None:
                    remaining -= len(chunk)
    except OSError:
        return None
    return h.hexdigest()


def find_duplicates(root: str | os.PathLike, min_size: int = 1, max_files: int | None = None) -> dict:
    """Groups of identical files: same size, then same first 64 KB, then same full hash."""
    w = walk(root, max_files)
    by_size: dict[int, list[str]] = defaultdict(list)
    for e in w:
        if e.size >= max(min_size, 1):
            by_size[e.size].append(e.path)
    groups = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        for candidates in _split_by(paths, lambda p: _digest(p, 64 * 1024)):
            for same in _split_by(candidates, _digest) if size > 64 * 1024 else [candidates]:
                groups.append({"size": size, "paths": sorted(same), "wasted": size * (len(same) - 1)})
    groups.sort(key=lambda g: g["wasted"], reverse=True)
    return {"root": str(root), "groups": groups, "wasted": sum(g["wasted"] for g in groups), **_stats_dict(w.stats)}


def _split_by(paths: list[str], key) -> list[list[str]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    for p in paths:
        k = key(p)
        if k is not None:
            buckets[k].append(p)
    return [b for b in buckets.values() if len(b) > 1]


# ---- old files ---------------------------------------------------------------------------------

def find_old_files(root: str | os.PathLike, days: float = 365, min_size: int = 0, max_files: int | None = None,
                   now: float | None = None, limit: int = 200) -> dict:
    """Files not modified for `days` days and at least `min_size` bytes, largest first."""
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    w = walk(root, max_files)
    old = [{"path": e.path, "size": e.size, "age_days": int((now - e.mtime) // 86400)}
           for e in w if e.mtime < cutoff and e.size >= min_size]
    old.sort(key=lambda f: f["size"], reverse=True)
    return {"root": str(root), "files": old[:limit], "count": len(old), "total_size": sum(f["size"] for f in old),
            "days": days, **_stats_dict(w.stats)}
