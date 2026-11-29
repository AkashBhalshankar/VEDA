"""Windows Recycle Bin: send files there and restore them from it.

Restore reads the bin's own records: every deleted item has a `$I<id>` metadata file (original path, size,
deletion time) and a `$R<id>` content file in `<drive>:\\$Recycle.Bin\\<user SID>\\`. Restoring moves `$R` back to
the original path and removes `$I` - the same thing Explorer's "Restore" does.
"""

from __future__ import annotations

import os
import shutil
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_EPOCH_AS_FILETIME = 116444736000000000
_TOLERANCE_SEC = 5.0


class RestoreError(Exception):
    """A file could not be restored from the Recycle Bin."""


@dataclass
class BinEntry:
    """One item in the Recycle Bin."""

    info_file: Path
    data_file: Path
    original: str
    size: int
    deleted_at: float


def to_filetime(epoch: float) -> int:
    return int(epoch * 10_000_000) + _EPOCH_AS_FILETIME


def from_filetime(filetime: int) -> float:
    return (filetime - _EPOCH_AS_FILETIME) / 10_000_000


def build_info_record(original: str, size: int, deleted_at: float) -> bytes:
    """Bytes of a version-2 `$I` record (Windows 10+). Used by tests and fakes."""
    name = original + "\0"
    return struct.pack("<qqqi", 2, size, to_filetime(deleted_at), len(name)) + name.encode("utf-16-le")


def parse_info_record(data: bytes) -> tuple[str, int, float]:
    """Parse a `$I` record (version 1 or 2) into (original path, size, deletion time as epoch seconds)."""
    if len(data) < 24:
        raise ValueError("record too short")
    version, size, filetime = struct.unpack_from("<qqq", data, 0)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2:
        (count,) = struct.unpack_from("<i", data, 24)
        raw = data[28:28 + 2 * count]
    else:
        raise ValueError(f"unknown record version {version}")
    original = raw.decode("utf-16-le", errors="replace").split("\0", 1)[0]
    return original, size, from_filetime(filetime)


def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(path))


def _default_trash(path: str) -> None:
    from send2trash import send2trash  # imported lazily: only needed for real deletions

    send2trash(path)


def is_fixed_drive(path: str | os.PathLike) -> bool:
    """True if path is on a local fixed disk (removable/network drives may not have a Recycle Bin)."""
    if os.name != "nt":
        return True
    import psutil

    anchor = Path(os.path.abspath(path)).anchor.lower()
    for part in psutil.disk_partitions(all=False):
        if part.mountpoint.lower() == anchor:
            return "fixed" in part.opts.lower()
    return False


class RecycleBin:
    """Trash and restore. `bin_root` and `trash_fn` exist so tests can use a fake bin folder."""

    def __init__(self, bin_root: Path | None = None, trash_fn: Callable[[str], None] | None = None,
                 fixed_drive: Callable[[str], bool] = is_fixed_drive):
        self.bin_root = Path(bin_root) if bin_root else None
        self.trash_fn = trash_fn or _default_trash
        self.fixed_drive = fixed_drive

    def trash(self, path: str | os.PathLike) -> None:
        """Send one file to the Recycle Bin (never a permanent delete)."""
        self.trash_fn(str(path))

    def bin_dirs(self, original: str | os.PathLike) -> list[Path]:
        """Recycle Bin folders that can hold this file (the current user's folder on its drive)."""
        if self.bin_root:
            return [self.bin_root]
        root = Path(Path(os.path.abspath(original)).anchor) / "$Recycle.Bin"
        dirs = []
        try:
            for sub in root.iterdir():
                if sub.is_dir() and os.access(sub, os.R_OK):
                    dirs.append(sub)
        except OSError:
            pass
        return dirs

    def entries(self, original: str | os.PathLike) -> list[BinEntry]:
        """All readable bin entries on the drive of `original`."""
        found = []
        for folder in self.bin_dirs(original):
            try:
                info_files = list(folder.glob("$I*"))
            except OSError:
                continue
            for info in info_files:
                try:
                    path, size, deleted_at = parse_info_record(info.read_bytes())
                except (OSError, ValueError):
                    continue
                found.append(BinEntry(info, info.with_name("$R" + info.name[2:]), path, size, deleted_at))
        return found

    def find(self, original: str | os.PathLike, after: float) -> BinEntry | None:
        """Newest entry for `original` deleted at or after `after` (epoch seconds), if its data still exists."""
        target = _norm(original)
        matches = [e for e in self.entries(original)
                   if _norm(e.original) == target and e.deleted_at >= after - _TOLERANCE_SEC and e.data_file.exists()]
        return max(matches, key=lambda e: e.deleted_at, default=None)

    def restore(self, original: str | os.PathLike, after: float) -> None:
        """Move the file back to its original path. Raises RestoreError if not possible."""
        entry = self.find(original, after)
        if entry is None:
            raise RestoreError("not found in the Recycle Bin (emptied?)")
        target = Path(original)
        if target.exists():
            raise RestoreError("a file already exists at the original path")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(entry.data_file), str(target))
        try:
            entry.info_file.unlink()
        except OSError:
            pass  # stale metadata is harmless; Explorer cleans it up
