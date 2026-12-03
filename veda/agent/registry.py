"""Tool registry: every capability is a named tool with a typed schema, a function and a brief text result.

Read-only tools return facts; "propose" tools create a Safety proposal and never change anything themselves.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, create_model

from veda.auto.actions import AutoActions
from veda.dev.actions import DevActions
from veda.fun import Fun
from veda.history import History
from veda.productivity.actions import Productivity
from veda.productivity.study import StudyActions, StudyPlan, StudyTopics
from veda.rag.service import RagService
from veda.safety import Proposal, Safety, human_size
from veda.tools import apps, desktop, files, health, sites, system
from veda.tools.fileops import FileActions
from veda.tools.organize import plan_moves
from veda.web.actions import WebActions

log = logging.getLogger("veda.registry")
MB = 1024**2


def say_place(path: str) -> str:
    """A path as a person says it: "your Downloads folder on the C drive", not "C colon backslash Users..."."""
    p = Path(path)
    drive = p.drive[:1].upper()
    parent = p.parent
    names = {"Downloads": "your Downloads folder", "Documents": "your Documents folder", "Desktop": "your Desktop",
             "Videos": "your Videos folder", "Pictures": "your Pictures folder"}
    where = names.get(parent.name) or (f"the {parent.name} folder" if parent.name else "the main folder")
    return f"{where} on the {drive} drive" if drive else where


def say_kind(path: str) -> str:
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in ("crdownload", "part", "tmp"):
        return "unfinished download"
    return {"mp4": "video", "mkv": "video", "avi": "video", "iso": "disk image", "zip": "zip file", "exe": "installer",
            "msi": "installer", "pdf": "PDF", "bin": "data file"}.get(ext, f"{ext} file" if ext else "file")


def say_biggest(items: list[dict], root: str) -> str:
    """One or two spoken sentences about the biggest files; the full list stays on screen."""
    top = items[0]
    first = (f"The biggest file is a {say_kind(top['path'])} of {human_size(top['size'])}, "
             f"in {say_place(top['path'])}.")
    if len(items) > 1:
        nxt = items[1]
        first += f" Next is a {say_kind(nxt['path'])} of {human_size(nxt['size'])}."
    return first + " The full list is on screen."


@dataclass
class ToolResult:
    """What a tool returns: one short text for the user, structured data, and maybe a proposal."""

    text: str
    data: Any = None
    proposal: Proposal | None = None


@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., ToolResult]
    kind: str = "read"  # read | propose
    llm: bool = True  # False = only the rule router uses it (keeps the model's tool list short)
    params: dict[str, tuple[type, Any, str]] = field(default_factory=dict)

    @property
    def schema(self) -> type[BaseModel]:
        """Pydantic model of the parameters (used for the LLM tool schema and validation)."""
        fields = {name: (typ | None, Field(default=default, description=desc))
                  for name, (typ, default, desc) in self.params.items()}
        return create_model(f"{self.name}_args", **fields)


def _takes_text(fn) -> bool:
    import inspect

    return len(inspect.signature(fn).parameters) > 0


_PATH = (str, None, "folder to scan, e.g. D:\\ (default: home folder)")


class Registry:
    """Builds the tool set bound to a config and a Safety instance."""

    def __init__(self, cfg: dict, safety: Safety, junk_env: dict | None = None, rag: RagService | None = None,
                 productivity: Productivity | None = None):
        self.cfg, self.safety, self.junk_env = cfg, safety, junk_env
        self.rag = rag or RagService(cfg)
        self.prod = productivity or Productivity(cfg)
        self.dev = DevActions(cfg, safety, get_clipboard=lambda: self.prod._backend().get_text())
        self.dev.on_model_change = lambda: self.on_model_change and self.on_model_change()
        self.web = WebActions(cfg)
        self.auto = AutoActions(cfg, safety, self.prod)
        study_cfg = cfg.get("study") or {}
        self.voice_ctl = None
        self.files = FileActions(cfg, safety)
        self.history = History(cfg)
        self.study_plan = StudyPlan(study_cfg.get("plan_file"), topics=StudyTopics(cfg["paths"]["db_file"]),
                                    plans_dir=study_cfg.get("plans_dir"), db_path=cfg["paths"]["db_file"])
        self.study = StudyActions(self.study_plan, focus=lambda minutes: self.prod.focus("start", minutes)[0])
        from veda.productivity.assist import Dictation
        from veda.productivity.coach import StudyCoach

        self.dictation = Dictation()
        self.coach = StudyCoach(self._ask, Path(cfg["paths"]["db_file"]).parent / "study_quiz.json", self._plan_topic)
        self.fun = Fun(cfg, on_persona_change=lambda: self.on_model_change and self.on_model_change())
        self.auto.routines.junk_fn = lambda: files.find_junk(cfg, env=junk_env, max_files=self.max_files)
        self.auto.routines.commits_fn = lambda: self.dev.standup("week")[0]
        self.ui_event = None  # set by the server: publishes events to the HUD
        self.on_model_change = None  # the assistant resets its language model here after a model switch
        self.max_files = int(cfg["scan"]["max_files"])
        self.top_n = int(cfg["scan"]["top_n"])
        self.last_proposal: Proposal | None = None
        self.tools: dict[str, Tool] = {t.name: t for t in self._build()}
        self._add_plugins()

    def call(self, name: str, args: dict | None = None) -> ToolResult:
        """Run a tool by name with validated args; errors become a short text result."""
        tool = self.tools.get(name)
        if tool is None:
            return ToolResult(f"Unknown tool '{name}'.")
        try:
            clean = tool.schema(**(args or {})).model_dump(exclude_none=True)
            result = tool.func(**clean)
        except FileNotFoundError as exc:
            return ToolResult(f"Not found: {exc}")
        except Exception as exc:  # tool failures must never crash the chat
            log.exception("tool %s failed", name)
            return ToolResult(f"{name} failed: {exc}")
        if result.proposal is not None and result.proposal.status == "proposed":
            self.last_proposal = result.proposal
        return result

    def describe(self) -> list[dict]:
        """Public tool list with JSON schemas."""
        return [{"name": t.name, "description": t.description, "kind": t.kind,
                 "parameters": t.schema.model_json_schema()} for t in self.tools.values()]

    def _root(self, path: str | None) -> Path:
        if not path:
            return Path(self.cfg["scan"]["default_root"])
        p = Path(path.strip().strip('"'))
        if len(str(p)) == 2 and str(p).endswith(":"):
            p = Path(str(p) + "\\")
        return p

    def _build(self) -> list[Tool]:
        return [
            Tool("disk_usage", "What is using disk space: drive usage, biggest folders and files.", self.disk_usage,
                 params={"path": _PATH}),
            Tool("largest_files", "List the largest files in a folder.", self.largest_files,
                 params={"path": _PATH, "count": (int, None, "how many files (default 10)")}),
            Tool("find_junk", "Find junk: temp files, crash dumps, old installers. Read-only.", self.find_junk),
            Tool("clean_junk", "Propose moving junk files to the Recycle Bin (needs user approval).",
                 self.clean_junk, kind="propose"),
            Tool("find_duplicates", "Find duplicate files (same content) in a folder.", self.find_duplicates,
                 params={"path": _PATH}),
            Tool("find_old_files", "Find large files not modified for a long time.", self.find_old_files,
                 params={"path": _PATH, "days": (int, None, "minimum age in days (default from config)")}),
            Tool("search_files", "Find files on this PC by meaning, name, content or date, e.g. 'the invoice from "
                 "March'. Read-only; uses the file index.", self.search_files,
                 params={"query": (str, ..., "what to look for, in plain words"),
                         "count": (int, None, "how many results (default 5)")}),
            Tool("index_files", "Build or update the file search index in the background (read-only).",
                 self.index_files, params={"path": (str, None, "one folder to index (default: configured folders)")}),
            Tool("index_status", "Progress and size of the file search index.", self.index_status),
            Tool("set_reminder", "Set a reminder or timer; the time is in the text, e.g. 'remind me at 5 pm to call "
                 "the bank', 'in 20 minutes', 'every Monday at 9'.", self.set_reminder,
                 params={"text": (str, ..., "the full request including the time")}),
            Tool("list_reminders", "Upcoming reminders.", self.list_reminders),
            Tool("cancel_reminder", "Cancel a reminder by number or words.", self.cancel_reminder,
                 params={"target": (str, ..., "reminder number or words from it")}),
            Tool("snooze_reminder", "Snooze the reminder that just went off.", self.snooze_reminder,
                 params={"minutes": (int, None, "minutes (default 10)")}),
            Tool("add_note", "Save a note.", self.add_note, params={"text": (str, ..., "the note")}),
            Tool("find_notes", "Show or search saved notes.", self.find_notes,
                 params={"query": (str, None, "words to look for (omit for the latest notes)")}),
            Tool("delete_note", "Delete a note by number.", self.delete_note,
                 params={"id": (int, ..., "note number")}),
            Tool("add_todo", "Add an item to the to-do list (a due date in the text is understood).",
                 self.add_todo, params={"text": (str, ..., "the task")}),
            Tool("list_todos", "Show open to-do items.", self.list_todos),
            Tool("finish_todo", "Mark a to-do done, by number or words.", self.finish_todo,
                 params={"target": (str, ..., "to-do number or words from it")}),
            Tool("delete_todo", "Remove a to-do, by number or words.", self.delete_todo,
                 params={"target": (str, ..., "to-do number or words from it")}),
            Tool("focus_timer", "Pomodoro focus timer: start, stop or status.", self.focus_timer,
                 params={"action": (str, None, "'start' (default), 'stop' or 'status'"),
                         "minutes": (int, None, "length of a work block (default 25)")}),
            Tool("add_expense", "Record an expense, e.g. 'spent 200 on lunch'.", self.add_expense,
                 params={"text": (str, ..., "the sentence with the amount and what it was for")}),
            Tool("expense_summary", "How much was spent: today, this week, this month, or on a category.",
                 self.expense_summary, params={"text": (str, None, "the question, e.g. 'this month on food'")}),
            Tool("list_expenses", "Latest expenses.", self.list_expenses,
                 params={"text": (str, None, "optional period, e.g. 'this week'")}),
            Tool("delete_expense", "Delete an expense by number.", self.delete_expense,
                 params={"id": (int, ..., "expense number")}),
            Tool("add_journal", "Write an entry in the journal.", self.add_journal,
                 params={"text": (str, ..., "the entry")}),
            Tool("read_journal", "Read journal entries (latest, or a period like 'yesterday').", self.read_journal,
                 params={"text": (str, None, "optional period")}),
            Tool("prep_add_goal", "Start a preparation goal (exam, interview) with an optional date.",
                 self.prep_add_goal, params={"text": (str, ..., "e.g. 'start preparing for GATE by 15 March'")}),
            Tool("prep_add_topics", "Add topics to a preparation goal.", self.prep_add_topics,
                 params={"text": (str, ..., "e.g. 'add topics transformers, RAG and agents to GATE'")}),
            Tool("prep_log", "Log study time, e.g. 'I studied transformers for 45 minutes'.", self.prep_log,
                 params={"text": (str, ..., "the sentence with the topic and the duration")}),
            Tool("prep_mark", "Mark a preparation topic learned, in progress or revised.", self.prep_mark,
                 params={"text": (str, ..., "e.g. 'mark transformers as learned'")}),
            Tool("prep_status", "Preparation progress: percent done, days left, hours this week, streak.",
                 self.prep_status, params={"text": (str, None, "optional goal name")}),
            Tool("prep_next", "What to study next.", self.prep_next, params={"text": (str, None, "optional goal")}),
            Tool("clipboard_history", "What was copied recently (text), optionally matching some words.",
                 self.clipboard_history, params={"text": (str, None, "optional words to look for")}),
            Tool("clipboard_copy", "Put an earlier copied item back on the clipboard (1 = newest).",
                 self.clipboard_copy, params={"text": (str, None, "which item, e.g. 'item 3' or 'the second one'")}),
            Tool("clipboard_clear", "Forget the clipboard history.", self.clipboard_clear),
            Tool("convert_units", "Convert units: length, weight, volume, temperature, speed, area, time, data.",
                 self.convert_units, params={"text": (str, ..., "e.g. 'convert 5 km to miles'")}),
            Tool("calculate", "Do arithmetic or percentages, e.g. '15 percent of 2400'.", self.calculate,
                 params={"text": (str, ..., "the sum in words or symbols")}),
            Tool("organize_downloads", "Propose sorting loose files in Downloads into type folders (needs approval; "
                 "nothing is deleted; undo puts files back).", self.organize_downloads, kind="propose"),
            Tool("read_screen", "Read the text on the screen with OCR (the screenshot is not saved).",
                 self.read_screen, params={"to_clipboard": (bool, None, "also copy the text to the clipboard")}),
            Tool("vault_info", "Explain how passwords are kept safe (they are never handled in chat or voice).",
                 self.vault_info),
            *self._dev_tools(),
            Tool("web_search", "Search the internet (only when the user asks to search the web / google / look something "  # noqa: E501
                 "up online).", self.web_search, params={"query": (str, ..., "what to search for")}),
            Tool("read_page", "Read a web page from a link and summarize it.", self.read_page,
                 params={"text": (str, ..., "the request containing the https link")}),
            Tool("research", "Research a topic on the web in the background and save a cited report (also for "
                 "startup ideas).", self.research, params={"text": (str, ..., "the topic or request")}),
            Tool("research_status", "Progress of the research job.", self.research_status),
            Tool("research_stop", "Stop the running research job.", self.research_stop, llm=False),
            Tool("research_reports", "List saved research reports.", self.research_reports, llm=False),
            Tool("system_health", "CPU, RAM, disks, battery and uptime.", self.system_health),
            Tool("temperatures", "CPU/system temperatures if available.", self.temperatures),
            Tool("disk_health", "SMART / disk health status.", self.disk_health),
            Tool("startup_apps", "Programs that start with Windows.", self.startup_apps),
            Tool("top_processes", "Heaviest running processes.", self.top_processes,
                 params={"sort": (str, None, "'memory' (default) or 'cpu'")}),
            Tool("kill_process", "Propose ending a process by name or PID (needs user approval).",
                 self.kill_process, kind="propose", params={"target": (str, ..., "process name or PID")}),
        ]

    # ---- files ---------------------------------------------------------------------------------

    def disk_usage(self, path: str | None = None) -> ToolResult:
        d = files.disk_summary(self._root(path), self.top_n, self.max_files)
        drive = d["drive"]
        lines = [f"{d['root']}: {human_size(d['total_size'])} scanned; drive has {human_size(drive['free'])} free "
                 f"of {human_size(drive['total'])}. Biggest folders:"]
        lines += [f"  {i}. {human_size(f['size']):>9}  {f['name']}" for i, f in enumerate(d["folders"][:5], 1)]
        lines.append("Biggest files:")
        lines += [f"  {i}. {human_size(f['size']):>9}  {f['path']}" for i, f in enumerate(d["files"][:5], 1)]
        if d["files"]:
            d["spoken"] = f"{say_biggest(d['files'], d['root'])} The drive has {human_size(drive['free'])} free."
        if d["truncated"]:
            lines.append(f"(stopped after {d['scanned']} files; raise scan.max_files for a full scan)")
        return ToolResult("\n".join(lines), d)

    def largest_files(self, path: str | None = None, count: int | None = None) -> ToolResult:
        d = files.largest_files(self._root(path), count or self.top_n, self.max_files)
        lines = [f"Largest files in {d['root']}:"]
        lines += [f"  {i}. {human_size(f['size']):>9}  {f['path']}" for i, f in enumerate(d["files"], 1)]
        if d["files"]:
            d["spoken"] = say_biggest(d["files"], d["root"])
        return ToolResult("\n".join(lines) if d["files"] else f"No files found in {d['root']}.", d)

    def find_junk(self) -> ToolResult:
        d = files.find_junk(self.cfg, env=self.junk_env, max_files=self.max_files)
        if not d["files"]:
            return ToolResult("No junk found.", d)
        parts = [f"{c} {human_size(v['size'])}" for c, v in sorted(d["by_category"].items())]
        return ToolResult(f"Junk: {len(d['files'])} files, {human_size(d['total_size'])} ({', '.join(parts)}). "
                          "Say 'clean junk' for a dry run.", d)

    def clean_junk(self) -> ToolResult:
        d = files.find_junk(self.cfg, env=self.junk_env, max_files=self.max_files)
        prop = self.safety.propose_trash([f["path"] for f in d["files"]], reason="junk cleanup")
        return ToolResult(prop.summary(), d, prop)

    def find_duplicates(self, path: str | None = None) -> ToolResult:
        min_size = int(float(self.cfg["duplicates"]["min_mb"]) * MB)
        d = files.find_duplicates(self._root(path), min_size, self.max_files)
        if not d["groups"]:
            return ToolResult(f"No duplicates over {self.cfg['duplicates']['min_mb']} MB in {d['root']}.", d)
        lines = [f"{len(d['groups'])} duplicate groups, {human_size(d['wasted'])} wasted. Top:"]
        for g in d["groups"][:5]:
            lines.append(f"  {human_size(g['size']):>9} x{len(g['paths'])}  {g['paths'][0]}")
        return ToolResult("\n".join(lines), d)

    def find_old_files(self, path: str | None = None, days: int | None = None) -> ToolResult:
        opts = self.cfg["old_files"]
        d = files.find_old_files(self._root(path), days or opts["days"], int(float(opts["min_mb"]) * MB),
                                 self.max_files)
        if not d["files"]:
            return ToolResult(f"No files over {opts['min_mb']} MB older than {d['days']} days.", d)
        lines = [f"{d['count']} old files ({human_size(d['total_size'])}) untouched for {d['days']}+ days. Top:"]
        lines += [f"  {human_size(f['size']):>9}  {f['age_days']}d  {f['path']}" for f in d["files"][:5]]
        return ToolResult("\n".join(lines), d)

    # ---- file search ----------------------------------------------------------------------------

    def search_files(self, query: str, count: int | None = None) -> ToolResult:
        stats = self.rag.store.stats()
        running = self.rag.indexer.status()
        if stats["files"] + stats["skipped"] + stats["errors"] == 0:
            if running["running"]:
                return ToolResult(f"Still building the file index ({running['done']} of {running['total']} files "
                                  "so far). Ask again in a minute.", {"hits": []})
            return ToolResult("I haven't indexed your files yet. Say 'index my files' and I'll build the index in "
                              "the background.", {"hits": []})
        hits, info = self.rag.searcher.search(query, count)
        note = f" (Still indexing: {running['done']} of {running['total']} files.)" if running["running"] else ""
        if not hits:
            return ToolResult(f"No files matched '{query}'.{note}", {"hits": [], "info": info})
        folder = Path(hits[0].folder).name or hits[0].folder
        lines = [f"Best match: {hits[0].name} in {folder}." + note, f"Top {len(hits)}:"]
        for i, h in enumerate(hits, 1):
            when = datetime.fromtimestamp(h.mtime).strftime("%d %b %Y") if h.mtime else ""
            lines.append(f"  {i}. {h.name}  -  {h.folder}  ({when}, {human_size(h.size)})")
            if h.snippet:
                lines.append(f'       "{h.snippet}"')
        if info["relaxed"]:
            lines.append(f"(Nothing matched the {', '.join(info['relaxed'])} filter, so I ignored it.)")
        if not info["semantic"]:
            lines.append("(Keyword search only: the embedding model is not available.)")
        return ToolResult("\n".join(lines), {"hits": [h.__dict__ for h in hits], "info": info})

    def index_files(self, path: str | None = None) -> ToolResult:
        roots = None
        if path:
            folder = self._root(path)
            if not folder.is_dir():
                return ToolResult(f"Not a folder: {folder}")
            roots = [folder]
        if not self.rag.indexer.start(roots):
            return self.index_status()
        shown = ", ".join(str(r) for r in (roots or self.rag.indexer.roots()))
        return ToolResult(f"Indexing {shown} in the background. Search works while it runs; ask 'index status' "
                          "for progress.", self.rag.indexer.status())

    def index_status(self) -> ToolResult:
        s, p = self.rag.store.stats(), self.rag.indexer.status()
        if p["running"]:
            return ToolResult(f"Indexing: {p['done']} of {p['total']} files done; {s['files']} searchable so far.",
                              {**s, **p})
        done = f"Index: {s['files']} files searchable ({s['chunks']} passages)"
        if s["skipped"] or s["errors"]:
            done += f", {s['skipped']} name-only, {s['errors']} unreadable"
        if s["unembedded"]:
            done += f"; {s['unembedded']} passages still need the embedding model"
        last = (f" Last run: {p['summary']['new']} new, {p['summary']['updated']} updated, "
                f"{p['summary']['removed']} removed.") if p.get("summary") else ""
        return ToolResult(done + "." + last if s["files"] else "The file index is empty. Say 'index my files'.",
                          {**s, **p})

    # ---- reminders, notes, to-dos, focus timer ---------------------------------------------------

    def set_reminder(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.set_reminder(text))

    def list_reminders(self) -> ToolResult:
        return ToolResult(*self.prod.list_reminders())

    def cancel_reminder(self, target: str) -> ToolResult:
        return ToolResult(*self.prod.cancel_reminder(target))

    def snooze_reminder(self, minutes: int | None = None) -> ToolResult:
        return ToolResult(*self.prod.snooze(minutes))

    def add_note(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.add_note(text))

    def find_notes(self, query: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.find_notes(query))

    def delete_note(self, id: int) -> ToolResult:  # noqa: A002 - the tool parameter is called "id"
        return ToolResult(*self.prod.delete_note(id))

    def add_todo(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.add_todo(text))

    def list_todos(self) -> ToolResult:
        return ToolResult(*self.prod.list_todos())

    def finish_todo(self, target: str) -> ToolResult:
        return ToolResult(*self.prod.finish_todo(target))

    def delete_todo(self, target: str) -> ToolResult:
        return ToolResult(*self.prod.delete_todo(target))

    def focus_timer(self, action: str | None = None, minutes: int | None = None) -> ToolResult:
        return ToolResult(*self.prod.focus(action, minutes))

    # ---- expenses, journal, preparation tracker -----------------------------------------------------

    def add_expense(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.add_expense(text))

    def expense_summary(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.expense_summary(text or ""))

    def list_expenses(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.list_expenses(text or ""))

    def delete_expense(self, id: int) -> ToolResult:  # noqa: A002 - the tool parameter is called "id"
        return ToolResult(*self.prod.delete_expense(id))

    def add_journal(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.add_journal(text))

    def read_journal(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.read_journal(text or ""))

    def prep_add_goal(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.prep_add_goal(text))

    def prep_add_topics(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.prep_add_topics(text))

    def prep_log(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.prep_log(text))

    def prep_mark(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.prep_mark(text))

    def prep_status(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.prep_status(text or ""))

    def prep_next(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.prep_next(text or ""))

    # ---- clipboard, converters, organizer, screen ---------------------------------------------------

    def clipboard_history(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.clipboard_history(text or ""))

    def clipboard_copy(self, text: str | None = None) -> ToolResult:
        return ToolResult(*self.prod.clipboard_copy(text or ""))

    def clipboard_clear(self) -> ToolResult:
        return ToolResult(*self.prod.clipboard_clear())

    def convert_units(self, text: str) -> ToolResult:
        return ToolResult(*self.prod.convert_units(text))

    def calculate(self, text: str) -> ToolResult:
        reply, data = self.prod.calculate(text)
        return ToolResult(reply if data is None else f"{text.strip().rstrip('?=. ')} = {reply}", data)

    def organize_downloads(self) -> ToolResult:
        root = Path(self.cfg["junk"]["downloads_dir"])
        moves, left = plan_moves(root, self.cfg["organizer"])
        prop = self.safety.propose_move(moves, "organize downloads")
        if prop.status == "empty":
            return ToolResult(f"Your Downloads folder is already tidy ({left} files left alone: newer than "
                              f"{self.cfg['organizer']['min_age_hours']} h, or of an unknown type).", {"left": left})
        return ToolResult(prop.summary(), None, prop)

    def read_screen(self, to_clipboard: bool | None = None) -> ToolResult:
        from veda.rag.extract import Ocr
        from veda.tools.screen import read_screen

        self._ocr = getattr(self, "_ocr", None) or Ocr()
        try:
            text = read_screen(self._ocr)
        except Exception as exc:
            return ToolResult(f"I couldn't read the screen: {exc}")
        if not text:
            return ToolResult("I can't see any text on the screen right now.")
        note = ""
        if to_clipboard:
            note = " (copied to the clipboard)" if self.prod._backend().set_text(text) else " (couldn't copy it)"
        shown = text if len(text) <= 700 else text[:700].rstrip() + " ..."
        return ToolResult(f"Text on your screen{note}:\n{shown}", {"text": text})

    def vault_info(self) -> ToolResult:
        return ToolResult("I never handle passwords in chat or by voice, so they can't be spoken, logged or shown to "
                          "the language model. Use the encrypted vault in a terminal: 'python -m veda vault init' "
                          "once, then 'vault add <name>' and 'vault get <name>' (it copies the secret to your "
                          "clipboard for 20 seconds). You type the passphrase there; it is never stored.")

    # ---- automation: routines, Windows security, modes, plugins -----------------------------------------

    def _auto_tools(self) -> list[Tool]:
        a = self.auto
        txt = (str, ..., "what the user said")
        specs = [
            ("routine_briefing", "Give the morning briefing now.", a.briefing, {}, "read"),
            ("routine_weekly", "Write the weekly report now.", a.weekly, {}, "read"),
            ("routines_status", "Which scheduled routines are on and when they run.", a.routines_status, {}, "read"),
            ("routine_set", "Turn a scheduled routine on or off, or change its time.", a.routine_set, {"text": txt},
             "read"),
            ("defender_status", "Is Windows Defender on and up to date.", a.defender_status, {}, "read"),
            ("defender_scan", "Propose a Windows Defender quick scan.", a.defender_scan, {}, "propose"),
            ("update_check", "Check for pending Windows updates (background).", a.update_check, {}, "read"),
            ("modes_list", "List the mode profiles.", a.modes_list, {}, "read"),
            ("mode_switch", "Switch to a mode profile (coding, study, night, ...).", a.mode_switch, {"text": txt},
             "propose"),
            ("mode_off", "Leave the current mode.", a.mode_off, {}, "read"),
            ("plugins_list", "List installed plugins.", a.plugins_list, {}, "read"),
            ("ui_show", "Show a screen on the HUD (home, system, my day, dev, files, activity, control).",
             lambda text: self.show_screen(text), {"text": txt}, "read"),
            ("open_app", "Open a program: camera, Notepad, calculator, Paint, File Explorer, Settings, browser.",
             lambda text: apps.open_app(text, self.cfg.get("apps")), {"text": txt}, "read"),
            ("desktop", "Control the desktop: Camera video and photos, media keys, "
             "volume, minimize/maximize/close windows, screenshots, click a button by name, type text.",
             lambda text: desktop.run(text, compose=self._compose), {"text": txt}, "read"),
            ("file_read", "Read or summarize a file by name or path (text, PDF, Word, images by OCR).",
             lambda text: self.files.read_file(text), {"text": txt}, "read"),
            ("file_open", "Open a file or folder in its normal app.", lambda text: self.files.open_path(text), {"text": txt},  # noqa: E501
             "read"),
            ("file_list", "List what is in a folder (newest first).", lambda text: self.files.list_folder(text),
             {"text": txt}, "read"),
            ("file_create", "Create a new text file (never overwrites), optionally with some text in it.",
             lambda text: self.files.create_file(text), {"text": txt}, "read"),
            ("folder_create", "Create a new folder.", lambda text: self.files.create_folder(text), {"text": txt}, "read"),  # noqa: E501
            ("file_copy", "Copy a file into another folder.", lambda text: self.files.copy_file(text), {"text": txt},
             "read"),
            ("file_edit", "Add text to the end of a file, or replace its text (needs approval; keeps a backup).",
             lambda text: self.files.edit_file(text), {"text": txt}, "propose"),
            ("file_move", "Move a file to another folder (needs approval).", lambda text: self.files.move_file(text),
             {"text": txt}, "propose"),
            ("file_rename", "Rename a file (needs approval).", lambda text: self.files.rename_file(text), {"text": txt},
             "propose"),
            ("file_delete", "Delete a file to the Recycle Bin (needs approval).", lambda text: self.files.delete_file(text),  # noqa: E501
             {"text": txt}, "propose"),
            ("apps_running", "Which apps have a window open right now.", lambda: self.files.running_apps(), {}, "read"),
            ("apps_installed", "Which programs are installed.", lambda: self.files.installed_apps(), {}, "read"),
            ("app_close", "Politely close an app by name.", lambda text: self.files.close_app(text), {"text": txt}, "read"),  # noqa: E501
            ("open_any_app", "Open any app that is installed (found by name in the Start menu).",
             lambda text: apps.open_installed(text), {"text": txt}, "read"),
            ("open_site", "Open a website or search on one (YouTube, Maps, Wikipedia, GitHub, Gmail, Amazon...).",
             lambda text: sites.open_site(text), {"text": txt}, "read"),
            ("weather", "Weather now and today's outlook for a place.",
             lambda text: sites.weather(text, (self.cfg.get("weather") or {}).get("city", "")), {"text": txt}, "read"),
            ("history_recall", "What you and VEDA talked about: the last conversation, yesterday, or a topic.",
             lambda text: self.history.recall(text), {"text": txt}, "read"),
            ("history_clear", "Forget the saved conversation history.", lambda: self.history.forget(), {}, "read"),
            ("voice_switch", "Change VEDA's speaking voice (female, male, or a name) or list the voices.",
             lambda text: self.voice_switch(text), {"text": txt}, "read"),
            ("study_today", "Today's study plan: what to study and when.", self.study_today, {}, "read"),
            ("study_start", "Start studying: pick the current or next task from the plan and start a focus timer.",
             self.study.start, {}, "read"),
            ("study_done", "Tick off the current study task in the plan.", self.study.done, {}, "read"),
            ("study_topic_add", "Add your own study topic (name and minutes a day).", self.study.add_topic,
             {"text": txt}, "read"),
            ("study_topic_remove", "Remove one of your own study topics.", self.study.remove_topic, {"text": txt},
             "read"),
            ("study_topics", "List your own study topics.", self.study.list_topics, {}, "read"),
            ("study_plans", "List your study plans.", self.study.list_plans, {}, "read"),
            ("study_switch", "Switch to another study plan by name.", self.study.switch_plan, {"text": txt}, "read"),
            ("study_status", "Progress on the study plan.", self.study.status, {}, "read"),
            ("study_missed", "What is left from earlier study days (catch up).", self.study.missed, {}, "read"),
            ("study_quiz", "Ask one quiz question on a topic (or today's study topic).", self.coach.quiz, {"text": txt},
             "read"),
            ("study_answer", "Grade the answer to the quiz question.", self.coach.answer, {"text": txt}, "read"),
            ("study_reveal", "Give the answer to the quiz question.", self.coach.reveal, {}, "read"),
            ("study_score", "Quiz score and what to revise.", self.coach.score, {}, "read"),
            ("dictation_start", "Type everything said into the focused window until told to stop.",
             lambda: self.dictation.start(), {}, "read"),
            ("dictation_stop", "Stop dictation.", lambda: self.dictation.stop(), {}, "read"),
            ("clip_assist", "Summarize, translate, fix or explain the text on the clipboard.", self.clip_assist,
             {"text": txt}, "read"),
            ("explain_screen", "Read the screen and explain what is on it (errors included).", self.explain_screen,
             {"text": txt}, "read"),
            ("good_morning", "Good morning: weather, study plan and the day's briefing.", self.good_morning, {}, "read"),  # noqa: E501
            ("fun_joke", "Tell a joke.", lambda: (self.fun.joke(), None), {}, "read"),
            ("fun_wisdom", "Share a word of wisdom.", lambda: (self.fun.wisdom(), None), {}, "read"),
            ("fun_motivate", "Give a pep talk.", lambda: (self.fun.motivate(), None), {}, "read"),
            ("persona_switch", "Change how VEDA talks: like a friend, or formal like Jarvis.",
             lambda text: (self.fun.switch_style(text), None), {"text": txt}, "read"),
        ]
        return [Tool(name, desc, self._wrap(fn), kind=kind, llm=False, params={k: v for k, v in params.items()})
                for name, desc, fn, params, kind in specs]

    def _ask(self, system: str, user: str) -> str | None:
        from veda.web import llm

        return llm.chat(self.cfg, system, user, num_predict=260)

    def _plan_topic(self) -> str:
        task = self.study_plan.pick()
        if task:
            return f"{task.get('track', '')} {task.get('task', '')}".strip()
        names = [t.get("name", "") for t in self.study_plan.topics.list()] if getattr(self.study_plan, "topics", None) else []  # noqa: E501
        return names[0] if names else ""

    def clip_assist(self, text: str) -> tuple[str, Any]:
        from veda.productivity.assist import clip_assist

        return clip_assist(text, self._ask, desktop.get_clipboard, desktop.set_clipboard)

    def explain_screen(self, text: str) -> tuple[str, Any]:
        from veda.productivity.assist import explain_screen
        from veda.rag.extract import Ocr
        from veda.tools.screen import read_screen

        self._ocr = getattr(self, "_ocr", None) or Ocr()
        try:
            seen = read_screen(self._ocr)
        except Exception as exc:
            return f"I couldn't read the screen: {exc}", None
        return explain_screen(seen, self._ask, text)

    def good_morning(self) -> tuple[str, Any]:
        """Greeting, weather, today's study and the usual briefing, in one go."""
        parts = []
        hour = datetime.now().hour
        parts.append("Good morning" if hour < 12 else "Hello" if hour < 18 else "Good evening")
        try:
            wx = sites.weather("weather", (self.cfg.get("weather") or {}).get("city", ""))[0]
            if wx and "couldn't" not in wx.lower():
                parts.append(wx.strip())
        except Exception as exc:  # offline: the rest of the briefing is still useful
            log.info("morning weather unavailable: %s", exc)
        try:
            if self.study_plan.load() is not None:
                parts.append(self.study.today()[0])
        except Exception as exc:
            log.info("morning study plan unavailable: %s", exc)
        try:
            fn = self.auto.routines.briefing_fn
            parts.extend(fn()["lines"] if fn else [])  # the briefing's own lines (its greeting is replaced by ours)
        except Exception as exc:
            log.info("morning briefing unavailable: %s", exc)
        text = " ".join(p.rstrip(".") + "." for p in parts if p)
        return text, {"screen": "home"}

    def _compose(self, request: str) -> str | None:
        """Have the local model write the text for "write a letter to my manager in notepad"."""
        from veda.web import llm

        return llm.chat(self.cfg, "You write text for the user to paste into a document. Output only the text itself: "
                        "no preface, no markdown, plain sentences, under 180 words.", f"Write {request}.", num_predict=320)  # noqa: E501

    def voice_switch(self, text: str) -> tuple[str, Any]:
        ctl = getattr(self, "voice_ctl", None)  # the speaker, attached by the voice pipeline
        if ctl is None:
            return "My voice isn't running right now, so there is nothing to change.", None
        return ctl.switch(text)

    def study_today(self) -> tuple[str, Any]:
        """The study plan file if you have one, otherwise the preparation tracker's suggestion."""
        if self.study_plan.load() is not None:
            return self.study.today()
        r = self.prep_next()
        return r.text, r.data

    def show_screen(self, text: str) -> tuple[str, Any]:
        from veda.api.panels import screen_from_text

        screen = screen_from_text(text)
        if screen is None:
            return "Which screen? Home, system, my day, dev, files, activity or control.", None
        if self.ui_event:
            self.ui_event({"type": "navigate", "screen": screen})
        return f"Showing the {'my day' if screen == 'day' else screen} screen.", {"screen": screen}

    @staticmethod
    def _wrap(fn):
        def run(**kwargs) -> ToolResult:
            out = fn(**kwargs)
            return ToolResult(out[0], out[1] if len(out) > 1 else None, out[2] if len(out) > 2 else None)

        return run

    def _add_plugins(self) -> None:
        for t in self._auto_tools():
            self.tools[t.name] = t
        for pt in self.auto.plugin_tools:
            if pt.name in self.tools:
                self.auto.plugin_problems.append(f"{pt.plugin}: a built-in tool is called '{pt.name}'")
                continue
            self.tools[pt.name] = Tool(pt.name, pt.description, self._plugin_runner(pt), params=pt.params)
        self.plugin_names = {p.name for p in self.auto.plugin_tools if p.name in self.tools}

    @staticmethod
    def _plugin_runner(pt):
        def run(**kwargs) -> ToolResult:
            out = pt.func(**kwargs)
            if isinstance(out, tuple):
                return ToolResult(str(out[0]), out[1] if len(out) > 1 else None)
            return ToolResult(str(out))

        return run

    def plugin_intent(self, text: str):
        """A plugin whose trigger matches what was said: (tool name, args) or None."""
        t = self.auto.plugin_match(text)
        if t is None or t.name not in self.tools:
            return None
        first = next((k for k, (typ, _d, _h) in t.params.items() if typ is str), None)
        return t.name, ({first: text} if first else {})

    # ---- web and research -------------------------------------------------------------------------

    def web_search(self, query: str) -> ToolResult:
        return ToolResult(*self.web.web_search(query))

    def read_page(self, text: str) -> ToolResult:
        return ToolResult(*self.web.read_page(text))

    def research(self, text: str) -> ToolResult:
        return ToolResult(*self.web.research(text))

    def research_status(self) -> ToolResult:
        return ToolResult(*self.web.research_status())

    def research_stop(self) -> ToolResult:
        return ToolResult(*self.web.research_stop())

    def research_reports(self) -> ToolResult:
        return ToolResult(*self.web.research_reports())

    # ---- developer mode -------------------------------------------------------------------------

    def _dev_tools(self) -> list[Tool]:
        text = (str, None, "what the user said, or the project / model name")
        need = (str, ..., "what the user said")
        d = self.dev
        specs = [
            ("dev_projects", "List your projects and the active one.", d.projects_list, {}, "read"),
            ("dev_add_project", "Register a project folder.", d.project_add, {"text": need}, "read"),
            ("dev_switch_project", "Make a project active (optionally open it in VS Code).", d.project_switch,
             {"text": need}, "read"),
            ("dev_remember", "Remember a note or decision about a project.", d.project_remember,
             {"text": need}, "read"),
            ("dev_project_info", "Stack, notes and git state of a project.", d.project_info,
             {"text": text}, "read"),
            ("dev_status", "Git status of the active project.", d.status, {"text": text}, "read"),
            ("dev_checkpoint", "Save a git checkpoint (snapshot) of the project.", d.checkpoint,
             {"text": text}, "read"),
            ("dev_restore", "Propose restoring the latest checkpoint.", d.restore, {"text": text}, "propose"),
            ("dev_commit", "Propose committing the changes.", d.commit, {"text": text}, "propose"),
            ("dev_push", "Propose pushing commits to the remote.", d.push, {"text": text}, "propose"),
            ("dev_tests", "Run the project's tests.", d.tests, {"text": text}, "read"),
            ("dev_explain", "Explain an error (last failed run, clipboard or pasted text).", d.explain,
             {"text": text}, "read"),
            ("dev_standup", "Summary of recent commits across projects.", d.standup, {"text": text}, "read"),
            ("dev_readme", "Draft a README for the project (saved as README.draft.md).", d.readme,
             {"text": text}, "read"),
            ("models_list", "Installed Ollama models.", d.models_list, {}, "read"),
            ("models_benchmark", "Measure how fast each local model is on this PC.", d.models_benchmark,
             {"text": text}, "read"),
            ("models_switch", "Propose switching the brain model.", d.models_switch, {"text": need}, "propose"),
            ("models_pull", "Propose downloading a model.", d.models_pull, {"text": need}, "propose"),
            ("dev_assist", "Propose asking the coding assistant to change the project.", d.assist, {"text": need},
             "propose"),
        ]
        tools = []
        for name, desc, fn, params, kind in specs:
            tools.append(Tool(name, desc, self._dev_call(fn), kind=kind, params=dict(params), llm=False))
        return tools

    @staticmethod
    def _dev_call(fn):
        def call(text: str | None = None) -> ToolResult:
            text_, data, prop = fn(text) if text is not None else fn() if not _takes_text(fn) else fn("")
            return ToolResult(text_, data, prop)

        return call

    # ---- health / system -----------------------------------------------------------------------

    def system_health(self) -> ToolResult:
        s = health.snapshot()
        disks = ", ".join(f"{d['mount']} {d['percent']:.0f}%" for d in s["disks"])
        text = f"CPU {s['cpu_percent']:.0f}%, RAM {s['ram']['percent']:.0f}%, disks {disks}"
        if s["battery"]:
            b = s["battery"]
            text += f", battery {b['percent']}%{' (charging)' if b['plugged'] else ''}"
        text += f", up {str(timedelta(seconds=s['uptime_sec'])).split('.')[0]}."
        return ToolResult(text, s)

    def temperatures(self) -> ToolResult:
        t = health.temperatures()
        if not t["available"]:
            return ToolResult(f"Temperatures {t['note']}.", t)
        return ToolResult("Temps: " + ", ".join(f"{s['name']} {s['celsius']}C" for s in t["sensors"]), t)

    def disk_health(self) -> ToolResult:
        s = health.smart_status()
        if not s["available"]:
            return ToolResult(f"Disk health {s['note']}.", s)
        return ToolResult("Disk health: " + ", ".join(f"{d['name']} {d['health']}" for d in s["disks"]), s)

    def startup_apps(self) -> ToolResult:
        apps = health.startup_apps()
        if not apps:
            return ToolResult("No startup apps found.", apps)
        lines = [f"{len(apps)} startup apps:"] + [f"  {a['name']}  ({a['source']})" for a in apps[:15]]
        return ToolResult("\n".join(lines), apps)

    def top_processes(self, sort: str | None = None) -> ToolResult:
        key = "cpu" if (sort or "").lower() == "cpu" else "memory"
        procs = system.top_processes(key, self.top_n)
        fmt = (lambda p: f"{p['cpu']:.0f}%") if key == "cpu" else (lambda p: human_size(p["memory"]))
        lines = [f"Top by {key}:"] + [f"  {fmt(p):>9}  {p['name']} (PID {p['pid']})" for p in procs]
        return ToolResult("\n".join(lines), procs)

    def kill_process(self, target: str) -> ToolResult:
        hits = system.find_processes(target)
        if not hits:
            return ToolResult(f"No running process matches '{target}'.", [])
        if len(hits) > 1:
            listing = ", ".join(f"{h['name']} PID {h['pid']}" for h in hits[:6])
            return ToolResult(f"{len(hits)} matches: {listing}. Say 'kill <PID>' to pick one.", hits)
        prop = self.safety.propose_kill(hits[0]["pid"])
        return ToolResult(prop.summary(), hits, prop)
