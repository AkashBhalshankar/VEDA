"""What VEDA says for automation: routines, Windows security checks, mode profiles, plugins. Returns (text, data,
proposal) like the other action classes."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from veda.auto import winsec
from veda.auto.macros import Macros
from veda.auto.modes import Modes
from veda.auto.plugins import PluginTool, load_plugins
from veda.auto.routines import Routines

log = logging.getLogger("veda.auto")
Reply = tuple[str, Any, Any]
_I = re.IGNORECASE


class AutoActions:
    def __init__(self, cfg: dict, safety: Any, prod: Any = None, routines: Routines | None = None,
                 modes: Modes | None = None, run=None, notify=None, taken: set[str] | None = None):
        self.cfg, self.safety, self.notify = cfg, safety, notify
        self.routines = routines or Routines(cfg)
        self.modes = modes or Modes(cfg, prod)
        self.macros = Macros(cfg)
        self.run = run or winsec.run_powershell
        self.updates_text = ""
        self._checking = threading.Event()
        folder = (cfg.get("plugins") or {}).get("dir")
        enabled = (cfg.get("plugins") or {}).get("enabled", True)
        self.plugin_tools, self.plugin_problems = (load_plugins(Path(folder) if folder else None, taken or set())
                                                   if enabled else ([], []))
        for op, fn, undo in (("defender_scan", self._do_scan, None), ("mode_switch", self._do_mode, None)):
            safety.register_task(op, fn, undo)

    # ---- routines ---------------------------------------------------------------------------------

    def briefing(self) -> Reply:
        return self.routines.briefing_text(), None, None

    def weekly(self) -> Reply:
        return self.routines.run("weekly_report", announce=False), None, None

    def routines_status(self) -> Reply:
        return self.routines.status(), None, None

    def routine_set(self, text: str) -> Reply:
        return self.routines.configure(text), None, None

    # ---- Windows security -------------------------------------------------------------------------

    def defender_status(self) -> Reply:
        text, data = winsec.defender_status(self.run)
        return text, data, None

    def defender_scan(self) -> Reply:
        prop = self.safety.propose_task(
            "defender_scan", "run a Windows Defender quick scan.", {},
            ["Starts Defender's own quick scan in the background (a few minutes, slows the PC a little).",
             "Nothing is deleted by me; Defender decides what to do with threats."])
        return prop.summary(), None, prop

    def _do_scan(self, d: dict) -> tuple[bool, str, Any]:
        def work() -> None:
            ok, text = winsec.quick_scan(self.run)
            if self.notify:
                self.notify(text)

        threading.Thread(target=work, name="veda-defender-scan", daemon=True).start()
        return True, "The Defender quick scan has started. I'll tell you when it finishes.", None

    def update_check(self) -> Reply:
        if self._checking.is_set():
            return "I'm already checking Windows Update.", None, None
        self._checking.set()

        def work() -> None:
            try:
                text, _ = winsec.pending_updates(self.run)
                self.updates_text = text
                if self.notify:
                    self.notify(text)
            finally:
                self._checking.clear()

        threading.Thread(target=work, name="veda-update-check", daemon=True).start()
        return "Checking Windows Update in the background (it can take a minute). I'll tell you what I find.", None, None  # noqa: E501

    # ---- modes ------------------------------------------------------------------------------------

    def modes_list(self) -> Reply:
        names = self.modes.names()
        if not names:
            return "No modes are set up. Add some under `modes:` in veda.yaml.", None, None
        lines = ["Modes:"] + [f"  {n}: {'; '.join(self.modes.describe(n))}" for n in names]
        if self.modes.active:
            lines.append(f"Active now: {self.modes.active}.")
        return "\n".join(lines), {"modes": names}, None

    def mode_switch(self, text: str) -> Reply:
        name = self.modes.find(text)
        if name is None:
            names = ", ".join(self.modes.names()) or "none set up"
            return f"I don't know that mode. I have: {names}.", None, None
        if self.modes.profiles[name].get("close"):  # closing programs can lose unsaved work: ask first
            prop = self.safety.propose_task("mode_switch", f"switch to {name.replace('-', ' ')} mode.", {"name": name},
                                            [f"Will {x}." for x in self.modes.describe(name)])
            return prop.summary(), None, prop
        return self.modes.apply(name), {"mode": name}, None

    def _do_mode(self, d: dict) -> tuple[bool, str, Any]:
        return True, self.modes.apply(d["name"]), None

    def mode_off(self) -> Reply:
        return self.modes.off(), None, None

    # ---- plugins ----------------------------------------------------------------------------------

    def plugins_list(self) -> Reply:
        if not self.plugin_tools and not self.plugin_problems:
            return ("No plugins installed. Put a .py file in the plugins folder (see plugins/README.md) and restart "
                    "VEDA."), None, None
        lines = ["Plugins:"] + [f"  {t.name} ({t.plugin}): {t.description[:70]}" for t in self.plugin_tools]
        lines += [f"  skipped - {p}" for p in self.plugin_problems]
        return "\n".join(lines), None, None

    def plugin_match(self, text: str) -> PluginTool | None:
        for t in self.plugin_tools:
            if any(trig.search(text) for trig in t.triggers):
                return t
        return None
