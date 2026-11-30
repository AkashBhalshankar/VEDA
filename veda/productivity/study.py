"""Study plan: reads your study_plan.json (days, time slots, tasks), shows today's schedule and writes `done` back.

The file format is the one in `how_to_use`: a list of days, each with tasks {time, track, task, done}. Marking a task
done changes only that flag in your file (a one-time .bak copy is kept next to it). Missed days are never shifted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("veda.study")

_SLOT = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def parse_slot(slot: str) -> tuple[int, int] | None:
    """'09:00-10:30' -> (minutes since midnight at start, at end)."""
    m = _SLOT.search(slot or "")
    if not m:
        return None
    a, b, c, d = (int(x) for x in m.groups())
    return a * 60 + b, c * 60 + d


class StudyPlan:
    def __init__(self, path: str | Path | None, today: Callable[[], date] = date.today,
                 now: Callable[[], datetime] = datetime.now):
        self.path = Path(path) if path else None
        self.today, self.now = today, now
        self._cache: tuple[float, dict] | None = None
        self._lock = threading.Lock()

    # ---- file ----
    def load(self) -> dict | None:
        if self.path is None or not self.path.is_file():
            return None
        mtime = self.path.stat().st_mtime
        if self._cache and self._cache[0] == mtime:
            return self._cache[1]
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("study plan unreadable: %s", exc)
            return None
        if not isinstance(data.get("days"), list):
            return None
        self._cache = (mtime, data)
        return data

    def _save(self, data: dict) -> None:
        backup = self.path.with_suffix(self.path.suffix + ".bak")
        if not backup.exists():
            shutil.copyfile(self.path, backup)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        self._cache = None

    # ---- lookups ----
    def _day(self, data: dict, d: str) -> dict | None:
        return next((x for x in data["days"] if x.get("date") == d), None)

    def focus_day(self, data: dict) -> tuple[dict | None, str]:
        """The day to show: today's, or (before the start / after the end / on a gap) the nearest sensible one."""
        today = self.today().isoformat()
        day = self._day(data, today)
        if day is not None:
            return day, "today"
        study = [d for d in data["days"] if not d.get("off")]
        if not study:
            return None, "empty"
        if today < data["days"][0]["date"]:
            return study[0], "upcoming"
        if today > data["days"][-1]["date"]:
            return study[-1], "finished"
        return next((d for d in study if d["date"] > today), study[-1]), "gap"

    @staticmethod
    def _counts(days: list[dict]) -> tuple[int, int]:
        tasks = [t for d in days if not d.get("off") for t in d.get("tasks", [])]
        return sum(1 for t in tasks if t.get("done")), len(tasks)

    # ---- state for the screen ----
    def state(self) -> dict:
        data = self.load()
        if data is None:
            return {"loaded": False, "file": str(self.path) if self.path else ""}
        day, mode = self.focus_day(data)
        now = self.now()
        minute = now.hour * 60 + now.minute
        tasks = []
        for i, t in enumerate(day.get("tasks", []) if day else []):
            slot = parse_slot(t.get("time", ""))
            if t.get("done"):
                st = "done"
            elif mode != "today" or slot is None:
                st = "later"
            elif slot[0] <= minute < slot[1]:
                st = "now"
            elif minute >= slot[1]:
                st = "missed"
            else:
                st = "later"
            tasks.append({"index": i, "time": t.get("time", ""), "track": t.get("track", ""), "task": t.get("task", ""),
                          "done": bool(t.get("done")), "state": st,
                          "minutes": (slot[1] - slot[0]) if slot else 25})
        nxt = next((t for t in tasks if t["state"] == "now"), None) or next((t for t in tasks if not t["done"]
                                                                              and t["state"] == "later"), None)
        if nxt is None:
            nxt = next((t for t in tasks if not t["done"]), None)
        done_all, total_all = self._counts(data["days"])
        tracks: dict[str, list[int]] = {}
        for d in data["days"]:
            if d.get("off"):
                continue
            for t in d.get("tasks", []):
                c = tracks.setdefault(t.get("track", "Other"), [0, 0])
                c[0] += 1 if t.get("done") else 0
                c[1] += 1
        week_no = day.get("week") if day else None
        week = []
        for d in data["days"]:
            if d.get("week") == week_no:
                done, total = self._counts([d])
                week.append({"date": d["date"], "weekday": d.get("weekday", "")[:3], "off": bool(d.get("off")),
                             "done": done, "total": total, "today": d["date"] == self.today().isoformat()})
        upcoming = [{"date": d["date"], "weekday": d.get("weekday", "")[:3], "focus": d.get("focus", "")}
                    for d in data["days"] if not d.get("off") and day and d["date"] > day["date"]][:5]
        day_done, day_total = self._counts([day]) if day else (0, 0)
        return {
            "loaded": True, "plan": data.get("plan", "Study plan"), "mode": mode, "hours_per_day": data.get("hours_per_day"),  # noqa: E501
            "start": data.get("start_date"), "end": data.get("end_date"), "total_days": len(data["days"]),
            "day": ({"date": day["date"], "weekday": day.get("weekday", ""), "number": day.get("day"),
                     "week": day.get("week"), "off": bool(day.get("off")), "focus": day.get("focus", ""),
                     "done": day_done, "total": day_total} if day else None),
            "tasks": tasks, "next": nxt,
            "progress": {"done": done_all, "total": total_all,
                         "percent": round(100 * done_all / total_all) if total_all else 0},
            "tracks": [{"name": k, "done": v[0], "total": v[1]} for k, v in tracks.items()],
            "week": week, "upcoming": upcoming,
        }

    # ---- changes ----
    def set_done(self, d: str, index: int, done: bool = True) -> dict | None:
        with self._lock:
            data = self.load()
            if data is None:
                return None
            day = self._day(data, d)
            if day is None or not 0 <= index < len(day.get("tasks", [])):
                return None
            day["tasks"][index]["done"] = bool(done)
            self._save(data)
            return day["tasks"][index]

    def pick(self) -> dict | None:
        """The task to study now: the one in this time slot, else the next one today, else the first not done."""
        st = self.state()
        if not st.get("loaded") or not st.get("day") or st["day"]["off"]:
            return None
        return st["next"]


class StudyActions:
    """Voice and tool entry points; `focus` starts a timer for a number of minutes."""

    def __init__(self, plan: StudyPlan, focus: Callable[[int], str] | None = None):
        self.plan, self.focus = plan, focus

    def _none(self) -> tuple[str, Any]:
        where = self.plan.path or "study_plan.json"
        return f"I can't find your study plan. Put it at {where} and say it again.", None

    def today(self) -> tuple[str, Any]:
        st = self.plan.state()
        if not st["loaded"]:
            return self._none()
        day = st["day"]
        if day is None or day["off"]:
            return "No study today, it's a rest day. Enjoy it.", st
        left = [t for t in st["tasks"] if not t["done"]]
        lead = {"upcoming": f"Your plan starts on {st['start']}. Day 1 is ready: ", "finished": "The plan is over. ",
                "gap": "Next up: "}.get(st["mode"], f"Day {day['number']} of {st['total_days']}: ")
        if not left:
            return lead + "everything is done. Well done!", st
        first = left[0]
        return (f"{lead}{day['focus']}. {len(left)} of {len(st['tasks'])} tasks left. "
                f"First up at {first['time'].split('-')[0]}: {first['track']}. The full list is on screen."), st

    def start(self) -> tuple[str, Any]:
        st = self.plan.state()
        if not st["loaded"]:
            return self._none()
        task = self.plan.pick()
        if task is None:
            return ("Nothing left to study today. Well done." if st.get("day") and not st["day"]["off"]
                    else "It's a rest day, no study today."), st
        note = ""
        if self.focus:
            note = " " + self.focus(task["minutes"])
        return (f"Let's go. {task['track']}: {task['task']}.{note}"), {"task": task, "screen": "study"}

    def done(self) -> tuple[str, Any]:
        st = self.plan.state()
        if not st["loaded"]:
            return self._none()
        task = st["next"]
        if task is None or not st["day"]:
            return "There's nothing to tick off right now.", None
        self.plan.set_done(st["day"]["date"], task["index"], True)
        after = self.plan.state()
        nxt = after["next"]
        tail = f" Next: {nxt['track']} at {nxt['time'].split('-')[0]}." if nxt else " That's everything for today!"
        return f"Done, ticked off {task['track']}.{tail}", after

    def status(self) -> tuple[str, Any]:
        st = self.plan.state()
        if not st["loaded"]:
            return self._none()
        p = st["progress"]
        tracks = sorted(st["tracks"], key=lambda t: t["done"] / max(1, t["total"]))
        weakest = tracks[0]["name"] if tracks and tracks[0]["done"] < tracks[0]["total"] else ""
        text = f"{p['done']} of {p['total']} study tasks done, {p['percent']} percent of the plan."
        if st["day"] and not st["day"]["off"]:
            text += f" Today: {st['day']['done']} of {st['day']['total']}."
        if weakest and p["done"]:
            text += f" Least covered so far: {weakest}."
        return text, st
