"""Tool registry: every capability is a named tool with a typed schema, a function and a brief text result.

Read-only tools return facts; "propose" tools create a Safety proposal and never change anything themselves.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, create_model

from veda.safety import Proposal, Safety, human_size
from veda.tools import files, health, system

log = logging.getLogger("veda.registry")
MB = 1024**2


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
    params: dict[str, tuple[type, Any, str]] = field(default_factory=dict)

    @property
    def schema(self) -> type[BaseModel]:
        """Pydantic model of the parameters (used for the LLM tool schema and validation)."""
        fields = {name: (typ | None, Field(default=default, description=desc))
                  for name, (typ, default, desc) in self.params.items()}
        return create_model(f"{self.name}_args", **fields)


_PATH = (str, None, "folder to scan, e.g. D:\\ (default: home folder)")


class Registry:
    """Builds the tool set bound to a config and a Safety instance."""

    def __init__(self, cfg: dict, safety: Safety, junk_env: dict | None = None):
        self.cfg, self.safety, self.junk_env = cfg, safety, junk_env
        self.max_files = int(cfg["scan"]["max_files"])
        self.top_n = int(cfg["scan"]["top_n"])
        self.last_proposal: Proposal | None = None
        self.tools: dict[str, Tool] = {t.name: t for t in self._build()}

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
        if d["truncated"]:
            lines.append(f"(stopped after {d['scanned']} files; raise scan.max_files for a full scan)")
        return ToolResult("\n".join(lines), d)

    def largest_files(self, path: str | None = None, count: int | None = None) -> ToolResult:
        d = files.largest_files(self._root(path), count or self.top_n, self.max_files)
        lines = [f"Largest files in {d['root']}:"]
        lines += [f"  {i}. {human_size(f['size']):>9}  {f['path']}" for i, f in enumerate(d["files"], 1)]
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
