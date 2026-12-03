"""Data for the HUD screens (read-only): My Day, System, Dev, Files, Activity, Control.

Each section is gathered on its own and a failing section is left empty, so one broken source never blanks a screen.
"""

from __future__ import annotations

import json
import logging
import re
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from veda import db
from veda.tools import system

log = logging.getLogger("veda.panels")

SCREENS = ("home", "study", "system", "day", "dev", "files", "activity", "control")
# What an answer is about decides which screen is worth showing (JARVIS puts the relevant panel up by itself).
SCREEN_FOR = {
    "system_health": "system", "temperatures": "system", "disk_health": "system", "top_processes": "system",
    "startup_apps": "system", "disk_usage": "system", "largest_files": "system", "find_junk": "system",
    "find_duplicates": "system", "find_old_files": "system", "defender_status": "system", "update_check": "system",
    "set_reminder": "day", "list_reminders": "day", "cancel_reminder": "day", "snooze_reminder": "day",
    "add_note": "day", "find_notes": "day", "add_todo": "day", "list_todos": "day", "finish_todo": "day",
    "focus_timer": "day", "add_expense": "day", "expense_summary": "day", "list_expenses": "day",
    "add_journal": "day", "read_journal": "day", "prep_add_goal": "day", "prep_add_topics": "day",
    "prep_log": "day", "prep_mark": "day", "prep_status": "day", "prep_next": "day", "routine_briefing": "home",
    "study_today": "study", "study_start": "study", "study_topic_add": "study", "study_topic_remove": "study",
    "study_topics": "study", "study_plans": "study", "study_switch": "study", "study_done": "study", "study_status": "study", "study_missed": "study",  # noqa: E501
    "dev_projects": "dev", "dev_add_project": "dev", "dev_switch_project": "dev", "dev_remember": "dev",
    "dev_project_info": "dev", "dev_status": "dev", "dev_checkpoint": "dev", "dev_restore": "dev",
    "dev_commit": "dev", "dev_push": "dev", "dev_tests": "dev", "dev_explain": "dev", "dev_standup": "dev",
    "models_list": "dev", "models_benchmark": "dev",
    "research": "files", "research_status": "files", "research_reports": "files", "search_files": "files",
    "index_files": "files", "index_status": "files", "routine_weekly": "files", "read_page": "files",
    "web_search": "files", "undo": "activity", "modes_list": "control", "mode_switch": "control",
    "mode_off": "control", "routines_status": "control", "routine_set": "control", "plugins_list": "control",
    "persona_switch": "control", "voice_switch": "control",
    "history_recall": "activity", "file_read": "files", "file_list": "files", "file_create": "files",
    "file_delete": "activity", "file_move": "activity", "file_rename": "activity", "file_edit": "activity",
    "file_copy": "files", "telegram_status": "control",
}
_SCREEN_WORDS = {
    "home": r"home|main|overview|dashboard|start",
    "study": r"study|studying|study plan|learning|studies|syllabus", "system": r"system|health|pc|computer|performance|hardware",  # noqa: E501
    "day": r"my day|day|today|schedule|planner|tasks|to-?dos?|productivity",
    "dev": r"dev|developer|code|coding|project|projects|git",
    "files": r"files?|reports?|research|documents?|index",
    "activity": r"activity|history|log|actions?|approvals?",
    "control": r"control|settings|modes?|routines?|options|setup",
}


def screen_from_text(text: str) -> str | None:
    """'show me the system screen' -> 'system'."""
    low = (text or "").lower()
    best = None
    for screen, words in _SCREEN_WORDS.items():
        if re.search(rf"\b(?:{words})\b", low):
            best = best or screen
            if re.search(rf"\b(?:{words})\s+(?:screen|panel|page|view|tab)\b", low):
                return screen
    return best


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:  # one source failing must not blank the screen
        log.info("panel section failed: %s", exc)
        return default


def _title_of(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[:5]:
            if line.startswith("#"):
                return line.lstrip("# ").strip()
    except OSError:
        pass
    return path.stem


class Panels:
    def __init__(self, assistant: Any, hud: Any, hub: Any):
        self.assistant, self.hud, self.hub = assistant, hud, hub
        self.cfg = assistant.cfg
        self.reg = assistant.registry

    def get(self, name: str, date: str | None = None) -> dict:
        if name == "study":
            return self.study(date)
        return {"home": self.home, "study": self.study, "system": self.system, "day": self.day, "dev": self.dev, "files": self.files,  # noqa: E501
                "activity": self.activity, "control": self.control}[name]()

    # ---- study --------------------------------------------------------------------------------------------

    def study(self, date: str | None = None) -> dict:
        st = self.reg.study_plan.state(date)
        if st.get("loaded"):
            st["focus"] = _safe(lambda: self._focus(), {})
        return st

    def _focus(self) -> dict:
        pomo = self.reg.prod.pomodoro
        return {"phase": pomo.phase, "remaining": pomo.remaining(), "minutes_today": pomo.minutes_today()}

    # ---- home ---------------------------------------------------------------------------------------------

    def home(self) -> dict:
        prod = self.reg.prod
        day = _safe(self.day, {})
        return {"briefing": _safe(self.hud.briefing, {"greeting": "", "lines": []}),
                "reminders": day.get("reminders", [])[:3], "todos": day.get("todos", [])[:5],
                "focus": day.get("focus", {}), "notes": prod.notes.count() if hasattr(prod, "notes") else 0,
                "pending": _safe(lambda: self._pending(), [])}

    # ---- my day -------------------------------------------------------------------------------------------

    def day(self) -> dict:
        prod = self.reg.prod
        now = datetime.now()
        reminders = _safe(lambda: [{"id": r["id"], "text": r["text"], "at": r["at"].isoformat(timespec="minutes"),
                                    "repeat": r.get("repeat")} for r in prod.reminders.upcoming(8)], [])
        todos = _safe(lambda: [{"id": t["id"], "text": t["text"], "due": t.get("due")} for t in prod.todos.open()[:12]],
                      [])
        notes = _safe(lambda: [{"id": n["id"], "text": n["text"][:160], "ts": n["ts"]}
                               for n in prod.notes.find("", 5)], [])
        week = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        spent_week = _safe(lambda: prod.expenses.between(week, None), [])
        spent_month = _safe(lambda: prod.expenses.between(month, None), [])
        cats: dict[str, float] = {}
        for e in spent_month:
            cats[e.get("category") or "other"] = cats.get(e.get("category") or "other", 0) + e["amount"]
        prep = _safe(lambda: [prod.prep.progress(g) | {"suggest": [t["name"] for t in prod.prep.suggest(g["id"], 3)]}
                              for g in prod.prep.goals()[:4]], [])
        pomo = prod.pomodoro
        return {
            "date": now.isoformat(timespec="minutes"), "reminders": reminders, "todos": todos, "notes": notes,
            "focus": {"phase": pomo.phase, "remaining": pomo.remaining(), "block": pomo.done_cycles + (pomo.phase == "work"),  # noqa: E501
                      "cycles": pomo.cycles, "minutes_today": _safe(pomo.minutes_today, 0)},
            "expenses": {"week": round(sum(e["amount"] for e in spent_week)),
                         "month": round(sum(e["amount"] for e in spent_month)),
                         "categories": [{"name": k, "amount": round(v)} for k, v in
                                        sorted(cats.items(), key=lambda kv: -kv[1])[:5]],
                         "latest": [{"amount": round(e["amount"]), "note": e.get("note") or e.get("category") or "",
                                     "ts": e["ts"][:16]} for e in spent_month[:5]]},
            "prep": prep, "streak": _safe(prod.prep.streak, 0),
        }

    # ---- system -------------------------------------------------------------------------------------------

    def system(self) -> dict:
        procs = _safe(lambda: system.top_processes("memory", 6), [])
        history = _safe(self._health_history, [])
        return {"processes": [{"name": p["name"], "pid": p["pid"], "memory": p["memory"]} for p in procs],
                "history": history, "junk": _safe(self._junk_line, ""),
                "defender": _safe(self._defender, ""), "updates": getattr(self.reg.auto, "updates_text", "")}

    def _health_history(self) -> list[dict]:
        with closing(db.connect(self.cfg["paths"]["db_file"])) as conn:
            rows = conn.execute("SELECT ts, cpu, ram, disk, score FROM health_history ORDER BY ts DESC LIMIT 72")
            return [dict(r) for r in reversed(rows.fetchall())]

    def _junk_line(self) -> str:
        return self.reg.call("find_junk").text

    def _defender(self) -> str:
        return db.get_setting(self.cfg["paths"]["db_file"], "defender.last", "") or ""

    # ---- dev ----------------------------------------------------------------------------------------------

    def dev(self) -> dict:
        d = self.reg.dev
        projects = _safe(d.projects.all, [])
        active = _safe(d.projects.active)
        out: dict = {"projects": [{"name": p["name"], "path": p["path"], "active": bool(active and p["name"] == active["name"]),  # noqa: E501
                                   "stack": p.get("stack", "")} for p in projects], "active": None, "models": []}
        if active:
            info: dict = {"name": active["name"], "path": active["path"], "notes": _safe(lambda: d.projects.notes(active), [])[-4:],  # noqa: E501
                          "git": None, "commits": [], "checkpoints": []}
            repo = _safe(lambda: d._repo(active))
            if repo is not None and _safe(repo.is_repo, False):
                st = _safe(repo.status, {})
                info["git"] = {"branch": st.get("branch"), "changes": len(st.get("changes", [])),
                               "ahead": st.get("ahead", 0), "behind": st.get("behind", 0)}
                info["commits"] = _safe(lambda: repo.log_since("14 days ago")[:6], [])
                info["checkpoints"] = _safe(lambda: repo.checkpoints()[:4], [])
            info["last_test"] = (d.last_failure or {}).get("summary") if getattr(d, "last_failure", None) else None
            out["active"] = info
        from veda.dev import models

        out["models"] = _safe(lambda: [{"name": m["name"], "size": m["size"], "role": m.get("role", "")}
                                       for m in models.list_models(self.cfg)], [])
        out["brain"] = self.cfg["ollama"]["brain_model"]
        out["chat"] = self.cfg["ollama"].get("chat_model") or ""
        return out

    # ---- files and reports --------------------------------------------------------------------------------

    def files(self) -> dict:
        folder = Path(self.cfg["paths"]["reports_dir"])
        reports = []
        if folder.is_dir():
            for p in sorted(folder.glob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)[:12]:
                kind = "research" if p.name.startswith("research-") else "weekly" if p.name.startswith("weekly-") else "other"  # noqa: E501
                reports.append({"name": p.name, "title": _title_of(p), "kind": kind, "path": str(p),
                                "when": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes"),
                                "kb": max(1, p.stat().st_size // 1024)})
        stats = _safe(self.reg.rag.store.stats, {})
        progress = _safe(self.reg.rag.indexer.status, {})
        research = _safe(lambda: self.reg.web.researcher.progress, {})
        return {"reports": reports, "index": {**stats, "running": bool(progress.get("running")),
                                              "done": progress.get("done", 0), "total": progress.get("total", 0)},
                "research": {"running": bool(research.get("running")), "topic": research.get("topic", ""),
                             "stage": research.get("stage", ""), "sources": research.get("sources", 0)}}

    # ---- activity and approvals ---------------------------------------------------------------------------

    def _pending(self) -> list[dict]:
        with closing(db.connect(self.cfg["paths"]["db_file"])) as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM action_log WHERE status = 'proposed' ORDER BY id DESC LIMIT 3")]  # noqa: E501
        out = []
        for i in ids:
            prop = self.assistant.safety.get(i)
            if prop is not None and prop.status == "proposed":
                out.append(prop.to_dict())
        return out

    def activity(self) -> dict:
        rows = []
        with closing(db.connect(self.cfg["paths"]["db_file"])) as conn:
            for r in conn.execute("SELECT id, ts, tool, args_json, status FROM action_log ORDER BY id DESC LIMIT 20"):
                label = r["tool"]
                try:
                    args = json.loads(r["args_json"] or "{}")
                    label = args.get("reason") or args.get("label") or r["tool"]
                except ValueError:
                    pass
                rows.append({"id": r["id"], "ts": r["ts"][:16].replace("T", " "), "tool": r["tool"], "label": str(label)[:90],  # noqa: E501
                             "status": r["status"]})
        talk = _safe(lambda: [{"id": r["id"], "ts": r["ts"][:16].replace("T", " "), "you": r["user_text"][:140],
                               "veda": r["reply"].splitlines()[0][:200] if r["reply"] else ""}
                              for r in reversed(self.reg.history.recent(12))], [])
        return {"recent": rows, "pending": _safe(self._pending, []), "conversation": talk}

    # ---- control ------------------------------------------------------------------------------------------

    def control(self) -> dict:
        auto = self.reg.auto
        routines = []
        for name, label in (("morning_briefing", "Morning briefing"), ("nightly_cleanup", "Nightly cleanup check"),
                            ("weekly_report", "Weekly report")):
            c = auto.routines.conf(name)
            routines.append({"name": name, "label": label, "enabled": bool(auto.routines.master and c.get("enabled", True)),  # noqa: E501
                             "time": c.get("time", ""), "day": c.get("day", ""),
                             "last": db.get_setting(self.cfg["paths"]["db_file"], f"routine.{name}.last") or ""})
        bot = getattr(auto, "telegram", None)
        return {
            "persona": str(self.cfg.get("persona", "jarvis")), "muted": bool(self.hub.muted), "voice": self.hub.voice_state,  # noqa: E501
            "modes": [{"name": n, "active": auto.modes.active == n, "does": auto.modes.describe(n)}
                      for n in auto.modes.names()],
            "routines": routines, "telegram": bot.status() if bot else "off",
            "plugins": [{"name": t.name, "plugin": t.plugin} for t in auto.plugin_tools],
            "code_mode": bool(self.cfg.get("agent", {}).get("code_mode")),
            "stream_speech": bool(self.cfg["voice"].get("stream_speech", True)),
            "macros": _safe(auto.macros.names, []),
        }
