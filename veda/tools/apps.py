"""Open a Windows program by voice. Only names on a fixed list (plus your own in veda.yaml `apps:`) can be started,
so a spoken or typed sentence can never run an arbitrary command."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from typing import Any

# spoken name -> (what to launch, how to say it). Launch strings are Windows URIs or program names.
APPS: dict[str, tuple[str, str]] = {
    "camera": ("microsoft.windows.camera:", "the Camera"),
    "notepad": ("notepad.exe", "Notepad"),
    "calculator": ("calc.exe", "the Calculator"),
    "paint": ("mspaint.exe", "Paint"),
    "file explorer": ("explorer.exe", "File Explorer"),
    "settings": ("ms-settings:", "Settings"),
    "task manager": ("taskmgr.exe", "Task Manager"),
    "snipping tool": ("ms-screenclip:", "the Snipping Tool"),
    "voice recorder": ("ms-callrecording:", "the Voice Recorder"),
    "terminal": ("wt.exe", "Windows Terminal"),
    "command prompt": ("cmd.exe", "Command Prompt"),
    "powershell": ("powershell.exe", "PowerShell"),
    "edge": ("msedge.exe", "Edge"),
    "browser": ("msedge.exe", "the browser"),
    "chrome": ("chrome.exe", "Chrome"),
    "excel": ("excel.exe", "Excel"),
    "powerpoint": ("powerpnt.exe", "PowerPoint"),
    "vs code": ("code", "VS Code"),
    "downloads": ("shell:Downloads", "your Downloads folder"),
    "photos": ("ms-photos:", "Photos"), "sticky notes": ("ms-stickynotes:", "Sticky Notes"),
    "calendar": ("outlookcal:", "the Calendar"), "mail": ("outlookmail:", "Mail"), "clock": ("ms-clock:", "the Clock"),
    "maps": ("bingmaps:", "Maps"), "store": ("ms-windows-store:", "the Microsoft Store"), "spotify": ("spotify:", "Spotify"),  # noqa: E501
    "whatsapp": ("whatsapp:", "WhatsApp"), "wordpad": ("write.exe", "WordPad"), "magnifier": ("magnify.exe", "the Magnifier"),  # noqa: E501
    "on-screen keyboard": ("osk.exe", "the on-screen keyboard"), "character map": ("charmap.exe", "Character Map"),
    "xbox": ("xbox:", "Xbox"), "documents": ("shell:Personal", "your Documents folder"),
    "desktop folder": ("shell:Desktop", "your Desktop folder"),
}
ALIASES = {
    "webcam": "camera", "cam": "camera", "calc": "calculator", "explorer": "file explorer",
    "visual studio code": "vs code", "vscode": "vs code", "code editor": "vs code", "cmd": "command prompt",
    "windows terminal": "terminal", "microsoft edge": "edge", "web browser": "browser", "snip": "snipping tool",
    "screenshot tool": "snipping tool", "ms excel": "excel", "ms paint": "paint", "recorder": "voice recorder",
    "text editor": "notepad",
}

_NAMES = sorted(set(APPS) | set(ALIASES), key=len, reverse=True)
APP_RE = r"\b(" + "|".join(re.escape(n) for n in _NAMES) + r")\b"
_OPEN_RE = re.compile(r"\b(open|launch|start|run|bring up|fire up|switch on|turn on)\b", re.I)


def find_app(text: str, extra: dict | None = None) -> str | None:
    """The app a sentence asks for ("open camera to record my video" -> "camera"), or None."""
    low = (text or "").lower()
    for name in sorted(set(extra or {}), key=len, reverse=True):
        if re.search(r"\b" + re.escape(name.lower()) + r"\b", low):
            return name.lower()
    m = re.search(APP_RE, low)
    if not m:
        return None
    name = m.group(1)
    return ALIASES.get(name, name)


def is_open_request(text: str, extra: dict | None = None) -> bool:
    return bool(_OPEN_RE.search(text or "")) and find_app(text, extra) is not None


def launch_windows(target: str) -> None:
    if target.startswith("shell:"):
        subprocess.Popen(["explorer.exe", target])  # noqa: S603, S607
    elif ":" in target and not target.endswith((".exe", ".com")) and not os.path.isabs(target):
        os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606  (URI such as ms-settings:)
    else:
        subprocess.Popen([target], shell=False)  # noqa: S603


def find_start_app(name: str, runner: Callable[..., Any] = subprocess.run) -> tuple[str, str] | None:
    """An installed app whose Start-menu name contains `name`: (display name, app id), or None."""
    safe = re.sub(r"[^\w .+-]", "", name or "").strip()
    if len(safe) < 2:
        return None
    script = (f"Get-StartApps | Where-Object {{ $_.Name -like '*{safe}*' }} | Select-Object -First 8 | "
              "ForEach-Object { $_.Name + '|' + $_.AppID }")
    try:
        out = runner(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=20).stdout  # noqa: E501
    except (OSError, subprocess.SubprocessError):
        return None
    options = [tuple(line.split("|", 1)) for line in out.splitlines() if "|" in line]
    if not options:
        return None
    junk = re.compile(r"\b(docs?|help|helper|uninstall|readme|manual|website|release notes|license)\b", re.I)
    return min(options, key=lambda o: (bool(junk.search(o[0])), o[0].lower() != name.lower(), len(o[0])))  # plain apps first  # noqa: E501


def open_installed(text: str, runner: Callable[..., Any] = subprocess.run,
                   launcher: Callable[[str], None] = launch_windows) -> tuple[str, dict | None]:
    """"open VLC": start any app that is in your Start menu (nothing else, no commands)."""
    name = re.sub(r"\b(please|can you|could you|open|launch|start|run|the|my|app|application|program)\b", " ", text or "", flags=re.I)  # noqa: E501
    name = re.sub(r"\s+", " ", name).strip(" .,?!")
    if not name:
        return "Which app should I open?", None
    found = find_start_app(name, runner)
    if found is None:
        return f"I couldn't find an app called {name} on this PC.", None
    shown, app_id = found
    try:
        launcher("shell:AppsFolder\\" + app_id)
    except Exception as exc:
        return f"I couldn't open {shown}: {exc}", {"app": shown, "ok": False}
    return f"Opening {shown}.", {"app": shown, "ok": True}


def open_app(text: str, extra: dict | None = None,
             launcher: Callable[[str], None] = launch_windows) -> tuple[str, dict | None]:
    """Start the program named in `text`. Returns (reply, data)."""
    name = find_app(text, extra)
    if name is None:
        return ("I can open the camera, Notepad, calculator, Paint, File Explorer, Settings, Task Manager, "
                "the browser, VS Code and more. Which one?"), None
    target, said = (extra or {}).get(name) and ((extra or {})[name], name) or APPS[name]
    try:
        launcher(target)
    except Exception as exc:  # program not installed, blocked by policy, ...
        return f"I couldn't open {said}: {exc}", {"app": name, "ok": False}
    return f"Opening {said}.", {"app": name, "ok": True}
