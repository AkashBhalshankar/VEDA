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

from veda import db

log = logging.getLogger("veda.study")

_SLOT = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def parse_slot(slot: str) -> tuple[int, int] | None:
    """'09:00-10:30' -> (minutes since midnight at start, at end)."""
    m = _SLOT.search(slot or "")
    if not m:
        return None
    a, b, c, d = (int(x) for x in m.groups())
    return a * 60 + b, c * 60 + d


def parse_minutes(text: str, default: int = 30) -> int:
    """'for 1 hour' -> 60, '45 minutes' -> 45, 'half an hour' -> 30, 'an hour and a half' -> 90."""
    t = (text or "").lower()
    if re.search(r"hour and a half|1\.5 hours?", t):
        return 90
    if re.search(r"half an hour|half hour", t):
        return 30
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h)\b", t)
    if m:
        return max(5, min(480, int(float(m.group(1)) * 60)))
    m = re.search(r"(\d+)\s*(minutes?|mins?|m)\b", t)
    if m:
        return max(5, min(480, int(m.group(1))))
    if re.search(r"\ban hour\b|\bone hour\b", t):
        return 60
    return default


class StudyTopics:
    """Topics you add yourself (outside the plan file). Each shows every day as its own track and is ticked per day."""

    KEY = "study.topics"

    def __init__(self, db_path: str | Path):
        self.db = db_path

    def _load(self) -> dict:
        try:
            data = json.loads(db.get_setting(self.db, self.KEY) or "{}")
        except (ValueError, TypeError):
            data = {}
        return {"next": int(data.get("next", 1)), "topics": data.get("topics", []), "done": data.get("done", {})}

    def _save(self, data: dict) -> None:
        db.set_setting(self.db, self.KEY, json.dumps(data))

    def list(self) -> list[dict]:
        return self._load()["topics"]

    def add(self, name: str, minutes: int = 30) -> dict:
        name = re.sub(r"\s+", " ", name or "").strip(" .,:;-")
        if not name:
            raise ValueError("a topic needs a name")
        data = self._load()
        for t in data["topics"]:
            if t["name"].lower() == name.lower():
                t["minutes"] = int(minutes)
                self._save(data)
                return t
        topic = {"id": data["next"], "name": name[:80], "minutes": int(minutes)}
        data["next"] += 1
        data["topics"].append(topic)
        self._save(data)
        return topic

    def remove(self, key: int | str) -> dict | None:
        data = self._load()
        if isinstance(key, int):
            hit = next((t for t in data["topics"] if t["id"] == key), None)
        else:
            hit = next((t for t in data["topics"] if str(key).strip().lower() in t["name"].lower()), None)
        if hit is None:
            return None
        data["topics"] = [t for t in data["topics"] if t["id"] != hit["id"]]
        self._save(data)
        return hit

    def is_done(self, day: str, tid: int) -> bool:
        return tid in self._load()["done"].get(day, [])

    def set_done(self, day: str, tid: int, done: bool = True) -> bool:
        data = self._load()
        if not any(t["id"] == tid for t in data["topics"]):
            return False
        ids = set(data["done"].get(day, []))
        (ids.add if done else ids.discard)(tid)
        data["done"][day] = sorted(ids)
        for old in sorted(data["done"])[:-120]:  # keep about four months of ticks
            data["done"].pop(old, None)
        self._save(data)
        return True


class StudyPlan:
    def __init__(self, path: str | Path | None, today: Callable[[], date] = date.today,
                 now: Callable[[], datetime] = datetime.now, topics: StudyTopics | None = None,
                 plans_dir: str | Path | None = None, db_path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.main_path = self.path
        self.today, self.now = today, now
        self.topics, self.plans_dir, self.db_path = topics, Path(plans_dir) if plans_dir else None, db_path
        saved = db.get_setting(db_path, "study.active") if db_path else None
        if saved and Path(saved).is_file():
            self.path = Path(saved)  # the plan you switched to last time
        self._cache: tuple[float, dict] | None = None
        self._lock = threading.Lock()

    # ---- several plans ----
    def plans(self) -> list[dict]:
        files: list[Path] = []
        if self.main_path and self.main_path.is_file():
            files.append(self.main_path)
        if self.plans_dir and self.plans_dir.is_dir():
            files += [f for f in sorted(self.plans_dir.glob("*.json")) if f not in files]
        out = []
        for f in files:
            try:
                title = json.loads(f.read_text(encoding="utf-8")).get("plan", f.stem)
            except (OSError, ValueError):
                continue
            out.append({"name": f.stem, "title": title, "file": str(f), "active": self.path == f})
        return out

    def switch(self, wanted: str) -> dict | None:
        """Switch to the plan whose file name or title contains `wanted` (None if there is no such plan)."""
        w = re.sub(r"\b(my|the|plan|study|to|switch|use|open|please)\b", " ", (wanted or "").lower())
        w = re.sub(r"\s+", " ", w).strip(" .?!")
        hit = None
        for p in self.plans():
            if w and (w == p["name"].lower() or w in p["name"].lower().replace("_", " ") or w in p["title"].lower()):
                hit = p
                break
        if hit is None:
            return None
        self.path, self._cache = Path(hit["file"]), None
        if self.db_path:
            db.set_setting(self.db_path, "study.active", hit["file"])
        return hit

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
    def state(self, view: str | None = None) -> dict:
        """Everything the screen shows. `view` = a date of the plan: look at that day (past, today or future)."""
        data = self.load()
        if data is None:
            return {"loaded": False, "file": str(self.path) if self.path else ""}
        day, mode = self.focus_day(data)
        picked = self._day(data, view) if view else None
        if picked is not None and picked is not day:
            day, mode = picked, "viewing"
        now = self.now()
        minute = now.hour * 60 + now.minute
        tasks = []
        for i, t in enumerate(day.get("tasks", []) if day else []):
            slot = parse_slot(t.get("time", ""))
            if t.get("done"):
                st = "done"
            elif mode == "viewing" and day["date"] < self.today().isoformat():
                st = "missed"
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
        today_key = day["date"] if day else self.today().isoformat()
        for topic in (self.topics.list() if self.topics else []):
            done = self.topics.is_done(today_key, topic["id"])
            tasks.append({"index": 1000 + topic["id"], "id": topic["id"], "extra": True, "time": "any time",
                          "track": topic["name"], "task": f"{topic['name']} ({topic['minutes']} min)",
                          "done": done, "state": "done" if done else "later", "minutes": topic["minutes"]})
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
        timeline, behind = self.timeline(data), self.behind(data)
        day_done, day_total = self._counts([day]) if day else (0, 0)
        extras = [t for t in tasks if t.get("extra")]
        day_done += sum(1 for t in extras if t["done"])
        day_total += len(extras)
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
            "week": week, "upcoming": upcoming, "plans": self.plans(), "timeline": timeline, "behind": behind,
            "viewing": mode == "viewing", "today_date": self.today().isoformat(),
            "topics": self.topics.list() if self.topics else [],
        }

    # ---- history: what was done, what was missed ----
    def timeline(self, data: dict) -> list[dict]:
        """Every study day with its progress, so you can look back (and ahead) and open any of them."""
        today = self.today().isoformat()
        out = []
        for d in data["days"]:
            if d.get("off"):
                continue
            done, total = self._counts([d])
            status = ("today" if d["date"] == today else "later" if d["date"] > today
                      else "done" if total and done == total else "partial" if done else "missed")
            out.append({"date": d["date"], "weekday": d.get("weekday", "")[:3], "number": d.get("day"),
                        "focus": d.get("focus", ""), "done": done, "total": total, "status": status})
        return out

    def behind(self, data: dict) -> list[dict]:
        """Tasks of past days that are still not done, oldest first, to catch up on."""
        today = self.today().isoformat()
        out = []
        for d in data["days"]:
            if d.get("off") or d["date"] >= today:
                continue
            for i, t in enumerate(d.get("tasks", [])):
                if not t.get("done"):
                    out.append({"date": d["date"], "weekday": d.get("weekday", "")[:3], "index": i,
                                "time": t.get("time", ""), "track": t.get("track", ""), "task": t.get("task", "")})
        return out

    def set_day_done(self, d: str, done: bool = True) -> int | None:
        """Mark every task of a day done (or not done). Returns how many tasks it covers, None if no such day."""
        with self._lock:
            data = self.load()
            day = self._day(data, d) if data else None
            if day is None:
                return None
            for t in day.get("tasks", []):
                t["done"] = bool(done)
            self._save(data)
            return len(day.get("tasks", []))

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
        self.tick(st["day"]["date"], task["index"], True)
        after = self.plan.state()
        nxt = after["next"]
        tail = f" Next: {nxt['track']}{'' if nxt.get('extra') else ' at ' + nxt['time'].split('-')[0]}." if nxt else " That's everything for today!"  # noqa: E501
        return f"Done, ticked off {task['track']}.{tail}", after

    def missed(self) -> tuple[str, Any]:
        """What you haven't done from earlier days."""
        st = self.plan.state()
        if not st["loaded"]:
            return self._none()
        behind = st["behind"]
        if not behind:
            return "You're all caught up. Nothing is left from earlier days.", st
        days = list(dict.fromkeys(b["date"] for b in behind))
        first = behind[0]
        return (f"{len(behind)} tasks are left from {len(days)} earlier "
                f"{'day' if len(days) == 1 else 'days'}. Oldest: {first['track']} from {first['weekday']} "
                f"{first['date'][5:]}. The full list is on screen."), st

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

    # ---- your own topics and several plans ----
    def tick(self, date_: str, index: int, done: bool = True) -> bool:
        """Tick a plan task, or one of your own topics (their index starts at 1000)."""
        if index >= 1000 and self.plan.topics:
            return self.plan.topics.set_done(date_, index - 1000, done)
        return self.plan.set_done(date_, index, done) is not None

    def add_topic(self, text: str) -> tuple[str, Any]:
        topics = self.plan.topics
        if topics is None:
            return "Topics aren't available right now.", None
        name = topic_name(text)
        if not name:
            return "Which topic? For example: add a study topic, system design interviews, 1 hour daily.", None
        topic = topics.add(name, parse_minutes(text))
        return (f"Added {topic['name']}, {topic['minutes']} minutes a day. It's on your Study screen "
                "as its own track."), {"topic": topic, "screen": "study"}

    def remove_topic(self, text: str) -> tuple[str, Any]:
        topics = self.plan.topics
        name = topic_name(text)
        hit = topics.remove(name) if topics and name else None
        if hit is None:
            have = ", ".join(t["name"] for t in (topics.list() if topics else [])) or "none yet"
            return f"I couldn't find that topic. Your topics: {have}.", None
        return f"Removed {hit['name']} from your study topics.", {"removed": hit}

    def list_topics(self) -> tuple[str, Any]:
        items = self.plan.topics.list() if self.plan.topics else []
        if not items:
            return "You have no extra topics yet. Say 'add a study topic' and the name.", None
        return "Your topics: " + ", ".join(f"{t['name']} ({t['minutes']} min)" for t in items) + ".", {"topics": items}

    def list_plans(self) -> tuple[str, Any]:
        plans = self.plan.plans()
        if not plans:
            return self._none()
        names = ", ".join(("[current] " if p["active"] else "") + p["title"] for p in plans)
        return f"You have {len(plans)} study plan{'s' if len(plans) != 1 else ''}: {names}.", {"plans": plans}

    def switch_plan(self, text: str) -> tuple[str, Any]:
        hit = self.plan.switch(text)
        if hit is None:
            return ("I don't have a plan like that. " + self.list_plans()[0]
                    + f" Put new plan files in {self.plan.plans_dir or 'the study_plans folder'}."), None
        return f"Switched to {hit['title']}.", {"plan": hit, "screen": "study"}


_TOPIC_NOISE = re.compile(
    r"^\W*(please\s+|can you\s+|could you\s+)?(add|create|make|start|remove|delete|drop|forget|new)\b|"
    r"\b(a|an|the|my|new|extra|another)\b\s+(study\s+)?(topics?|subjects?|tracks?)\b|\b(study|studying)\s+(topics?|subjects?)\b|"  # noqa: E501
    r"\b(topics?|subjects?)\b(?=\s*[:,-])|\bto\s+(my\s+)?(study\s+)?(topics?|plan|list)\b|\bfrom\s+(my\s+)?(study\s+)?(topics?|plan|list)\b|"  # noqa: E501
    r"\b(for|every day|everyday|daily|each day|per day|a day|an hour|one hour|half an hour|half hour)\b|"
    r"\b\d+(?:\.\d+)?\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.IGNORECASE)  # noqa: E501


def topic_name(text: str) -> str:
    """'add a study topic: system design interviews, 1 hour daily' -> 'system design interviews'."""
    name = _TOPIC_NOISE.sub(" ", text or "")
    name = _TOPIC_NOISE.sub(" ", name)
    return re.sub(r"\s+", " ", name).strip(" .,:;-?!")
