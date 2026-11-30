"""Plugins: drop a Python file into `plugins/` to add a skill. Plugins are your own code and run with your rights.

A plugin file defines TOOLS = [{"name": ..., "description": ..., "func": callable, "params": {...}, "triggers": [...]}]
  params   {"city": (str, "Hyderabad", "city name")}  -> (type, default or ... for required, help text)
  triggers optional regex strings: when one matches what you said, the tool runs without the language model
  func     returns text, or (text, data)
"""

from __future__ import annotations

import importlib.util
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("veda.plugins")


@dataclass
class PluginTool:
    name: str
    description: str
    func: Any
    params: dict = field(default_factory=dict)
    triggers: list[re.Pattern] = field(default_factory=list)
    plugin: str = ""


def load_plugins(folder: Path | None, taken: set[str]) -> tuple[list[PluginTool], list[str]]:
    """(tools, problems). A broken plugin is skipped with a message; it never stops VEDA."""
    tools: list[PluginTool] = []
    problems: list[str] = []
    if not folder or not Path(folder).is_dir():
        return tools, problems
    for file in sorted(Path(folder).glob("*.py")):
        if file.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"veda_plugin_{file.stem}", file)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for raw in getattr(mod, "TOOLS", []):
                name = str(raw["name"])
                if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", name):
                    problems.append(f"{file.name}: tool name '{name}' must be lowercase letters, digits, underscores")
                elif name in taken or any(t.name == name for t in tools):
                    problems.append(f"{file.name}: a tool called '{name}' already exists")
                elif not callable(raw.get("func")):
                    problems.append(f"{file.name}: tool '{name}' has no func")
                else:
                    tools.append(PluginTool(name, str(raw.get("description", name)), raw["func"],
                                            dict(raw.get("params") or {}),
                                            [re.compile(t, re.I) for t in raw.get("triggers") or []], file.name))
        except Exception as exc:  # syntax error, missing import, bad regex...
            log.warning("plugin %s failed to load: %s", file.name, exc)
            problems.append(f"{file.name}: {type(exc).__name__}: {str(exc)[:80]}")
    return tools, problems
