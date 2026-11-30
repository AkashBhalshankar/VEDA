"""Expenses and journal: record them from plain sentences, summarize them by day, week, month and category."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from veda.productivity.store import FMT, _Base

_I = re.IGNORECASE
CATEGORIES = {
    "food": ("lunch", "dinner", "breakfast", "snack", "snacks", "coffee", "tea", "restaurant", "pizza", "burger",
             "biryani", "food", "meal", "juice", "swiggy", "zomato", "canteen", "chai"),
    "groceries": ("grocery", "groceries", "vegetables", "fruits", "milk", "supermarket", "kirana"),
    "travel": ("uber", "ola", "cab", "taxi", "bus", "train", "metro", "auto", "fuel", "petrol", "diesel", "flight",
               "ticket", "parking", "toll"),
    "bills": ("rent", "electricity", "water", "internet", "wifi", "recharge", "bill", "phone", "mobile", "gas",
              "emi", "insurance"),
    "shopping": ("clothes", "shirt", "shoes", "amazon", "flipkart", "shopping", "gift", "bag", "watch"),
    "health": ("medicine", "doctor", "pharmacy", "hospital", "gym", "medical"),
    "learning": ("course", "book", "books", "udemy", "coursera", "exam", "fees", "tuition"),
    "entertainment": ("movie", "movies", "netflix", "spotify", "game", "games", "concert", "party", "subscription"),
}
_AMOUNT = re.compile(r"(?:rs\.?|inr|rupees?|₹|\$)?\s*(?P<n>\d[\d,]*(?:\.\d{1,2})?)\s*"
                     r"(?:rupees?|rs\.?|bucks|dollars?|inr)?", _I)
_LEAD = re.compile(r"^\W*(please\s+)?(i\s+)?(just\s+)?((add|log|record|note|enter)( an| a| the)? expense( of)?|"
                   r"spent|paid|bought|purchased|spend)\b\s*", _I)


def categorize(note: str) -> str:
    words = set(re.findall(r"[a-z]+", note.lower()))
    for category, keys in CATEGORIES.items():
        if words & set(keys):
            return category
    return "other"


def parse_expense(text: str) -> tuple[float, str, str] | None:
    """(amount, note, category) from 'spent 200 on lunch', 'add expense 500 for groceries', 'bought coffee for 150'."""
    body = re.sub(r"\b(today|yesterday)\b", " ", _LEAD.sub("", text.strip()), flags=_I)
    m = _AMOUNT.search(body)
    if not m:
        return None
    amount = float(m.group("n").replace(",", ""))
    if amount <= 0:
        return None
    rest = (body[:m.start()] + " " + body[m.end():]).strip()
    rest = re.sub(r"^\W*(on|for|at|to|of|in)\b\s*|\s*\b(for|on|at)\s*$", "", rest, flags=_I)
    rest = re.sub(r"\s+", " ", re.sub(r"\b(for|on|at)\b\s*$", "", rest.strip(" ,.;:-"), flags=_I)).strip(" ,.;:-")
    rest = re.sub(r"^(a|an|the)\s+", "", rest, flags=_I)
    note = rest or "expense"
    return amount, note, categorize(note)


def money(amount: float) -> str:
    return f"Rs {amount:,.0f}" if abs(amount - round(amount)) < 0.005 else f"Rs {amount:,.2f}"


def period(text: str, now: datetime) -> tuple[datetime | None, datetime | None, str]:
    """A date window from words: today / yesterday / this week / last week / this month / last month / all time."""
    low = text.lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if "yesterday" in low:
        return day - timedelta(days=1), day, "yesterday"
    if "today" in low:
        return day, day + timedelta(days=1), "today"
    if "last week" in low:
        start = day - timedelta(days=day.weekday() + 7)
        return start, start + timedelta(days=7), "last week"
    if "this week" in low or re.search(r"\bweek\b", low):
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=7), "this week"
    if "last month" in low:
        first = day.replace(day=1)
        return (first - timedelta(days=1)).replace(day=1), first, "last month"
    if "this month" in low or re.search(r"\bmonth\b", low):
        first = day.replace(day=1)
        nxt = (first + timedelta(days=32)).replace(day=1)
        return first, nxt, "this month"
    return None, None, "in total"


class Expenses(_Base):
    def add(self, amount: float, note: str, category: str, when: datetime | None = None) -> int:
        with self._conn() as conn, conn:
            return conn.execute("INSERT INTO expenses(ts, amount, category, note) VALUES(?,?,?,?)",
                                ((when or self.clock()).strftime(FMT), amount, category, note)).lastrowid

    def between(self, start: datetime | None, end: datetime | None, category: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM expenses WHERE 1=1", []
        if start:
            sql += " AND ts >= ?"
            args.append(start.strftime(FMT))
        if end:
            sql += " AND ts < ?"
            args.append(end.strftime(FMT))
        if category:
            sql += " AND (lower(category) = ? OR lower(note) LIKE ?)"
            args += [category.lower(), f"%{category.lower()}%"]
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY ts DESC, id DESC", args)]

    def delete(self, eid: int) -> dict | None:
        with self._conn() as conn, conn:
            row = conn.execute("SELECT * FROM expenses WHERE id = ?", (eid,)).fetchone()
            if row:
                conn.execute("DELETE FROM expenses WHERE id = ?", (eid,))
            return dict(row) if row else None


class Journal(_Base):
    def add(self, text: str) -> int:
        with self._conn() as conn, conn:
            return conn.execute("INSERT INTO journal(ts, text) VALUES(?,?)", (self._stamp(), text)).lastrowid

    def between(self, start: datetime | None, end: datetime | None, limit: int = 10) -> list[dict]:
        sql, args = "SELECT * FROM journal WHERE 1=1", []
        if start:
            sql += " AND ts >= ?"
            args.append(start.strftime(FMT))
        if end:
            sql += " AND ts < ?"
            args.append(end.strftime(FMT))
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY ts DESC, id DESC LIMIT ?", (*args, limit))]
