"""Incremental, read-only indexer: walks the configured folders and keeps the index in step with the files."""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from veda.rag.chunk import chunk_text
from veda.rag.embed import EmbedError
from veda.rag.extract import ALL_EXTS, Ocr, extract
from veda.rag.store import Store

log = logging.getLogger("veda.rag")

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "site-packages", "$recycle.bin",
             "system volume information", "appdata", "windows", "program files", "program files (x86)",
             "programdata", ".cache", ".npm", ".gradle", ".m2", ".tox", ".pytest_cache", "dist", "target", "htmlcov",
             "coverage", ".next", "bin", "obj"}  # build output: huge, repetitive and never what you are looking for
NOISE_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "gradlew.bat"}
SECRET_EXTS = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".kdb", ".ppk", ".gpg", ".asc", ".jks", ".keystore"}
SECRET_NAME = re.compile(r"(^|[._\- ])(env|secrets?|credentials?|passwords?|passwd|tokens?|private)([._\- ]|$)|"
                         r"^id_(rsa|dsa|ecdsa|ed25519)|^\.env", re.IGNORECASE)
FILE_ATTRIBUTE_HIDDEN = 0x2


def is_secret_name(name: str) -> bool:
    """Files that look like they hold credentials are never read into the index."""
    return Path(name).suffix.lower() in SECRET_EXTS or bool(SECRET_NAME.search(Path(name).stem + Path(name).suffix))


@dataclass
class Summary:
    new: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skipped: int = 0
    errors: int = 0
    seen: int = 0
    embedded: bool = True
    stopped: bool = False
    seconds: float = 0.0
    roots: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = [f"{self.new} new", f"{self.updated} updated", f"{self.removed} removed"]
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.errors:
            parts.append(f"{self.errors} unreadable")
        msg = f"Indexed {self.seen} files ({', '.join(parts)}) in {self.seconds:.0f}s."
        if not self.embedded:
            msg += " The embedding model was not reachable, so only keyword search works until the next run."
        if self.stopped:
            msg += " Stopped early; run it again to continue."
        return msg


class Indexer:
    def __init__(self, cfg: dict, store: Store, embedder, ocr: Ocr | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.cfg, self.opts, self.store, self.embedder = cfg, cfg["rag"], store, embedder
        self.ocr = ocr or Ocr()
        self.clock = clock
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.progress = {"running": False, "done": 0, "total": 0, "current": "", "summary": None, "error": ""}
        self._excluded = [os.path.normcase(str(p)) for p in (cfg["paths"]["data_dir"], cfg["paths"]["log_dir"],
                                                              cfg["paths"]["reports_dir"])]
        self._globs = [g.lower() for g in self.opts.get("exclude_names") or []]

    # ---- discovery --------------------------------------------------------------------------

    def roots(self) -> list[Path]:
        return [Path(r) for r in self.opts["roots"]]

    def _skip_dir(self, entry: os.DirEntry) -> bool:
        name = entry.name.lower()
        if name in SKIP_DIRS or name.startswith("."):
            return True
        return any(os.path.normcase(entry.path) == ex or os.path.normcase(entry.path).startswith(ex + os.sep)
                   for ex in self._excluded)

    def _skip_file(self, entry: os.DirEntry, st: os.stat_result) -> bool:
        name = entry.name
        if name.startswith(".") or Path(name).suffix.lower() not in ALL_EXTS:
            return True
        if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_HIDDEN:
            return True
        if is_secret_name(name) or name.lower() in NOISE_FILES or name.lower().endswith((".min.js", ".map")):
            return True
        return any(fnmatch.fnmatch(name.lower(), g) for g in self._globs)

    def walk(self, roots: list[Path]) -> Iterator[tuple[str, int, float]]:
        """(path, size, mtime) of every indexable file. Symlinks and junctions are not followed."""
        limit = int(self.opts.get("max_files", 100000))
        seen = 0
        for root in roots:
            stack = [str(root)]
            while stack:
                folder = stack.pop()
                try:
                    with os.scandir(folder) as it:
                        entries = list(it)
                except OSError:
                    continue
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0):
                                continue  # junction / mount point
                            if not self._skip_dir(entry):
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            if not self._skip_file(entry, st):
                                yield entry.path, st.st_size, st.st_mtime
                                seen += 1
                                if seen >= limit:
                                    return
                    except OSError:
                        continue

    # ---- indexing ---------------------------------------------------------------------------

    def run(self, roots: list[Path] | None = None, should_stop: Callable[[], bool] = lambda: False,
            max_seconds: float | None = None, force: bool = False) -> Summary:
        """Bring the index up to date with the files under `roots` (default: the configured ones)."""
        started = self.clock()
        roots = roots or self.roots()
        live = [r for r in roots if r.is_dir()]
        summary = Summary(roots=[str(r) for r in live])
        self._set(running=True, done=0, total=0, current="scanning", summary=None, error="")
        try:
            found = {p: (size, mtime) for p, size, mtime in self.walk(live)}
            summary.seen = len(found)
            known = self.store.known()
            todo = [p for p, (size, mtime) in found.items()
                    if force or p not in known or known[p][0] != mtime or known[p][1] != size]
            summary.unchanged = len(found) - len(todo)
            scanned = tuple(os.path.normcase(str(r)) + os.sep for r in live)
            gone = [p for p in known if p not in found and os.path.normcase(p).startswith(scanned)]
            summary.removed = self.store.remove(gone)  # only under roots that exist: an unplugged drive keeps its index
            self._set(total=len(todo))
            down = False
            for i, path in enumerate(todo, 1):
                if should_stop() or (max_seconds is not None and self.clock() - started > max_seconds):
                    summary.stopped = True
                    break
                self._set(done=i - 1, current=path)
                size, mtime = found[path]
                down = self._index_one(path, size, mtime, path in known, summary, down)
            summary.embedded = not down
            if not down and not summary.stopped:
                summary.embedded = self._embed_pending()
        except Exception as exc:  # never leave the status stuck on "running"
            log.exception("indexing failed")
            self._set(error=str(exc)[:200])
            raise
        finally:
            summary.seconds = self.clock() - started
            self._set(running=False, summary=asdict(summary), current="")
        log.info("index: %s", summary.text())
        return summary

    def _index_one(self, path: str, size: int, mtime: float, existed: bool, summary: Summary, down: bool) -> bool:
        """Index a single file. Returns True once the embedder is known to be down."""
        p = Path(path)
        out = extract(p, self.opts, self.ocr)
        if out.reason and not out.text:
            status = "error" if out.reason.startswith("unreadable") else "skipped"
            self.store.put_file(path, size, mtime, out.kind, status, out.reason)  # still findable by name
            summary.errors += status == "error"
            summary.skipped += status == "skipped"
            return down
        chunks = chunk_text(out.text, int(self.opts.get("chunk_chars", 900)), int(self.opts.get("chunk_overlap", 150)),
                            int(self.opts.get("max_chunks_per_file", 200)))
        vectors = None
        limit = int(self.opts.get("max_embed_chunks", 40))
        if chunks and not down:
            try:
                vectors = self.embedder.embed_documents([f"{p.stem}: {c}" for c in chunks[:limit]])
            except EmbedError as exc:
                log.warning("embedding unavailable: %s", exc)
                down = True
        self.store.put_file(path, size, mtime, out.kind, "ok", "", chunks, vectors, embed_limit=limit)
        summary.updated += existed
        summary.new += not existed
        return down

    def _embed_pending(self) -> bool:
        """Give vectors to chunks that were stored while the embedder was down. False if it is still down."""
        while True:
            batch = self.store.unembedded(128)
            if not batch:
                return True
            try:
                vectors = self.embedder.embed_documents([t for _, t in batch])
            except EmbedError:
                return False
            self.store.set_vectors([i for i, _ in batch], vectors)

    # ---- background run + status ------------------------------------------------------------

    def _set(self, **kw) -> None:
        with self._lock:
            self.progress.update(kw)

    def status(self) -> dict:
        with self._lock:
            return dict(self.progress)

    def start(self, roots: list[Path] | None = None, force: bool = False) -> bool:
        """Run in a background thread. False if a run is already going."""
        with self._lock:
            if self.progress["running"]:
                return False
            self.progress["running"] = True
        self._stop = threading.Event()

        def work() -> None:
            try:
                self.run(roots, should_stop=self._stop.is_set, force=force)
            except Exception:  # already logged and recorded in progress["error"]
                pass

        self._thread = threading.Thread(target=work, name="veda-indexer", daemon=True)
        self._thread.start()
        return True

    def last_text(self) -> str:
        """The finished run's one-line summary."""
        done = self.progress.get("summary")
        if not done:
            return "No index run has finished."
        return Summary(**{k: v for k, v in done.items()}).text()

    def stop(self) -> None:
        if getattr(self, "_stop", None):
            self._stop.set()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)
