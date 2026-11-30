"""Scheduled routines: morning briefing, nightly cleanup proposal (never deletes), weekly report.

Each routine runs once per period (day / week). If the laptop was off at the scheduled time, it runs when VEDA
starts, as long as that is within the routine's grace window.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from veda import db

log = logging.getLogger("veda.routines")
NAMES = ("morning_briefing", "nightly_cleanup", "weekly_report")
LABELS = {"morning_briefing": "morning briefing", "nightly_cleanup": "nightly cleanup check",
          "weekly_report": "weekly report"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_time(text: str) -> str | None:
    """'7:30', '7 am', '19:05', '7.30 pm' -> 'HH:MM' (None if it is not a time)."""
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?!\w)", text.lower())
    if not m:
        return None
    hour, minute, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if ap == "pm" and hour < 12:
        hour += 12
    if ap == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def which_routine(text: str) -> str | None:
    low = text.lower()
    if re.search(r"briefing|brief me|morning", low):
        return "morning_briefing"
    if re.search(r"clean|junk|nightly", low):
        return "nightly_cleanup"
    if re.search(r"weekly|report|week", low):
        return "weekly_report"
    return None


class Routines:
    def __init__(self, cfg: dict, deliver: Callable[[str, str, dict], None] | None = None,
                 briefing: Callable[[], dict] | None = None, junk: Callable[[], dict] | None = None,
                 commits: Callable[[], str] | None = None, news: Callable[[], list[str]] | None = None,
                 clock: Callable[[], datetime] = datetime.now, interval: float = 60.0):
        self.cfg, self.deliver, self.clock, self.interval = cfg, deliver, clock, interval
        self.briefing_fn, self.junk_fn, self.commits_fn, self.news_fn = briefing, junk, commits, news
        self.db = cfg["paths"]["db_file"]
        self.reports_dir = Path(cfg["paths"]["reports_dir"])
        self.master = (cfg.get("routines") or {}).get("enabled", True)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---- settings -------------------------------------------------------------------------------

    def conf(self, name: str) -> dict:
        base = dict((self.cfg.get("routines") or {}).get(name) or {})
        raw = db.get_setting(self.db, f"routine.{name}.conf")
        if raw:
            try:
                base.update(json.loads(raw))
            except ValueError:
                pass
        return base

    def _save_conf(self, name: str, **changes) -> None:
        raw = db.get_setting(self.db, f"routine.{name}.conf")
        cur = json.loads(raw) if raw else {}
        cur.update(changes)
        db.set_setting(self.db, f"routine.{name}.conf", json.dumps(cur))

    def configure(self, text: str) -> str:
        """'turn off the nightly cleanup', 'set the morning briefing at 7:30', 'weekly report on friday at 6 pm'."""
        name = which_routine(text)
        if name is None:
            return "Which routine? I have: " + ", ".join(LABELS.values()) + "."
        label = LABELS[name]
        low = text.lower()
        if re.search(r"\b(off|disable|stop|cancel|skip|no more)\b", low):
            self._save_conf(name, enabled=False)
            return f"The {label} is off. Say 'turn on the {label}' to bring it back."
        changes: dict = {}
        if (at := re.search(r"\bat\s+(.+)$", low)) and (t := parse_time(at.group(1))):
            changes["time"] = t
        for d in DAYS:
            if name == "weekly_report" and re.search(rf"\b{d}(?:[a-z]*day)?\b", low):
                changes["day"] = d
        changes["enabled"] = True
        self._save_conf(name, **changes)
        c = self.conf(name)
        when = f" at {c.get('time', '')}" + (f" on {c['day']}" if name == "weekly_report" and c.get("day") else "")
        return f"The {label} is on{when}."

    def status(self) -> str:
        lines = []
        for name in NAMES:
            c = self.conf(name)
            on = self.master and c.get("enabled", True)
            when = c.get("time", "?") + (f" {c.get('day', '')}" if name == "weekly_report" else "")
            last = db.get_setting(self.db, f"routine.{name}.last")
            lines.append(f"  {LABELS[name]}: {'on' if on else 'off'}, {when}" + (f" (last ran {last})" if last else ""))
        return "Routines:\n" + "\n".join(lines)

    # ---- when -------------------------------------------------------------------------------------

    def scheduled(self, name: str, now: datetime) -> datetime | None:
        """The most recent moment this routine was due at or before `now`."""
        c = self.conf(name)
        try:
            hh, mm = (int(x) for x in str(c.get("time", "08:00")).split(":"))
        except ValueError:
            return None
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if name == "weekly_report":
            want = DAYS.index(str(c.get("day", "sun"))[:3].lower()) if str(c.get("day", "sun"))[:3].lower() in DAYS else 6  # noqa: E501
            at -= timedelta(days=(now.weekday() - want) % 7)
        if at > now:
            at -= timedelta(days=7 if name == "weekly_report" else 1)
        return at

    def is_due(self, name: str, now: datetime) -> bool:
        c = self.conf(name)
        if not (self.master and c.get("enabled", True)):
            return False
        at = self.scheduled(name, now)
        if at is None or db.get_setting(self.db, f"routine.{name}.last") == at.date().isoformat():
            return False
        return now - at <= timedelta(minutes=float(c.get("grace_min", 120)))

    def tick(self, now: datetime | None = None) -> list[str]:
        """Run whatever is due. Returns the names that ran."""
        now = now or self.clock()
        ran = []
        with self._lock:
            for name in NAMES:
                if self.is_due(name, now):
                    at = self.scheduled(name, now)
                    db.set_setting(self.db, f"routine.{name}.last", at.date().isoformat())  # first: never twice
                    try:
                        self.run(name)
                        ran.append(name)
                    except Exception:  # a failing routine must not stop the others
                        log.exception("routine %s failed", name)
        return ran

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="veda-routines", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        self._stop.wait(20)  # let the server and voice finish starting first
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()

    # ---- the routines -----------------------------------------------------------------------------

    def run(self, name: str, announce: bool = True) -> str:
        text = {"morning_briefing": self.briefing_text, "nightly_cleanup": self.cleanup_text,
                "weekly_report": self.weekly_text}[name]()
        if announce and self.deliver and text:
            self.deliver("notice", text, {"routine": name})
        return text

    def briefing_text(self) -> str:
        b = self.briefing_fn() if self.briefing_fn else {"greeting": "Good morning", "lines": []}
        text = f"{b['greeting'].rstrip('.')}. " + ". ".join(l.rstrip(".") for l in b["lines"]) + "."  # noqa: E741
        if self.conf("morning_briefing").get("news") and self.news_fn:
            try:
                heads = self.news_fn()[:3]
                if heads:
                    text += " In the news: " + "; ".join(heads) + "."
            except Exception as exc:  # offline: the briefing is still useful without news
                log.info("briefing news unavailable: %s", exc)
        return text

    def cleanup_text(self) -> str:
        found = self.junk_fn() if self.junk_fn else {"files": [], "total_size": 0}
        mb = found["total_size"] / (1024 * 1024)
        if mb < float(self.conf("nightly_cleanup").get("min_mb", 500)):
            return ""  # nothing worth interrupting you for
        return (f"Nightly check: {len(found['files'])} junk files, {mb / 1024:.1f} GB, could be cleared. "
                "Say 'clean junk' for a dry run. I will not delete anything without your approval.")

    def _rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        try:
            with closing(db.connect(self.db)) as conn:
                return conn.execute(sql, args).fetchall()
        except sqlite3.Error as exc:
            log.info("weekly report query failed: %s", exc)
            return []

    def weekly_text(self) -> str:
        now = self.clock()
        since = (now - timedelta(days=7)).isoformat(timespec="seconds")
        lines = [f"# VEDA weekly report - week ending {now:%d %B %Y}", ""]
        spent = self._rows("SELECT COALESCE(SUM(amount),0), COUNT(*) FROM expenses WHERE ts >= ?", (since,))
        top = self._rows("SELECT category, SUM(amount) s FROM expenses WHERE ts >= ? GROUP BY category "
                         "ORDER BY s DESC LIMIT 1", (since,))
        if spent and spent[0][1]:
            extra = f"; most on {top[0][0] or 'other'} (Rs {top[0][1]:,.0f})" if top else ""
            lines.append(f"- Spending: Rs {spent[0][0]:,.0f} in {spent[0][1]} entries{extra}.")
        else:
            lines.append("- Spending: nothing recorded.")
        study = self._rows("SELECT COALESCE(SUM(minutes),0), COUNT(DISTINCT substr(ts,1,10)) FROM prep_log "
                           "WHERE ts >= ?", (since,))
        if study and study[0][0]:
            lines.append(f"- Study: {study[0][0] / 60:.1f} hours over {study[0][1]} days.")
        else:
            lines.append("- Study: no study time logged.")
        focus = self._rows("SELECT COUNT(*), COALESCE(SUM(minutes),0) FROM focus_sessions WHERE completed=1 AND "
                           "started >= ?", (since,))
        if focus and focus[0][0]:
            lines.append(f"- Focus: {focus[0][0]} Pomodoro sessions ({focus[0][1]} minutes).")
        todos = self._rows("SELECT SUM(done), SUM(1-done) FROM todos")
        if todos and (todos[0][0] or todos[0][1]):
            lines.append(f"- To-dos: {int(todos[0][0] or 0)} done in total, {int(todos[0][1] or 0)} still open.")
        health = self._rows("SELECT AVG(score), MIN(score) FROM health_history WHERE ts >= ?", (since,))
        if health and health[0][0] is not None:
            lines.append(f"- PC health: average score {health[0][0]:.0f}/100, lowest {health[0][1]}.")
        try:
            free = shutil.disk_usage(str(Path(self.cfg["scan"]["default_root"]).anchor or "C:\\")).free
            lines.append(f"- Disk: {free / 1024**3:.1f} GB free on the system drive.")
        except OSError:
            pass
        if self.commits_fn:
            try:
                lines += ["", "## Code", self.commits_fn()]
            except Exception as exc:
                log.info("weekly report: commits unavailable: %s", exc)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        path = self.reports_dir / f"weekly-{now:%Y-%m-%d}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        headline = next((ln for ln in lines if ln.startswith("- Spending")), "")
        return f"Your weekly report is ready ({headline.removeprefix('- ')} Saved to {path.name})"
