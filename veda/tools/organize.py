"""Download organizer: plan which files in Downloads go into which folder (a dry run; moving is done by Safety)."""

from __future__ import annotations

import os
import time
from pathlib import Path

DEFAULT_FOLDERS: dict[str, list[str]] = {
    "Documents": [".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".xls", ".xlsx", ".csv", ".ppt", ".pptx"],
    "Images": [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".heic", ".tif", ".tiff", ".ico"],
    "Videos": [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"],
    "Music": [".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg"],
    "Archives": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"],
    "Installers": [".exe", ".msi", ".msix", ".appx", ".dmg", ".iso"],
    "Code": [".py", ".js", ".ts", ".java", ".json", ".ipynb", ".html", ".css", ".sql", ".yaml", ".yml"],
}
PARTIAL_DOWNLOADS = {".crdownload", ".part", ".tmp", ".download", ".partial", ".opdownload"}


def folder_for(ext: str, folders: dict[str, list[str]]) -> str | None:
    ext = ext.lower()
    for name, exts in folders.items():
        if ext in exts:
            return name
    return None


def unique_name(folder: Path, name: str, taken: set[str]) -> Path:
    """`name`, or `name (2)`, `name (3)`... when the name is already used (on disk or earlier in this plan)."""
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, n = folder / name, 2
    while candidate.exists() or os.path.normcase(str(candidate)) in taken:
        candidate = folder / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def plan_moves(root: Path, opts: dict, now: float | None = None) -> tuple[list[tuple[str, str]], int]:
    """(moves, left_alone): loose files in `root` (not sub-folders) that have settled, into type folders."""
    now = time.time() if now is None else now
    folders = {k: [e.lower() for e in v] for k, v in (opts.get("folders") or DEFAULT_FOLDERS).items()}
    min_age = float(opts.get("min_age_hours", 2)) * 3600
    moves: list[tuple[str, str]] = []
    left = 0
    taken: set[str] = set()
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
    except OSError:
        return [], 0
    for e in entries:
        try:
            if e.is_symlink() or not e.is_file(follow_symlinks=False):
                continue
            ext = Path(e.name).suffix.lower()
            category = folder_for(ext, folders)
            st = e.stat()
        except OSError:
            continue
        hidden_or_lock = e.name.startswith((".", "~"))  # "~$report.docx" is an Office lock file
        if category is None or ext in PARTIAL_DOWNLOADS or hidden_or_lock or now - st.st_mtime < min_age:
            left += 1
            continue
        dest = unique_name(root / category, e.name, taken)
        taken.add(os.path.normcase(str(dest)))
        moves.append((e.path, str(dest)))
    return moves, left
