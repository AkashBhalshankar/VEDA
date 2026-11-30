"""The words VEDA says for reminders, notes, to-dos and the focus timer. Each action returns (text, data)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from veda.productivity.clip import ClipboardHistory
from veda.productivity.extras import ExtraActions
from veda.productivity.ledger import Expenses, Journal
from veda.productivity.more import MoreActions
from veda.productivity.pomodoro import Pomodoro
from veda.productivity.prep import Prep
from veda.productivity.store import Notes, Reminders, Todos
from veda.productivity.timeparse import describe, parse_when

_I = re.IGNORECASE
# "remind me to ..." / "set a reminder to ..." anywhere; a bare "reminder"/"timer" only at the start
# (so "remind me to test the reminder" keeps its last word)
_REMIND_PREFIX = re.compile(r"\b(please\s+)?remind me\b\s*(to|about|that)?\b|"
                            r"\b(please\s+)?set (a |an |the )?(reminder|alarm|timer)\b\s*(for|to|about)?\b|"
                            r"^\W*(reminder|alarm|timer)\b\s*(for|to|about)?\b|\bwake me up\b", _I)
_NOTE_PREFIX = re.compile(r"^\W*(please\s+)?((take|make|add|write|jot)( down)?( a)? note|note( down)?|"
                          r"write down|jot down|remember)\b\s*(that|to|about|:)?", _I)
_TODO_PREFIX = re.compile(r"^\W*(please\s+)?(add|put|create)\b\s*(a |an |the )?(new )?(to-?do|task)?\b\s*", _I)
_TODO_SUFFIX = re.compile(r"\s*\b(to|on|in)\s+(my|the)\s+(to-?do|task|tasks)( list)?\b\W*$", _I)
_EVERY = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week", "monthly": "every month"}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ,.;:-")


class Productivity(MoreActions, ExtraActions):
    """Owns the stores and the focus timer; one instance is shared by the tools and the scheduler."""

    def __init__(self, cfg: dict, clock=None, clipboard=None):
        path = cfg["paths"]["db_file"]
        kw = {"clock": clock} if clock else {}
        self.reminders, self.notes, self.todos = Reminders(path, **kw), Notes(path, **kw), Todos(path, **kw)
        self.pomodoro = Pomodoro(path)
        self.clips = ClipboardHistory(path, cfg.get("clipboard") or {}, **kw)
        self.clipboard = clipboard  # the Windows clipboard, opened on first use
        self.expenses, self.journal, self.prep = Expenses(path, **kw), Journal(path, **kw), Prep(path, **kw)
        self.cfg = cfg
        self.last_reminder_id: int | None = None
        self.now = clock or datetime.now

    # ---- reminders --------------------------------------------------------------------------

    def set_reminder(self, text: str) -> tuple[str, Any]:
        now = self.now()
        text = re.sub(r"\b(timer|alarm)\s+for\b", r"\1 in", text, flags=_I)
        when = parse_when(text, now)
        if when.at is None:
            return ("When should I remind you? For example: 'remind me at 5 pm to call the bank' or "
                    "'remind me in 20 minutes to stretch'."), None
        if when.at <= now:
            return "That time has already passed. Give me a time in the future.", None
        message = _clean(_REMIND_PREFIX.sub(" ", when.rest))
        if not message:
            message = ("Your timer is done" if re.search(r"\btimer\b", text, _I) else
                       "Time to wake up" if re.search(r"\bwake me up\b", text, _I) else "Your reminder")
        rid = self.reminders.add(message, when.at, when.repeat)
        every = f", repeating {_EVERY[when.repeat]}" if when.repeat else ""
        note = f" ({when.note})" if when.note else ""
        return f"Okay, I'll remind you: {message} - {describe(when.at, now)}{every}{note}. (#{rid})", {"id": rid}

    def list_reminders(self) -> tuple[str, Any]:
        rows = self.reminders.upcoming()
        if not rows:
            return "You have no reminders set.", []
        now = self.now()
        lines = [f"{len(rows)} reminder{'s' if len(rows) != 1 else ''}:"]
        for r in rows[:10]:
            every = f" ({_EVERY[r['repeat']]})" if r.get("repeat") in _EVERY else ""
            lines.append(f"  #{r['id']}  {describe(r['at'], now)}  {r['text']}{every}")
        return "\n".join(lines), rows

    def cancel_reminder(self, target: str) -> tuple[str, Any]:
        target = (target or "").strip()
        digits = re.search(r"#?(\d+)", target)
        if digits:
            row = self.reminders.get(int(digits.group(1)))
            if row and self.reminders.cancel(row["id"]):
                return f"Cancelled reminder #{row['id']}: {row['text']}.", row
            return f"I couldn't find an open reminder #{digits.group(1)}.", None
        if target:
            hits = self.reminders.cancel_matching(target)
            if hits:
                return "Cancelled: " + "; ".join(h["text"] for h in hits) + ".", hits
        return "Which reminder? Say 'cancel reminder 3' (ask 'what are my reminders' for the numbers).", None

    def snooze(self, minutes: int | None = None) -> tuple[str, Any]:
        minutes = int(minutes or 10)
        if self.last_reminder_id is None:
            return "There is no reminder to snooze.", None
        at = self.reminders.snooze(self.last_reminder_id, minutes)
        if at is None:
            return "There is no reminder to snooze.", None
        return f"Snoozed for {minutes} minutes.", {"at": at}

    # ---- notes ------------------------------------------------------------------------------

    def add_note(self, text: str) -> tuple[str, Any]:
        body = _clean(_NOTE_PREFIX.sub("", text, count=1))
        if not body:
            return "What should I note down?", None
        nid = self.notes.add(body)
        return f"Noted: {body} (#{nid})", {"id": nid}

    def find_notes(self, query: str | None = None) -> tuple[str, Any]:
        rows = self.notes.find(query or "")
        if not rows:
            return (f"No notes about '{query}'." if query else "You have no notes yet."), []
        head = f"{len(rows)} note{'s' if len(rows) != 1 else ''}" + (f" about '{query}'" if query else "") + ":"
        lines = [head] + [f"  #{r['id']}  {r['ts'][:10]}  {r['text']}" for r in rows]
        return "\n".join(lines), rows

    def delete_note(self, nid: int) -> tuple[str, Any]:
        return (f"Deleted note #{nid}.", {"id": nid}) if self.notes.delete(int(nid)) else (
            f"I couldn't find note #{nid}.", None)

    # ---- to-dos -----------------------------------------------------------------------------

    def add_todo(self, text: str) -> tuple[str, Any]:
        body = _TODO_SUFFIX.sub("", _TODO_PREFIX.sub("", text, count=1))
        when = parse_when(body, self.now())
        due, body = (when.at, when.rest) if when.at else (None, body)
        body = _clean(body)
        if not body:
            return "What should I add to your to-do list?", None
        tid = self.todos.add(body, due)
        left = len(self.todos.open())
        due_text = f" (due {describe(due, self.now())})" if due else ""
        return f"Added to your to-do list: {body}{due_text}. {left} open. (#{tid})", {"id": tid}

    def list_todos(self) -> tuple[str, Any]:
        rows = self.todos.open()
        if not rows:
            return "Your to-do list is empty.", []
        now = self.now()
        lines = [f"To-do list, {len(rows)} open:"]
        for r in rows[:15]:
            due = f"  (due {describe(datetime.strptime(r['due'], '%Y-%m-%d %H:%M:%S'), now)})" if r["due"] else ""
            lines.append(f"  #{r['id']}  {r['text']}{due}")
        return "\n".join(lines), rows

    def finish_todo(self, target: str) -> tuple[str, Any]:
        target = (target or "").strip()
        digits = re.search(r"#?(\b\d+)", target)
        row = self.todos.complete(int(digits.group(1))) if digits else None
        if row is None and not digits:
            hits = self.todos.match(target)
            if len(hits) > 1:
                return "That matches " + ", ".join(f"#{h['id']} {h['text']}" for h in hits[:4]) + \
                       ". Say the number to pick one.", hits
            row = self.todos.complete(hits[0]["id"]) if hits else None
        if row is None and not digits and self.prep.match_topic(target):  # "mark transformers as done" is a topic
            return self.prep_mark(target)
        if row is None:
            return "I don't see an open to-do like that. Say 'show my to-do list' to see them.", None
        left = len(self.todos.open())
        return f"Done: {row['text']}. {left} left.", row

    def delete_todo(self, target: str) -> tuple[str, Any]:
        digits = re.search(r"#?(\b\d+)", target or "")
        if digits and self.todos.delete(int(digits.group(1))):
            return f"Removed to-do #{digits.group(1)}.", None
        hits = self.todos.match(target or "") if not digits else []
        if len(hits) == 1 and self.todos.delete(hits[0]["id"]):
            return f"Removed: {hits[0]['text']}.", hits[0]
        return "Which to-do? Say 'remove to-do 3'.", None

    # ---- focus timer ------------------------------------------------------------------------

    def focus(self, action: str | None = None, minutes: int | None = None) -> tuple[str, Any]:
        action = (action or "start").lower()
        if action == "stop":
            return self.pomodoro.stop(), None
        if action == "status":
            return self.pomodoro.status() + f" Focused today: {self.pomodoro.minutes_today()} min.", None
        if self.pomodoro.phase != "idle":
            return "A focus session is already running. " + self.pomodoro.status(), None
        return self.pomodoro.start(work=int(minutes or 25)), None

    # ---- briefing ---------------------------------------------------------------------------

    def summary(self) -> dict:
        """Counts for the HUD briefing card."""
        now = self.now()
        due_today = [r for r in self.reminders.upcoming(50) if r["at"].date() == now.date()]
        return {"reminders_today": len(due_today), "todos_open": len(self.todos.open()),
                "notes": self.notes.count(), "prep": self.prep_summary()}
