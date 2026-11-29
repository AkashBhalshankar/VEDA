"""Protected paths and processes: things VEDA must never delete or kill."""

from __future__ import annotations

import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

# Folders whose whole subtree is off limits (resolved from env vars at runtime).
_SYSTEM_ENV_DIRS = ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")
# Profile folders that must never be removed themselves (their contents are allowed).
_PROFILE_FOLDERS = ("", "Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Favorites", "Contacts",
                    "Links", "Saved Games", "Searches", "OneDrive", "AppData", "AppData/Local", "AppData/LocalLow",
                    "AppData/Roaming")
# Profile subtrees that hold Windows/user state (credentials, Start menu, ...).
_PROFILE_SUBTREES = ("AppData/Roaming/Microsoft", "AppData/Local/Microsoft")
_ANY_DRIVE_DIRS = ("$recycle.bin", "system volume information", "recovery")

CRITICAL_PROCESSES = frozenset({
    "system", "system idle process", "registry", "memory compression", "smss.exe", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe", "dwm.exe", "fontdrvhost.exe",
    "explorer.exe", "spoolsv.exe", "msmpeng.exe", "securityhealthservice.exe", "sihost.exe", "ctfmon.exe",
    "audiodg.exe", "conhost.exe", "taskhostw.exe", "runtimebroker.exe", "memcompression", "secure system",
    "ollama.exe", "ollama app.exe", "llama-server.exe",  # VEDA's own brain
})


def _key(path: Path) -> tuple[str, ...]:
    """Case-insensitive comparison key for a path (Windows semantics)."""
    return tuple(part.lower() for part in Path(os.path.abspath(path)).parts)


def _within(child: tuple[str, ...], parent: tuple[str, ...]) -> bool:
    return len(child) >= len(parent) and child[: len(parent)] == parent


class PathGuard:
    """Decides whether a path may be modified. `check()` returns a reason string, or None if allowed."""

    def __init__(self, cfg: Mapping, env: Mapping[str, str] | None = None, home: Path | None = None):
        env = os.environ if env is None else env
        home = Path(home or Path.home())
        subtrees = [Path(env[name]) for name in _SYSTEM_ENV_DIRS if env.get(name)]
        subtrees += [home / sub for sub in _PROFILE_SUBTREES]
        paths = cfg.get("paths", {})
        subtrees += [Path(paths[k]) for k in ("data_dir", "log_dir") if paths.get(k)]
        self._subtrees = [(_key(p), f"protected folder {p}") for p in subtrees]
        self._user = [(_key(p), f"in your protected_paths ({p})") for p in cfg.get("protected_paths") or []]
        self._exact = {_key(home / sub) for sub in _PROFILE_FOLDERS}
        self._home = _key(home)
        # A .git at these folders (e.g. an accidental `git init` in the home folder) is not a project repo.
        ignore = cfg.get("safety", {}).get("ignore_git_at") or []
        self._git_ignored = {os.path.normcase(os.path.abspath(p)) for p in ignore}
        self._git_cache = lru_cache(maxsize=4096)(self._has_git_uncached)

    def check(self, path: str | os.PathLike) -> str | None:
        """Return why `path` is protected, or None when VEDA may touch it."""
        p = Path(os.path.abspath(path))
        key = _key(p)
        if len(key) <= 1:
            return "drive root"
        if len(key) == 2 and p.is_file():
            return "file in a drive root (system file)"
        if key in self._exact:
            return "user profile system folder"
        if key[:-1] == self._home and key[-1].startswith("ntuser"):
            return "user profile registry file"
        if any(part in _ANY_DRIVE_DIRS for part in key[1:2]):
            return "system folder"
        for parent, reason in self._user + self._subtrees:
            if _within(key, parent):
                return reason
        if self._in_git_repo(p):
            return "inside a git repository"
        return None

    def _in_git_repo(self, path: Path) -> bool:
        folder = path if path.is_dir() else path.parent
        return self._git_cache(str(folder))

    def _has_git_uncached(self, folder: str) -> bool:
        p = Path(folder)
        if p.parent == p:  # drive root: a .git here is never treated as a project repo
            return False
        if (p / ".git").exists() and os.path.normcase(str(p)) not in self._git_ignored:
            return True
        return self._git_cache(str(p.parent))


def process_denied(name: str, pid: int, cfg: Mapping) -> str | None:
    """Return why a process must not be killed, or None if it may be (after approval)."""
    extra = {n.lower() for n in cfg.get("safety", {}).get("protected_processes") or []}
    if pid in (0, 4):
        return "system process"
    if pid in (os.getpid(), os.getppid()):
        return "that is VEDA itself"
    if (name or "").lower() in CRITICAL_PROCESSES | extra:
        return f"{name} is system-critical"
    return None
