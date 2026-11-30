"""The index: SQLite with FTS5 keyword search and float32 embedding blobs (cosine similarity via numpy)."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, name TEXT NOT NULL, ext TEXT, kind TEXT,
    size INTEGER, mtime REAL, indexed_at REAL, n_chunks INTEGER DEFAULT 0, status TEXT NOT NULL, reason TEXT);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL, text TEXT NOT NULL, vec BLOB);
CREATE INDEX IF NOT EXISTS idx_chunks_file ON chunks(file_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS names_fts USING fts5(tokens, tokenize='porter unicode61');
"""

_WORD = re.compile(r"[A-Za-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def name_tokens(path: str) -> str:
    """File and folder names as searchable words: 'Invoice_March-2024.pdf' -> 'Invoice March 2024 pdf'."""
    spaced = _CAMEL.sub(" ", path.replace("\\", " ").replace("/", " "))
    return " ".join(_WORD.findall(spaced))


def fts_query(words: Iterable[str]) -> str:
    """An FTS5 OR-query from plain words (quoted, so user text can never be FTS syntax)."""
    return " OR ".join('"%s"' % w.replace('"', "") for w in words if w)


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self._matrix: tuple[int, np.ndarray, np.ndarray] | None = None  # (version, chunk ids, vectors)
        self._version = 0

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # ---- writing ----------------------------------------------------------------------------

    def known(self) -> dict[str, tuple[float, int, str]]:
        """path -> (mtime, size, status) for every file seen so far."""
        with self.lock:
            return {r["path"]: (r["mtime"], r["size"], r["status"])
                    for r in self.conn.execute("SELECT path, mtime, size, status FROM files")}

    def put_file(self, path: str, size: int, mtime: float, kind: str, status: str, reason: str = "",
                 chunks: list[str] | None = None, vectors: np.ndarray | None = None,
                 embed_limit: int | None = None) -> None:
        """Insert or replace one file and its chunks in a single transaction.

        Chunks from index `embed_limit` on are keyword-searchable only (empty vector marker, never retried):
        embedding on a CPU is the slow part, so long documents get vectors for their opening passages only.
        """
        chunks = chunks or []
        p = Path(path)
        with self.lock, self.conn:
            self._delete(path)
            cur = self.conn.execute(
                "INSERT INTO files(path, name, ext, kind, size, mtime, indexed_at, n_chunks, status, reason) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (path, p.name, p.suffix.lower(), kind, size, mtime, time.time(), len(chunks), status, reason))
            file_id = cur.lastrowid
            self.conn.execute("INSERT INTO names_fts(rowid, tokens) VALUES(?, ?)", (file_id, name_tokens(path)))
            for i, text in enumerate(chunks):
                blob = vectors[i].astype(np.float32).tobytes() if vectors is not None and len(vectors) > i else None
                if embed_limit is not None and i >= embed_limit:
                    blob = b""
                c = self.conn.execute("INSERT INTO chunks(file_id, ord, text, vec) VALUES(?,?,?,?)",
                                      (file_id, i, text, blob))
                self.conn.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?, ?)", (c.lastrowid, text))
            self._version += 1

    def _delete(self, path: str) -> None:
        row = self.conn.execute("SELECT id FROM files WHERE path = ?", (path,)).fetchone()
        if not row:
            return
        fid = row["id"]
        self.conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id = ?)", (fid,))
        self.conn.execute("DELETE FROM names_fts WHERE rowid = ?", (fid,))
        self.conn.execute("DELETE FROM chunks WHERE file_id = ?", (fid,))  # explicit: do not rely on cascade
        self.conn.execute("DELETE FROM files WHERE id = ?", (fid,))

    def remove(self, paths: Iterable[str]) -> int:
        n = 0
        with self.lock, self.conn:
            for p in paths:
                self._delete(p)
                n += 1
            self._version += 1
        return n

    def unembedded(self, limit: int = 256) -> list[tuple[int, str]]:
        """Chunks stored without a vector (the embedder was down); they are retried on the next run."""
        with self.lock:
            return [(r["id"], r["text"]) for r in self.conn.execute(
                "SELECT c.id, c.text FROM chunks c JOIN files f ON f.id = c.file_id WHERE c.vec IS NULL "
                "AND f.status = 'ok' LIMIT ?", (limit,))]

    def set_vectors(self, ids: list[int], vectors: np.ndarray) -> None:
        with self.lock, self.conn:
            self.conn.executemany("UPDATE chunks SET vec = ? WHERE id = ?",
                                  [(v.astype(np.float32).tobytes(), i) for i, v in zip(ids, vectors, strict=True)])
            self._version += 1

    # ---- reading ----------------------------------------------------------------------------

    def stats(self) -> dict:
        with self.lock:
            q = self.conn.execute
            return {
                "files": q("SELECT COUNT(*) FROM files WHERE status = 'ok'").fetchone()[0],
                "skipped": q("SELECT COUNT(*) FROM files WHERE status = 'skipped'").fetchone()[0],
                "errors": q("SELECT COUNT(*) FROM files WHERE status = 'error'").fetchone()[0],
                "chunks": q("SELECT COUNT(*) FROM chunks").fetchone()[0],
                "unembedded": q("SELECT COUNT(*) FROM chunks WHERE vec IS NULL").fetchone()[0],
                "last_indexed": q("SELECT MAX(indexed_at) FROM files").fetchone()[0],
            }

    def keyword_chunks(self, query: str, limit: int) -> list[tuple[int, float]]:
        """(chunk id, bm25 rank) best first; bm25 is negative in SQLite, lower = better."""
        if not query:
            return []
        with self.lock:
            rows = self.conn.execute("SELECT rowid, bm25(chunks_fts) AS r FROM chunks_fts WHERE chunks_fts MATCH ? "
                                     "ORDER BY r LIMIT ?", (query, limit)).fetchall()
        return [(r["rowid"], r["r"]) for r in rows]

    def keyword_names(self, query: str, limit: int) -> list[tuple[int, float]]:
        if not query:
            return []
        with self.lock:
            rows = self.conn.execute("SELECT rowid, bm25(names_fts) AS r FROM names_fts WHERE names_fts MATCH ? "
                                     "ORDER BY r LIMIT ?", (query, limit)).fetchall()
        return [(r["rowid"], r["r"]) for r in rows]

    def vectors(self) -> tuple[np.ndarray, np.ndarray]:
        """(chunk ids, matrix) of every embedded chunk; cached until the index changes."""
        with self.lock:
            if self._matrix is None or self._matrix[0] != self._version:
                rows = self.conn.execute(
                    "SELECT id, vec FROM chunks WHERE vec IS NOT NULL AND length(vec) > 0").fetchall()
                ids = np.array([r["id"] for r in rows], dtype=np.int64)
                mat = (np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
                       if rows else np.zeros((0, 0), dtype=np.float32))
                self._matrix = (self._version, ids, mat)
            return self._matrix[1], self._matrix[2]

    def chunk_rows(self, ids: Iterable[int]) -> dict[int, sqlite3.Row]:
        ids = list(ids)
        if not ids:
            return {}
        with self.lock:
            marks = ",".join("?" * len(ids))
            rows = self.conn.execute(
                f"SELECT c.id, c.text, c.ord, f.id AS file_id, f.path, f.name, f.mtime, f.size, f.kind "  # noqa: S608
                f"FROM chunks c JOIN files f ON f.id = c.file_id WHERE c.id IN ({marks})", ids).fetchall()
        return {r["id"]: r for r in rows}

    def file_rows(self, ids: Iterable[int]) -> dict[int, sqlite3.Row]:
        ids = list(ids)
        if not ids:
            return {}
        with self.lock:
            marks = ",".join("?" * len(ids))
            rows = self.conn.execute(
                f"SELECT id AS file_id, path, name, mtime, size, kind FROM files WHERE id IN ({marks})",  # noqa: S608
                ids).fetchall()
        return {r["file_id"]: r for r in rows}
