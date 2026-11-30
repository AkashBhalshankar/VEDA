"""Words for expenses, the journal and the preparation tracker (mixed into `Productivity`)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from veda.productivity.ledger import CATEGORIES, money, parse_expense, period
from veda.productivity.prep import STATUS_WORDS, hours_text, parse_goal_text, parse_minutes
from veda.productivity.store import FMT

_I = re.IGNORECASE
_JOURNAL_PREFIX = re.compile(r"^\W*(please\s+)?((write|add|put|save|make)\b.*?\b(in|to|into|for)\s+(my\s+|the\s+)?"
                             r"(journal|diary)\s*(that|:)?|journal( entry)?|dear diary|new journal entry)\b[\s:,-]*",
                             _I)


def _day(ts: str) -> str:
    return datetime.strptime(ts, FMT).strftime("%a %d %b")


class MoreActions:
    """Needs `self.expenses`, `self.journal`, `self.prep`, `self.now` from the host class."""

    expenses: Any
    journal: Any
    prep: Any
    now: Any

    # ---- expenses ---------------------------------------------------------------------------

    def add_expense(self, text: str) -> tuple[str, Any]:
        parsed = parse_expense(text)
        if parsed is None:
            return "How much was it? For example: 'spent 200 on lunch'.", None
        amount, note, category = parsed
        now = self.now()
        when = now - timedelta(days=1) if re.search(r"\byesterday\b", text, _I) else now
        eid = self.expenses.add(amount, note, category, when)
        start = when.replace(hour=0, minute=0, second=0, microsecond=0)
        day_total = sum(e["amount"] for e in self.expenses.between(start, start + timedelta(days=1)))
        label = "Yesterday" if when.date() != now.date() else "Today"
        return (f"Logged {money(amount)} for {note} ({category}). {label}: {money(day_total)}. (#{eid})",
                {"id": eid, "amount": amount, "category": category})

    def expense_summary(self, text: str = "") -> tuple[str, Any]:
        start, end, label = period(text, self.now())
        words = set(re.findall(r"[a-z]+", text.lower()))
        category = next((c for c in CATEGORIES if c in words or words & set(CATEGORIES[c])), None)
        rows = self.expenses.between(start, end, category)
        about = f" on {category}" if category else ""
        if not rows:
            return f"No expenses{about} {label}.", []
        total = sum(r["amount"] for r in rows)
        by_cat: dict[str, float] = {}
        for r in rows:
            by_cat[r["category"] or "other"] = by_cat.get(r["category"] or "other", 0) + r["amount"]
        top = sorted(by_cat.items(), key=lambda kv: -kv[1])[:4]
        lines = [f"You spent {money(total)}{about} {label}, {len(rows)} expense{'s' if len(rows) != 1 else ''}."]
        if not category and len(top) > 1:
            lines.append("Top: " + ", ".join(f"{c} {money(v)}" for c, v in top))
        return " ".join(lines), {"total": total, "by_category": by_cat, "count": len(rows)}

    def list_expenses(self, text: str = "") -> tuple[str, Any]:
        start, end, label = period(text, self.now())
        rows = self.expenses.between(start, end)[:8]
        if not rows:
            return f"No expenses {label}.", []
        lines = [f"Latest expenses ({label}):"]
        lines += [f"  #{r['id']}  {_day(r['ts'])}  {money(r['amount'])}  {r['note']} ({r['category']})" for r in rows]
        return "\n".join(lines), rows

    def delete_expense(self, id: int) -> tuple[str, Any]:  # noqa: A002 - same name as the tool parameter
        row = self.expenses.delete(int(id))
        return (f"Deleted expense #{id}: {money(row['amount'])} for {row['note']}.", row) if row else (
            f"I couldn't find expense #{id}.", None)

    # ---- journal ----------------------------------------------------------------------------

    def add_journal(self, text: str) -> tuple[str, Any]:
        body = re.sub(r"\s+", " ", _JOURNAL_PREFIX.sub("", text, count=1)).strip(" ,.;:-")
        if not body:
            return "What would you like to write in your journal?", None
        jid = self.journal.add(body)
        return f"Saved to your journal, {self.now().strftime('%a %d %b')}. (#{jid})", {"id": jid}

    def read_journal(self, text: str = "") -> tuple[str, Any]:
        start, end, label = period(text, self.now())
        rows = self.journal.between(start, end, 5)
        if not rows:
            return (f"Nothing in your journal {label}." if start else "Your journal is empty."), []
        lines = [f"Journal ({label if start else 'latest'}):"]
        lines += [f"  {datetime.strptime(r['ts'], FMT).strftime('%a %d %b %H:%M')}  {r['text']}" for r in rows]
        return "\n".join(lines), rows

    # ---- preparation tracker ----------------------------------------------------------------

    def prep_add_goal(self, text: str) -> tuple[str, Any]:
        now = self.now()
        name, due = parse_goal_text(text, now)
        if not name:
            return "What are you preparing for? For example: 'start preparing for the GATE exam by 15 March'.", None
        gid, created = self.prep.add_goal(name, due)
        when = f", due {due.strftime('%a %d %b %Y')} ({(due.date() - now.date()).days} days)" if due else ""
        head = "Started a preparation goal" if created else "Updated your preparation goal"
        return (f"{head}: {name}{when}. Add topics with 'add topics A, B and C to {name}'.", {"id": gid})

    def prep_add_topics(self, text: str) -> tuple[str, Any]:
        m = re.search(r"\badd\s+(?:the\s+)?(?:new\s+)?(?:topics?|chapters?|subjects?|units?)\b\s*(?:of\s+|:)?\s*"
                      r"(?P<t>.+)$", text, _I)
        if not m:
            return "Which topics? For example: 'add topics transformers, RAG and agents to GATE'.", None
        body, goal_text = m.group("t"), ""
        g = re.search(r"\s+(?:to|for|in|under)\s+(?P<g>.+?)(?:\s+(?:prep|preparation|goal|plan))?\W*$", body, _I)
        if g and self.prep.find_goal(g.group("g")):
            goal_text, body = g.group("g"), body[:g.start()]
        goal = self.prep.find_goal(goal_text)
        if goal is None:
            goals = self.prep.goals()
            if not goals:
                return "You have no preparation goal yet. Say 'start preparing for <something>' first.", None
            return "Which goal? You have: " + ", ".join(x["name"] for x in goals) + ".", None
        names = [n.strip(" ,.;:-") for n in re.split(r",|;|\band\b|\n", body, flags=_I)]
        names = [n for n in names if n]
        if not names:
            return "Which topics? For example: 'add topics transformers, RAG and agents to GATE'.", None
        added, skipped = self.prep.add_topics(goal["id"], names)
        extra = f" ({skipped} already there)" if skipped else ""
        return f"Added {added} topic{'s' if added != 1 else ''} to {goal['name']}{extra}.", {"goal": goal["id"]}

    def prep_log(self, text: str) -> tuple[str, Any]:
        minutes = parse_minutes(text)
        if not minutes:
            return "For how long? For example: 'I studied transformers for 45 minutes'.", None
        topic = self.prep.match_topic(text)
        goal = self.prep.find_goal(text)
        if topic:
            goal = next((g for g in self.prep.goals() if g["id"] == topic["goal_id"]), goal)
        elif goal is None and len(self.prep.goals()) > 1:
            goal = None
        note = re.sub(r"\s+", " ", text).strip()
        self.prep.log(minutes, goal["id"] if goal else None, topic["id"] if topic else None, note)
        now = self.now()
        week = self.prep.minutes_since(now.replace(hour=0, minute=0, second=0) - timedelta(days=now.weekday()))
        what = f" on {topic['name']}" if topic else ""
        where = f" ({goal['name']})" if goal else ""
        return (f"Logged {hours_text(minutes)}{what}{where}. This week: {hours_text(week)}. "
                f"Streak: {self.prep.streak()} day{'s' if self.prep.streak() != 1 else ''}."), {"minutes": minutes}

    def prep_mark(self, text: str) -> tuple[str, Any]:
        low = text.lower()
        revised = bool(re.search(r"\brevis(ed|ing|ion)\b", low))
        status = "done"
        for word in re.findall(r"[a-z]+", low):
            status = STATUS_WORDS.get(word, status)
        topic = self.prep.match_topic(text)
        if topic is None:
            return "Which topic? Say 'show my prep' to see them.", None
        self.prep.set_status(topic["id"], "done" if revised else status, revised)
        if revised:
            n = topic["revisions"] + 1
            return f"Revision noted for {topic['name']} - revised {n} time{'s' if n != 1 else ''}.", topic
        verb = {"done": "learned", "learning": "in progress", "todo": "not started"}[status]
        return f"Marked {topic['name']} as {verb}.", topic

    def prep_status(self, text: str = "") -> tuple[str, Any]:
        goals = self.prep.goals()
        if not goals:
            return "You have no preparation goals yet. Say 'start preparing for <exam or interview>'.", []
        one = self.prep.find_goal(text) if text.strip() else None
        shown = [one] if one else goals
        lines, data = [], []
        for g in shown:
            p = self.prep.progress(g)
            data.append(p)
            days = (f", {p['days_left']} days left" if p["days_left"] is not None and p["days_left"] >= 0 else
                    ", past its date" if p["days_left"] is not None else "")
            lines.append(f"{g['name']}: {p['percent']}% ({p['done']} of {p['topics']} topics){days}, "
                         f"{hours_text(p['week_minutes'])} this week")
        streak = self.prep.streak()
        lines.append(f"Study streak: {streak} day{'s' if streak != 1 else ''}.")
        nxt = self.prep.suggest(one["id"] if one else None, 1)
        if nxt:
            lines.append(f"Next up: {nxt[0]['name']}.")
        return "\n".join(lines), data

    def prep_next(self, text: str = "") -> tuple[str, Any]:
        one = self.prep.find_goal(text) if text.strip() else None
        picks = self.prep.suggest(one["id"] if one else None, 3)
        if not picks:
            return ("Nothing left to study - or no topics yet. Add some with 'add topics ... to <goal>'."), []
        names = ", ".join(f"{t['name']} ({t['status']})" for t in picks)
        return f"I'd study next: {names}.", picks

    def prep_summary(self) -> list[str]:
        """Short lines for the briefing card."""
        out = []
        for g in self.prep.goals()[:2]:
            p = self.prep.progress(g)
            days = f", {p['days_left']} days left" if p["days_left"] is not None and p["days_left"] >= 0 else ""
            out.append(f"{g['name']}: {p['percent']}% prepared{days}")
        streak = self.prep.streak() if out else 0
        if streak:
            out.append(f"Study streak: {streak} day{'s' if streak != 1 else ''}")
        return out
