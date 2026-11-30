"""Clipboard history: remembers text you copied (locally, for a few days) so "what did I copy?" works."""

from __future__ import annotations

import ctypes
import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from veda.productivity.store import FMT, _Base

log = logging.getLogger("veda.clipboard")
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
EXCLUDE_FORMAT = "ExcludeClipboardContentFromMonitorProcessing"  # password managers set this on what they copy


class WinClipboard:
    """The Windows clipboard through ctypes (no extra package)."""

    def __init__(self) -> None:
        self.user32, self.kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self.user32.GetClipboardData.restype = ctypes.c_void_p
        self.user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        self.user32.SetClipboardData.restype = ctypes.c_void_p
        self.kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        self.kernel32.GlobalLock.restype = ctypes.c_void_p
        self.kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        self.kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        self.kernel32.GlobalAlloc.restype = ctypes.c_void_p
        self._exclude = self.user32.RegisterClipboardFormatW(EXCLUDE_FORMAT)

    def sequence(self) -> int:
        return int(self.user32.GetClipboardSequenceNumber())

    def excluded(self) -> bool:
        return bool(self.user32.IsClipboardFormatAvailable(self._exclude))

    def _open(self) -> bool:
        for _ in range(8):  # another program may hold the clipboard for a moment
            if self.user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def get_text(self) -> str | None:
        if not self.user32.IsClipboardFormatAvailable(CF_UNICODETEXT) or not self._open():
            return None
        try:
            handle = self.user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            pointer = self.kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                self.kernel32.GlobalUnlock(handle)
        finally:
            self.user32.CloseClipboard()

    def set_text(self, text: str) -> bool:
        data = (text + "\0").encode("utf-16-le")
        if not self._open():
            return False
        try:
            self.user32.EmptyClipboard()
            handle = self.kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            pointer = self.kernel32.GlobalLock(handle)
            ctypes.memmove(pointer, data, len(data))
            self.kernel32.GlobalUnlock(handle)
            return bool(self.user32.SetClipboardData(CF_UNICODETEXT, handle))
        finally:
            self.user32.CloseClipboard()


def looks_like_secret(text: str) -> bool:
    """One long token mixing letters, digits and symbols: an API key or a password, not something to remember."""
    t = text.strip()
    if len(t) < 12 or re.search(r"\s", t) or t.startswith(("http://", "https://", "www.")) or "/" in t or "\\" in t:
        return False
    parts = [p for p in re.split(r"[_.\-]", t) if p]
    if len(parts) >= 2 and all(p.isalpha() or p.isdigit() for p in parts):
        return False  # invoice_march_2024.pdf: words and numbers joined by separators, a file name, not a password
    classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    return classes >= 3 or (len(t) >= 24 and classes >= 2 and bool(re.search(r"\d", t)))


class ClipboardHistory(_Base):
    def __init__(self, path: str | Path, opts: dict, clock: Callable[[], datetime] | None = None):
        super().__init__(path, **({"clock": clock} if clock else {}))
        self.opts = opts

    def add(self, text: str) -> bool:
        text = text.strip()
        if not text or len(text) > int(self.opts.get("max_chars", 4000)):
            return False
        if self.opts.get("skip_secrets", True) and looks_like_secret(text):
            return False
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._conn() as conn, conn:
            last = conn.execute("SELECT sha FROM clipboard ORDER BY id DESC LIMIT 1").fetchone()
            if last and last["sha"] == sha:
                return False
            conn.execute("DELETE FROM clipboard WHERE sha = ?", (sha,))  # copying it again moves it to the top
            conn.execute("INSERT INTO clipboard(ts, text, sha) VALUES(?,?,?)", (self._stamp(), text, sha))
        self.purge()
        return True

    def recent(self, limit: int = 10, query: str = "") -> list[dict]:
        terms = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        sql, args = "SELECT * FROM clipboard", []
        if terms:
            sql += " WHERE " + " AND ".join("lower(text) LIKE ?" for _ in terms)
            args = [f"%{t}%" for t in terms]
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]

    def purge(self) -> None:
        cutoff = (self.clock() - timedelta(days=float(self.opts.get("keep_days", 7)))).strftime(FMT)
        with self._conn() as conn, conn:
            conn.execute("DELETE FROM clipboard WHERE ts < ?", (cutoff,))
            conn.execute("DELETE FROM clipboard WHERE id NOT IN (SELECT id FROM clipboard ORDER BY id DESC LIMIT ?)",
                         (int(self.opts.get("max_items", 200)),))

    def clear(self) -> int:
        with self._conn() as conn, conn:
            return conn.execute("DELETE FROM clipboard").rowcount

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM clipboard").fetchone()[0]


class ClipboardMonitor:
    """Watches the clipboard's change counter (cheap) and records new text."""

    def __init__(self, history: ClipboardHistory, backend: Any, interval: float = 1.0):
        self.history, self.backend, self.interval = history, backend, interval
        self.paused = False
        self._last = backend.sequence()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> bool:
        """True if something new was recorded."""
        seq = self.backend.sequence()
        if seq == self._last:
            return False
        if self.paused or self.backend.excluded():
            self._last = seq
            return False
        text = self.backend.get_text()  # if this raises, _last stays and the next tick tries again
        self._last = seq
        return bool(text) and self.history.add(text)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="veda-clipboard", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:  # a locked clipboard must not end the watcher
                log.exception("clipboard tick failed")

    def stop(self) -> None:
        self._stop.set()
