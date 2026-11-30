"""Conversation history: what you and VEDA said, kept in your local database (never sent anywhere).

Ask "what was my last conversation?", "what did we talk about yesterday?" or "what did I say about the report?".
Say "forget our conversations" to wipe it. Turns that mention passwords or codes are never stored.
"""

from __future__ import annotations

import re
from contextlib import closing
from datetime import datetime, timedelta

from veda import db

SENSITIVE = re.compile(r"\b(password|passcode|passphrase|pin|otp|cvv|secret|api key|token)\b", re.I)
SKIP_INTENTS = {"history_recall", "history_clear", "confirm", "confirm_again", "cancel"}
GAP = timedelta(minutes=30)  # a pause longer than this starts a new conversation
STOP = {"the", "a", "an", "of", "to", "about", "we", "i", "you", "my", "our", "did", "say", "said", "talk", "talked",
        "what", "was", "were", "have", "has", "discuss", "discussed", "ask", "asked", "tell", "told", "me", "last",
        "conversation", "chat", "earlier", "yesterday", "today", "recent", "previous", "in", "on", "with", "and", "is"}


def _when(ts: str, now: datetime) -> str:
    t = datetime.fromisoformat(ts)
    clock = t.strftime("%I:%M %p").lstrip("0")
    if t.date() == now.date():
        return f"today at {clock}"
    if t.date() == (now - timedelta(days=1)).date():
        return f"yesterday at {clock}"
    return t.strftime("%d %B at ") + clock


class History:
    def __init__(self, cfg: dict, now=datetime.now):
        opts = cfg.get("history") or {}
        self.db = cfg["paths"]["db_file"]
        self.enabled = bool(opts.get("enabled", True))
        self.keep_days = int(opts.get("keep_days", 90))
        self.now = now
        self._since_prune = 0

    def add(self, user_text: str, reply: str, intent: str | None) -> None:
        if not self.enabled or not user_text.strip() or intent in SKIP_INTENTS or SENSITIVE.search(user_text):
            return
        with closing(db.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO conversation(ts, user_text, reply, intent) VALUES(?,?,?,?)",
                         (self.now().isoformat(timespec="seconds"), user_text.strip()[:500], (reply or "")[:700], intent))  # noqa: E501
            self._since_prune += 1
            if self._since_prune >= 50:
                self._since_prune = 0
                cutoff = (self.now() - timedelta(days=self.keep_days)).isoformat(timespec="seconds")
                conn.execute("DELETE FROM conversation WHERE ts < ?", (cutoff,))

    def recent(self, limit: int = 20) -> list[dict]:
        with closing(db.connect(self.db)) as conn:
            rows = conn.execute("SELECT id, ts, user_text, reply, intent FROM conversation ORDER BY id DESC LIMIT ?",
                                (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def count(self) -> int:
        with closing(db.connect(self.db)) as conn:
            return conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0]

    def clear(self) -> int:
        with closing(db.connect(self.db)) as conn, conn:
            n = conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0]
            conn.execute("DELETE FROM conversation")
        return n

    def _search(self, words: list[str], since: datetime | None, until: datetime | None) -> list[dict]:
        sql, args = "SELECT id, ts, user_text, reply, intent FROM conversation WHERE 1=1", []
        if since:
            sql += " AND ts >= ?"
            args.append(since.isoformat(timespec="seconds"))
        if until:
            sql += " AND ts < ?"
            args.append(until.isoformat(timespec="seconds"))
        for w in words:
            sql += " AND (LOWER(user_text) LIKE ? OR LOWER(reply) LIKE ?)"
            args += [f"%{w}%", f"%{w}%"]
        with closing(db.connect(self.db)) as conn:
            rows = conn.execute(sql + " ORDER BY id DESC LIMIT 40", args).fetchall()
        return [dict(r) for r in reversed(rows)]

    def conversations(self, rows: list[dict]) -> list[list[dict]]:
        """Group turns into conversations: a gap of more than 30 minutes starts a new one."""
        out: list[list[dict]] = []
        last = None
        for r in rows:
            t = datetime.fromisoformat(r["ts"])
            if last is None or t - last > GAP:
                out.append([])
            out[-1].append(r)
            last = t
        return out

    def recall(self, question: str) -> tuple[str, dict | None]:
        """Answer "what was my last conversation / what did we talk about [yesterday / about X]"."""
        if not self.enabled:
            return "Conversation history is switched off, so I don't keep our talks.", None
        now = self.now()
        low = (question or "").lower()
        since = until = None
        label = ""
        if "yesterday" in low:
            start = datetime.combine((now - timedelta(days=1)).date(), datetime.min.time())
            since, until, label = start, start + timedelta(days=1), " yesterday"
        elif re.search(r"\btoday\b|\bearlier\b", low):
            since, label = datetime.combine(now.date(), datetime.min.time()), " today"
        elif re.search(r"\blast week\b|\bthis week\b", low):
            since, label = now - timedelta(days=7), " this week"
        words = [w for w in re.findall(r"[a-z0-9']+", low.split(" about ", 1)[1] if " about " in low else "")
                 if w not in STOP and len(w) > 2]
        rows = self._search(words, since, until)
        if not rows:
            if words:
                return f"I don't remember talking about {' '.join(words)}{label}.", None
            return f"I don't have any conversation saved{label}.", None
        if words or since:
            chosen = rows[-8:]
            head = (f"About {' '.join(words)}: " if words else f"Here is what we talked about{label}. ")
        else:
            chosen = self.conversations(rows)[-1][-8:]
            head = "Our last conversation was " + _when(chosen[0]["ts"], now) + ". "
        first = chosen[0]
        text = f"{head}You said: {first['user_text']}. I said: {first['reply'].splitlines()[0][:160]}"
        if len(chosen) > 1:
            text += f" There were {len(chosen)} exchanges; the full list is on screen."
        items = [{"ts": r["ts"], "you": r["user_text"], "veda": r["reply"], "intent": r["intent"]} for r in chosen]
        return text, {"conversation": items, "screen": "activity"}

    def forget(self) -> tuple[str, dict | None]:
        n = self.clear()
        return (f"Done. I've forgotten {n} saved messages." if n else "There was nothing saved to forget."), {"cleared": n}  # noqa: E501
