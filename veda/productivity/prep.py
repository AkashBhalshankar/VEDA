"""Preparation tracker: goals (an exam, an interview), their topics, study time, streaks and what to study next."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from veda.productivity.store import FMT, _Base
from veda.productivity.timeparse import parse_when

_I = re.IGNORECASE
STATUS_WORDS = {"done": "done", "learned": "done", "learnt": "done", "mastered": "done", "finished": "done",
                "complete": "done", "completed": "done", "learning": "learning", "started": "learning",
                "revising": "learning", "todo": "todo", "reset": "todo"}


def _terms(text: str) -> list[str]:
    stop = {"the", "and", "for", "prep", "preparation", "goal", "plan", "topic", "topics", "my", "to", "of", "in"}
    return [w for w in re.findall(r"[a-z0-9+#.]+", text.lower()) if len(w) > 1 and w not in stop]


def parse_minutes(text: str) -> int | None:
    """'45 minutes', '2 hours', 'an hour', 'half an hour', '1.5 hours', '1 hour 30 minutes'."""
    low = text.lower()
    if re.search(r"\bhalf an? hour\b", low):
        return 30
    total, found = 0.0, False
    for m in re.finditer(r"(\d+(?:\.\d+)?|an?|one|two|three|four|five)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", low):
        n = m.group(1)
        value = float(n) if n[0].isdigit() else {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
                                                  "five": 5}[n]
        total += value * (60 if m.group(2).startswith("h") else 1)
        found = True
    return int(round(total)) if found and total > 0 else None


def hours_text(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


class Prep(_Base):
    # ---- goals and topics -------------------------------------------------------------------

    def add_goal(self, name: str, due: datetime | None = None) -> tuple[int, bool]:
        """Returns (id, created). An existing goal with the same name only gets its date updated."""
        with self._conn() as conn, conn:
            row = conn.execute("SELECT id FROM prep_goals WHERE lower(name) = lower(?)", (name,)).fetchone()
            if row:
                if due:
                    conn.execute("UPDATE prep_goals SET due = ? WHERE id = ?", (due.strftime(FMT), row["id"]))
                return row["id"], False
            cur = conn.execute("INSERT INTO prep_goals(name, due, created) VALUES(?,?,?)",
                               (name, due.strftime(FMT) if due else None, self._stamp()))
            return cur.lastrowid, True

    def goals(self) -> list[dict]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM prep_goals ORDER BY (due IS NULL), due, id")]

    def find_goal(self, text: str | None) -> dict | None:
        """The goal named in `text` (any shared word), else the only goal, else None."""
        goals = self.goals()
        terms = set(_terms(text or ""))
        if terms:
            scored = sorted(((len(terms & set(_terms(g["name"]))), g) for g in goals), key=lambda p: -p[0])
            if scored and scored[0][0] > 0:
                return scored[0][1]
        return goals[0] if len(goals) == 1 and not terms else None

    def add_topics(self, goal_id: int, names: list[str]) -> tuple[int, int]:
        added = skipped = 0
        with self._conn() as conn, conn:
            for n in names:
                row = conn.execute("SELECT id FROM prep_topics WHERE goal_id = ? AND lower(name) = lower(?)",
                                   (goal_id, n)).fetchone()
                if row:
                    skipped += 1
                    continue
                conn.execute("INSERT INTO prep_topics(goal_id, name) VALUES(?,?)", (goal_id, n))
                added += 1
        return added, skipped

    def topics(self, goal_id: int | None = None) -> list[dict]:
        sql = ("SELECT t.*, g.name AS goal FROM prep_topics t JOIN prep_goals g ON g.id = t.goal_id")
        args: tuple = ()
        if goal_id is not None:
            sql, args = sql + " WHERE t.goal_id = ?", (goal_id,)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY t.id", args)]

    def match_topic(self, text: str, goal_id: int | None = None) -> dict | None:
        """The best topic for some words: most shared words wins; ties between topics return None."""
        terms = set(_terms(text))
        if not terms:
            return None
        scored = sorted(((len(terms & set(_terms(t["name"]))), t) for t in self.topics(goal_id)),
                        key=lambda p: -p[0])
        if not scored or scored[0][0] == 0:
            return None
        if len(scored) > 1 and scored[1][0] == scored[0][0] and scored[1][1]["name"] != scored[0][1]["name"]:
            return None
        return scored[0][1]

    def set_status(self, topic_id: int, status: str, revised: bool = False) -> None:
        with self._conn() as conn, conn:
            conn.execute("UPDATE prep_topics SET status = ?, revisions = revisions + ?, last_studied = ? WHERE id = ?",
                         (status, 1 if revised else 0, self._stamp(), topic_id))

    # ---- study log --------------------------------------------------------------------------

    def log(self, minutes: int, goal_id: int | None, topic_id: int | None, note: str = "") -> None:
        with self._conn() as conn, conn:
            conn.execute("INSERT INTO prep_log(ts, goal_id, topic_id, minutes, note) VALUES(?,?,?,?,?)",
                         (self._stamp(), goal_id, topic_id, minutes, note))
            if topic_id:
                conn.execute("UPDATE prep_topics SET last_studied = ?, status = CASE WHEN status = 'todo' "
                             "THEN 'learning' ELSE status END WHERE id = ?", (self._stamp(), topic_id))

    def minutes_since(self, since: datetime, goal_id: int | None = None) -> int:
        sql, args = "SELECT COALESCE(SUM(minutes), 0) FROM prep_log WHERE ts >= ?", [since.strftime(FMT)]
        if goal_id is not None:
            sql += " AND goal_id = ?"
            args.append(goal_id)
        with self._conn() as conn:
            return int(conn.execute(sql, args).fetchone()[0])

    def streak(self) -> int:
        """Consecutive days (ending today or yesterday) with some study time logged."""
        with self._conn() as conn:
            days = {r[0] for r in conn.execute("SELECT DISTINCT date(ts) FROM prep_log WHERE minutes > 0")}
        day = self.clock().date()
        if day.isoformat() not in days:
            day -= timedelta(days=1)
        n = 0
        while day.isoformat() in days:
            n += 1
            day -= timedelta(days=1)
        return n

    # ---- reports ----------------------------------------------------------------------------

    def progress(self, goal: dict) -> dict:
        topics = self.topics(goal["id"])
        done = sum(t["status"] == "done" for t in topics)
        now = self.clock()
        week = self.minutes_since(now.replace(hour=0, minute=0, second=0) - timedelta(days=now.weekday()), goal["id"])
        left = None
        if goal["due"]:
            left = (datetime.strptime(goal["due"], FMT).date() - now.date()).days
        return {"goal": goal, "topics": len(topics), "done": done, "percent": round(100 * done / len(topics))
                if topics else 0, "days_left": left, "week_minutes": week}

    def suggest(self, goal_id: int | None = None, count: int = 3) -> list[dict]:
        """What to study next: topics already in progress first, then the ones not touched for longest."""
        open_topics = [t for t in self.topics(goal_id) if t["status"] != "done"]
        order = {"learning": 0, "todo": 1}
        return sorted(open_topics, key=lambda t: (order.get(t["status"], 2), t["last_studied"] or "", t["id"]))[:count]


def parse_goal_text(text: str, now: datetime) -> tuple[str, datetime | None]:
    """'start preparing for the GATE exam by 15 March' -> ('GATE exam', 15 March)."""
    lead = (r"^\W*(please\s+)?(i\s+)?(want to\s+|need to\s+)?(start|create|set up|begin|make|add)?\s*(a |an |new )*"
            r"(preparation|preparing|prepare|prep)?\b\s*(goal|plan|tracker)?\s*(for|of)?\s*|"
            r"^\W*(i'?m|i am)?\s*(preparing|prepare)\b\s*(for)?\s*")
    body = re.sub(lead, "", text.strip(), flags=_I)
    when = parse_when(body, now)
    name = re.sub(r"\b(by|before|until|on|due|deadline)\b\s*$", "", when.rest if when.at else body, flags=_I)
    name = re.sub(r"\b(preparation|prep)\b\s*$", "", name.strip(" ,.;:-"), flags=_I)
    name = re.sub(r"\s+", " ", name).strip(" ,.;:-")
    name = re.sub(r"^(the|my|a)\s+", "", name, flags=_I)
    return name, when.at
