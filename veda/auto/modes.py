"""Mode profiles: one command opens your apps, closes distractions, starts a focus block and mutes the mic."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable

import psutil

log = logging.getLogger("veda.modes")


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def launch(target: str) -> None:
    """Open a web link or start a program. The target comes from your own veda.yaml profile, never from chat."""
    if re.match(r"https?://", target, re.I):
        os.startfile(target)  # noqa: S606 - opens in the default browser
        return
    found = shutil.which(target)
    if found and found.lower().endswith((".cmd", ".bat")):
        subprocess.Popen(["cmd", "/c", found], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # noqa: S603
    elif found:
        subprocess.Popen([found])  # noqa: S603
    else:
        os.startfile(target)  # noqa: S606 - Windows "App Paths" (e.g. spotify, chrome)


def close_matching(names: list[str], ps=psutil) -> list[str]:
    """Ask programs to end by name (terminate, not kill). Returns the names that were running."""
    wanted = {n.lower().removesuffix(".exe") for n in names}
    closed = set()
    for proc in ps.process_iter(["name"]):
        try:
            pname = (proc.info["name"] or "").lower().removesuffix(".exe")
            if pname in wanted:
                proc.terminate()
                closed.add(pname)
        except (ps.NoSuchProcess, ps.AccessDenied):
            continue
    return sorted(closed)


class Modes:
    def __init__(self, cfg: dict, prod=None, set_muted: Callable[[bool], None] | None = None,
                 opener: Callable[[str], None] = launch, closer: Callable[[list[str]], list[str]] = close_matching):
        self.profiles = {norm(k): v for k, v in (cfg.get("modes") or {}).items()}
        self.prod, self.set_muted, self.opener, self.closer = prod, set_muted, opener, closer
        self.active: str | None = None

    def names(self) -> list[str]:
        return sorted(self.profiles)

    def find(self, text: str) -> str | None:
        low = norm(text)
        for n in sorted(self.profiles, key=len, reverse=True):
            if n in low or n.replace("-", "") in low.replace("-", ""):
                return n
        return None

    def describe(self, name: str) -> list[str]:
        p = self.profiles[name]
        out = []
        if p.get("open"):
            out.append("open " + ", ".join(str(x) for x in p["open"]))
        if p.get("close"):
            out.append("close " + ", ".join(str(x) for x in p["close"]) + " (save your work first)")
        if p.get("focus_minutes"):
            out.append(f"start a {p['focus_minutes']}-minute focus timer")
        if p.get("mute"):
            out.append("mute my microphone")
        if p.get("unmute"):
            out.append("turn my microphone on")
        return out or ["just switch the label"]

    def apply(self, name: str) -> str:
        p = self.profiles[name]
        done = []
        for target in p.get("open") or []:
            try:
                self.opener(str(target))
                done.append(f"opened {target}")
            except Exception as exc:  # a missing app must not stop the rest of the mode
                done.append(f"could not open {target} ({str(exc)[:40]})")
        if p.get("close"):
            closed = self.closer([str(c) for c in p["close"]])
            done.append("closed " + ", ".join(closed) if closed else "nothing to close")
        if p.get("focus_minutes") and self.prod is not None:
            self.prod.focus("start", int(p["focus_minutes"]))
            done.append(f"started a {p['focus_minutes']}-minute focus timer")
        if self.set_muted and (p.get("mute") or p.get("unmute")):
            self.set_muted(bool(p.get("mute")))
            done.append("microphone muted" if p.get("mute") else "microphone on")
        self.active = name
        say = p.get("say") or f"{name.replace('-', ' ').title()} mode is on."
        return say + (" (" + "; ".join(done) + ")" if done else "")

    def off(self) -> str:
        was, self.active = self.active, None
        if self.set_muted:
            self.set_muted(False)
        if self.prod is not None and was:
            try:
                self.prod.focus("stop")
            except Exception:  # no focus block was running
                log.debug("no focus block to stop")
        return f"{was.replace('-', ' ').title()} mode is off." if was else "No mode was on."
