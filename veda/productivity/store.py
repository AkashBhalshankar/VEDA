"""Reminders, notes and to-dos in the SQLite database (tables from the Phase 0 schema)."""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from veda import db
from veda.productivity.timeparse import next_repeat

FMT = "%Y-%m-%d %H:%M:%S"


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


class _Base:
    def __init__(self, path: str | Path, clock: Callable[[], datetime] = _now):
        self.path, self.clock = Path(path), clock
        db.init_db(self.path)

    def _conn(self):
        return closing(db.connect(self.path))

    def _stamp(self) -> str:
        return self.clock().strftime(FMT)


class Reminders(_Base):
    def add(self, text: str, at: datetime, repeat: str | None = None) -> int:
        with self._conn() as conn, conn:
            cur = conn.execute("INSERT INTO reminders(ts, text, remind_at, done, repeat) VALUES(?,?,?,0,?)",
                               (self._stamp(), text, at.strftime(FMT), repeat))
            return cur.lastrowid

    def upcoming(self, limit: int = 20) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM reminders WHERE done = 0 ORDER BY remind_at LIMIT ?", (limit,))
            return [dict(r, at=datetime.strptime(r["remind_at"], FMT)) for r in rows]

    def get(self, rid: int) -> dict | None:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM reminders WHERE id = ?", (rid,)).fetchone()
            return dict(r, at=datetime.strptime(r["remind_at"], FMT)) if r else None

    def cancel(self, rid: int) -> bool:
        with self._conn() as conn, conn:
            return conn.execute("UPDATE reminders SET done = 1 WHERE id = ? AND done = 0", (rid,)).rowcount > 0

    def cancel_matching(self, words: str) -> list[dict]:
        """Cancel open reminders whose text contains all the given words."""
        terms = [w for w in re.findall(r"\w+", words.lower()) if len(w) > 2]
        hits = [r for r in self.upcoming(200) if terms and all(t in r["text"].lower() for t in terms)]
        for r in hits:
            self.cancel(r["id"])
        return hits

    def due(self) -> list[dict]:
        """Reminders whose time has come; one-off ones are closed, repeating ones move to their next time."""
        now = self.clock()
        out = []
        with self._conn() as conn, conn:
            rows = conn.execute("SELECT * FROM reminders WHERE done = 0 AND remind_at <= ? ORDER BY remind_at",
                                (now.strftime(FMT),)).fetchall()
            for r in rows:
                at = datetime.strptime(r["remind_at"], FMT)
                if r["repeat"]:
                    nxt = next_repeat(at, r["repeat"])
                    while nxt <= now:  # the app was off for a while: skip the missed ones
                        nxt = next_repeat(nxt, r["repeat"])
                    conn.execute("UPDATE reminders SET remind_at = ? WHERE id = ?", (nxt.strftime(FMT), r["id"]))
                else:
                    conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (r["id"],))
                out.append(dict(r, at=at, late=(now - at) > timedelta(minutes=10)))
        return out

    def snooze(self, rid: int, minutes: int = 10) -> datetime | None:
        at = self.clock() + timedelta(minutes=minutes)
        with self._conn() as conn, conn:
            n = conn.execute("UPDATE reminders SET remind_at = ?, done = 0 WHERE id = ?",
                             (at.strftime(FMT), rid)).rowcount
        return at if n else None


class Notes(_Base):
    def add(self, text: str) -> int:
        tags = " ".join(sorted(set(re.findall(r"#(\w+)", text))))
        with self._conn() as conn, conn:
            return conn.execute("INSERT INTO notes(ts, text, tags) VALUES(?,?,?)",
                                (self._stamp(), text, tags)).lastrowid

    def find(self, query: str = "", limit: int = 10) -> list[dict]:
        """Newest first; every word of the query must appear in the note (or its tags)."""
        terms = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        sql, args = "SELECT * FROM notes", []
        if terms:
            sql += " WHERE " + " AND ".join("(lower(text) LIKE ? OR lower(tags) LIKE ?)" for _ in terms)
            for t in terms:
                args += [f"%{t}%", f"%{t}%"]
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]

    def delete(self, nid: int) -> bool:
        with self._conn() as conn, conn:
            return conn.execute("DELETE FROM notes WHERE id = ?", (nid,)).rowcount > 0

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]


class Todos(_Base):
    def add(self, text: str, due: datetime | None = None) -> int:
        with self._conn() as conn, conn:
            return conn.execute("INSERT INTO todos(ts, text, due, done) VALUES(?,?,?,0)",
                                (self._stamp(), text, due.strftime(FMT) if due else None)).lastrowid

    def open(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM todos WHERE done = 0 ORDER BY (due IS NULL), due, id").fetchall()
            return [dict(r) for r in rows]

    def done_today(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM todos WHERE done = 1 AND date(ts) = date(?)",
                                (self._stamp(),)).fetchone()[0]

    def complete(self, tid: int) -> dict | None:
        with self._conn() as conn, conn:
            row = conn.execute("SELECT * FROM todos WHERE id = ? AND done = 0", (tid,)).fetchone()
            if row:
                conn.execute("UPDATE todos SET done = 1 WHERE id = ?", (tid,))
            return dict(row) if row else None

    def match(self, words: str) -> list[dict]:
        """Open to-dos containing all the (longer than 2 letters) words."""
        terms = [w for w in re.findall(r"\w+", words.lower()) if len(w) > 2]
        return [t for t in self.open() if terms and all(w in t["text"].lower() for w in terms)]

    def delete(self, tid: int) -> bool:
        with self._conn() as conn, conn:
            return conn.execute("DELETE FROM todos WHERE id = ?", (tid,)).rowcount > 0

    def clear_done(self) -> int:
        with self._conn() as conn, conn:
            return conn.execute("DELETE FROM todos WHERE done = 1").rowcount
