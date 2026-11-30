"""Desktop control by voice: press keys, click buttons by name, run the Camera, control media, volume and windows.

Everything is a fixed action that a spoken sentence selects. A sentence can never run a shell command; buttons are found
through Windows UI Automation (the same names a screen reader reads), so no screen scraping or mouse guessing.
"""

from __future__ import annotations

import ctypes
import re
import time
from collections.abc import Callable
from typing import Any

# virtual-key codes
VK = {"win": 0x5B, "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "space": 0x20,
      "pgup": 0x21, "pgdn": 0x22, "left": 0x25, "up": 0x26, "down": 0x28, "right": 0x27, "prtsc": 0x2C,
      "d": 0x44, "l": 0x4C, "m": 0x4D, "r": 0x52, "g": 0x47, "f11": 0x7A,
      "mute": 0xAD, "vol_down": 0xAE, "vol_up": 0xAF, "next": 0xB0, "prev": 0xB1, "stop": 0xB2, "play": 0xB3}
_EXTENDED = {0x25, 0x26, 0x27, 0x28, 0x5B, 0x21, 0x22, 0x2C, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}


def send_keys(*chords: tuple[str, ...]) -> None:
    """Press each chord (e.g. ("win", "d")) in turn."""
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for chord in chords:
        codes = [VK[k] if k in VK else ord(k.upper()) for k in chord]  # letters are their own key codes
        for c in codes:
            user32.keybd_event(c, 0, 1 if c in _EXTENDED else 0, 0)
        for c in reversed(codes):
            user32.keybd_event(c, 0, (1 if c in _EXTENDED else 0) | 2, 0)
        time.sleep(0.05)


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _MouseInput(ctypes.Structure):  # only here so the union has its real size
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),  # noqa: E501
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _InputUnion(ctypes.Union):
    _fields_ = [("ki", _KeyboardInput), ("mi", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _InputUnion)]


_UNICODE, _KEYUP, _RETURN, _TAB = 0x0004, 0x0002, 0x0D, 0x09


def _key_events(text: str) -> list[tuple[int, int, int]]:
    """(virtual key, unicode unit, flags) for every key press and release needed to type `text`."""
    events: list[tuple[int, int, int]] = []
    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            events += [(_RETURN, 0, 0), (_RETURN, 0, _KEYUP)]
        elif ch == "\t":
            events += [(_TAB, 0, 0), (_TAB, 0, _KEYUP)]
        else:
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):  # characters outside the basic plane are two UTF-16 units
                unit = int.from_bytes(data[i:i + 2], "little")
                events += [(0, unit, _UNICODE), (0, unit, _UNICODE | _KEYUP)]
    return events


def type_text(text: str, send: Callable[[list[tuple[int, int, int]]], None] | None = None, pause: float = 0.012) -> None:  # noqa: E501
    """Type into whatever has focus with SendInput (any language, newlines as Enter), in small batches so slow apps keep up."""  # noqa: E501
    events = _key_events(text)
    sender = send or _send_input
    for i in range(0, len(events), 16):
        sender(events[i:i + 16])
        time.sleep(pause)


def _send_input(events: list[tuple[int, int, int]]) -> None:
    arr = (_Input * len(events))()
    for slot, (vk, unit, flags) in zip(arr, events, strict=True):
        slot.type = 1  # INPUT_KEYBOARD
        slot.u.ki = _KeyboardInput(vk, unit, flags, 0, None)
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_Input))  # type: ignore[attr-defined]


def _clip_open() -> bool:
    from ctypes import wintypes

    u32 = ctypes.windll.user32  # type: ignore[attr-defined]
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    for _ in range(15):
        if u32.OpenClipboard(None):
            return True
        time.sleep(0.03)
    return False


def get_clipboard() -> str | None:
    """The text on the clipboard ("" if there is none, None if it could not be opened)."""
    from ctypes import wintypes

    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    u32.GetClipboardData.restype = ctypes.c_void_p
    k32.GlobalLock.restype, k32.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    del wintypes
    if not _clip_open():
        return None
    try:
        handle = u32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ""
        ptr = k32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k32.GlobalUnlock(handle)
    finally:
        u32.CloseClipboard()


def set_clipboard(text: str) -> bool:
    from ctypes import wintypes

    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32  # type: ignore[attr-defined]
    u32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    k32.GlobalAlloc.restype, k32.GlobalAlloc.argtypes = ctypes.c_void_p, [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalLock.restype, k32.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not _clip_open():
        return False
    try:
        u32.EmptyClipboard()
        data = (text + "\0").encode("utf-16-le")
        handle = k32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        ptr = k32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        k32.GlobalUnlock(handle)
        u32.SetClipboardData(13, handle)
        return True
    finally:
        u32.CloseClipboard()


def paste_text(text: str, keys: Callable[..., None] | None = None, get: Callable[[], str | None] = get_clipboard,
               put: Callable[[str], bool] = set_clipboard, pause: float = 0.7) -> bool:
    """Put `text` into whatever has focus by pasting it (reliable for any length and language), then give your own
    clipboard back. Key-by-key typing dropped and repeated letters in the new Notepad, so VEDA does not rely on it."""
    press = keys or send_keys
    saved = get()
    if not put(text):
        return False
    try:
        press(("ctrl", "v"))
        time.sleep(pause)  # the app must read the clipboard before it is put back
    finally:
        if saved is not None:
            put(saved)
    return True


# ---- finding and pressing buttons through UI Automation --------------------------------------------------------------

_CLICKABLE = ("ButtonControl", "ToggleButtonControl", "MenuItemControl", "TabItemControl", "ListItemControl",
              "CheckBoxControl", "RadioButtonControl", "HyperlinkControl", "SplitButtonControl")


class Ui:
    """A thin wrapper over the `uiautomation` package (imported lazily: Windows only)."""

    def __init__(self) -> None:
        import uiautomation as auto

        self.auto = auto

    def window(self, title: str | None = None):
        auto = self.auto
        if title:
            w = auto.WindowControl(searchDepth=1, SubName=title)
            return w if w.Exists(1) else None
        fg = auto.GetForegroundControl()
        return fg.GetTopLevelControl() if fg else None

    def windows(self, title: str) -> list[Any]:
        """Every top-level window whose title contains `title` (so a new one can be told apart from yours)."""
        return [w for w in self.auto.GetRootControl().GetChildren()
                if w.ControlTypeName == "WindowControl" and title.lower() in (w.Name or "").lower()]

    def activate(self, win) -> None:
        try:
            win.SetActive()
        except Exception:
            win.SetFocus()

    def text_of(self, win) -> str:
        for kind in ("DocumentControl", "EditControl"):
            try:
                ctl = getattr(win, kind)()
                if ctl.Exists(1):
                    return ctl.GetValuePattern().Value
            except Exception:
                continue
        return ""

    def buttons(self, win) -> list[Any]:
        found: list[Any] = []

        def walk(c, depth=0):
            for ch in c.GetChildren():
                if ch.ControlTypeName in _CLICKABLE and (ch.Name or "").strip():
                    found.append(ch)
                if depth < 9:
                    walk(ch, depth + 1)
        walk(win)
        return found

    def press(self, control) -> None:
        for pattern in ("GetInvokePattern", "GetTogglePattern", "GetSelectionItemPattern"):
            try:
                p = getattr(control, pattern)()
            except Exception:
                p = None
            if p is not None:
                (getattr(p, "Invoke", None) or getattr(p, "Toggle", None) or p.Select)()
                return
        control.Click()


def match_button(buttons: list[Any], wanted: list[str]) -> Any | None:
    """First button whose name contains any wanted phrase (earlier phrases win; exact beats partial)."""
    for phrase in wanted:
        p = phrase.lower()
        exact = [b for b in buttons if b.Name.strip().lower() == p]
        if exact:
            return exact[0]
        part = [b for b in buttons if p in b.Name.lower()]
        if part:
            return part[0]
    return None


# ---- the camera ----------------------------------------------------------------------------------------------------

CAMERA_BUTTONS = {
    "record": ["Take video", "Start video"],
    "photo": ["Take photo"],
    "photo_mode": ["Switch to photo mode"],
    "video_mode": ["Switch to video mode"],
    "pause": ["Pause video recording", "Pause"],
    "resume": ["Resume video recording", "Resume"],
    "stop": ["Stop taking video", "Stop"],
}

_WORDS = {"record": "Recording started.", "photo": "Photo taken.", "pause": "Recording paused.",
          "resume": "Recording resumed.", "stop": "Recording stopped and saved to your Camera Roll."}


class Desktop:
    def __init__(self, ui: Any = None, keys: Callable[..., None] = send_keys, typer: Callable[[str], None] = type_text,
                 launcher: Callable[[str], None] | None = None, sleep: Callable[[float], None] = time.sleep):
        self._ui, self.keys, self.sleep = ui, keys, sleep
        self.typer = typer if typer is not type_text else (lambda t: paste_text(t, keys=self.keys))  # paste: typing drops letters  # noqa: E501
        if launcher is None:
            from veda.tools.apps import launch_windows
            launcher = launch_windows
        self.launcher = launcher

    @property
    def ui(self):
        if self._ui is None:
            self._ui = Ui()
        return self._ui

    # -- camera --
    def camera(self, action: str) -> tuple[str, dict | None]:
        win = self.ui.window("Camera")
        if win is None:
            if action in ("pause", "resume", "stop"):
                return "The camera isn't open, so nothing is recording.", None
            self.launcher("microsoft.windows.camera:")
            for _ in range(20):
                self.sleep(0.5)
                win = self.ui.window("Camera")
                if win is not None:
                    self.sleep(1.5)  # let the buttons appear
                    break
            if win is None:
                return "I started the Camera but its window didn't appear.", None
        buttons = self.ui.buttons(win)
        if action == "record" and match_button(buttons, CAMERA_BUTTONS["record"]) is None:
            sw = match_button(buttons, CAMERA_BUTTONS["video_mode"])  # in photo mode: switch first
            if sw is not None:
                self.ui.press(sw)
                self.sleep(1.0)
                buttons = self.ui.buttons(win)
        if action == "photo" and match_button(buttons, CAMERA_BUTTONS["photo"]) is None:
            sw = match_button(buttons, CAMERA_BUTTONS["photo_mode"])
            if sw is not None:
                self.ui.press(sw)
                self.sleep(1.0)
                buttons = self.ui.buttons(win)
        target = match_button(buttons, CAMERA_BUTTONS[action])
        if target is None:
            if action in ("pause", "resume", "stop"):
                return "I don't see a recording in progress in the Camera.", None
            return "The Camera is open but I couldn't find that button.", None
        self.ui.press(target)
        return _WORDS[action], {"app": "camera", "action": action}

    # -- writing in an app (Notepad): always a brand-new window, never one that already holds your text --
    def write_in(self, app: str, title: str, program: str, text: str, label: str) -> tuple[str, dict | None]:
        before = {w.NativeWindowHandle for w in self.ui.windows(title)}
        self.launcher(program)
        fresh = None
        for _ in range(24):
            self.sleep(0.5)
            fresh = next((w for w in self.ui.windows(title) if w.NativeWindowHandle not in before), None)
            if fresh is not None:
                break
        if fresh is None:
            return f"I started {label} but its new window didn't appear, so I wrote nothing.", None
        self.sleep(1.0)  # let the editor finish loading before pasting into it
        self.ui.activate(fresh)
        self.sleep(0.4)
        if not paste_text(text, keys=self.keys):
            return f"I opened {label} but couldn't paste the text (the clipboard was busy).", {"app": app, "ok": False}
        got = self.ui.text_of(fresh)
        ok = len(got.strip()) >= 0.8 * len(text.strip()) if got else True  # an editor that hides its text cannot be checked  # noqa: E501
        said = f"Done, I wrote it in {label}." if ok else f"I pasted it into {label}, but I couldn't confirm it all arrived."  # noqa: E501
        return said, {"app": app, "chars": len(text), "ok": ok}

    # -- any window --
    def click(self, label: str) -> tuple[str, dict | None]:
        win = self.ui.window()
        if win is None:
            return "I can't see a window to click in.", None
        target = match_button(self.ui.buttons(win), [label])
        if target is None:
            return f"I couldn't find a button called {label} in this window.", None
        self.ui.press(target)
        return f"Pressed {target.Name}.", {"clicked": target.Name}

    def close_window(self) -> tuple[str, dict | None]:
        win = self.ui.window()
        if win is None or "veda" in (win.Name or "").lower():
            return "I won't close my own window. Click on the one you want closed first.", None
        name = win.Name
        win.GetWindowPattern().Close()
        return f"Closing {name or 'the window'}.", {"closed": name}

    # -- keyboard shortcuts --
    def shortcut(self, key: str) -> tuple[str, dict | None]:
        spec = SHORTCUTS[key]
        self.keys(*spec[0])
        return spec[1], {"shortcut": key}

    def type(self, text: str) -> tuple[str, dict | None]:
        self.typer(text)
        return f"Typed it: {text}", {"typed": text}


SHORTCUTS: dict[str, tuple[tuple[tuple[str, ...], ...], str]] = {
    "play_pause": ((("play",),), "Done."), "next": ((("next",),), "Next one."), "prev": ((("prev",),), "Going back."),
    "stop_media": ((("stop",),), "Stopped."),
    "vol_up": ((("vol_up",),) * 5, "Volume up."), "vol_down": ((("vol_down",),) * 5, "Volume down."),
    "mute": ((("mute",),), "Done, toggled the sound."),
    "minimize": ((("win", "down"),), "Minimized."), "maximize": ((("win", "up"),), "Maximized."),
    "snap_left": ((("win", "left"),), "Snapped to the left."), "snap_right": ((("win", "right"),), "Snapped to the right."),  # noqa: E501
    "show_desktop": ((("win", "d"),), "Showing the desktop."), "switch": ((("alt", "tab"),), "Switched."),
    "lock": ((("win", "l"),), "Locking the PC."), "screenshot": ((("win", "prtsc"),), "Screenshot saved in Pictures, "
                                                                 "Screenshots."),
    "screen_record": ((("win", "alt", "r"),), "Toggled the screen recording."),
    "scroll_down": ((("pgdn",),), "Scrolling down."), "scroll_up": ((("pgup",),), "Scrolling up."),
    "fullscreen": ((("f11",),), "Toggled full screen."), "enter": ((("enter",),), "Done."),
}

# ---- understanding the sentence ------------------------------------------------------------------------------------

_I = re.IGNORECASE


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, _I) is not None


NOTEPAD = r"(?:notepad|note pad|text editor)"
LITERAL_VERBS = {"type", "jot down", "note down", "write down", "put", "dictate"}


def parse_write(text: str) -> dict | None:
    """"open notepad and write a letter to my manager" -> {app, verb, what, compose}. None if it is not about writing in
    Notepad. `compose` is True when VEDA should write the text itself ("write a letter..."), False for words to copy."""
    t = (text or "").strip()
    verbs = r"(write|type|jot down|note down|write down|put|draft|compose|dictate)"
    m = re.search(rf"\b{verbs}\b\s+(?P<what>.+?)\s+(?:in|on|into|using|with)\s+(?:the\s+|a\s+|my\s+)?{NOTEPAD}\b", t, _I | re.S)  # noqa: E501
    if m is None:
        m = re.search(rf"\b{NOTEPAD}\b.*?\b{verbs}\b\s+(?P<what>.+)$", t, _I | re.S)
    if m is None:
        return None
    verb, what = m.group(1).lower(), m.group("what").strip().strip("\"'").strip()
    what = re.sub(r"^(?:that|this|the following|down)\b[\s:,-]*", "", what, flags=_I).strip(" :,")
    if not what:
        return None
    quoted = bool(re.search(r"\"[^\"]+\"|'[^']+'", m.group("what")))
    compose = (not quoted and verb not in LITERAL_VERBS and bool(re.match(r"(?:a|an|some|the|my)\s+\w+", what, _I))
               and not re.match(r"(?:my name|the (?:time|date))", what, _I))
    return {"app": "notepad", "verb": verb, "what": what, "compose": compose}


def classify(text: str) -> tuple[str, str] | None:
    """Map a spoken sentence to (kind, argument), or None. Kinds: camera, shortcut, click, close, type, write."""
    t = (text or "").strip()
    if parse_write(t):
        return "write", t
    m = re.match(r"^\W*(?:please\s+)?(?:type|dictate)\s+(.+)$", t, _I)
    if m:
        return "type", m.group(1).strip()
    m = re.match(r"^\W*(?:please\s+)?(?:click|press|tap|hit)(?:\s+on)?(?:\s+the)?\s+(.+?)(?:\s+button)?\W*$", t, _I)  # noqa: E501
    if m and not _has(r"^(record|play|pause|stop)\b", m.group(1)):
        return "click", m.group(1).strip()
    cam = _has(r"\b(camera|webcam)\b", t) or _has(r"\b(video|recording|record|selfie|photo|picture)\b", t)
    screen = _has(r"\bscreen\b", t)
    if _has(r"\b(take|capture|grab)\b.*\b(screenshot|screen shot|screen capture)\b|\bscreenshot\b", t):
        return "shortcut", "screenshot"
    if screen and _has(r"\b(record|recording)\b", t):
        return "shortcut", "screen_record"
    if _has(r"\b(take|click|snap|capture)\b.*\b(photo|picture|selfie|pic)\b", t):
        return "camera", "photo"
    if cam and _has(r"\b(pause)\b", t) and _has(r"\b(recording|video|camera|record)\b", t):
        return "camera", "pause"
    if cam and _has(r"\b(resume|continue|unpause)\b", t) and _has(r"\b(recording|video|camera|record)\b", t):
        return "camera", "resume"
    if cam and _has(r"\b(stop|end|finish|save|done)\b", t) and _has(r"\b(recording|video|record|camera)\b", t):
        return "camera", "stop"
    if _has(r"\b(start|begin|take|make|record|capture|shoot)\b.*\b(video|recording|record|vlog)\b|\brecord (me|myself|my (video|self|face))\b", t):  # noqa: E501
        return "camera", "record"
    if _has(r"\b(volume|sound|audio)\b.*\b(up|increase|higher|raise|louder)\b|\b(louder|turn it up|increase the volume)\b", t):  # noqa: E501
        return "shortcut", "vol_up"
    if _has(r"\b(volume|sound|audio)\b.*\b(down|decrease|lower|reduce|quieter)\b|\b(quieter|turn it down)\b", t):
        return "shortcut", "vol_down"
    if _has(r"\b(mute|unmute)\b.*\b(volume|sound|audio|speakers?|laptop|pc)\b|\b(volume|sound)\b.*\bmute\b", t):
        return "shortcut", "mute"
    if _has(r"\b(next|skip)\b.*\b(song|track|video|music)\b|\bnext (song|track)\b", t):
        return "shortcut", "next"
    if _has(r"\b(previous|last|go back)\b.*\b(song|track)\b|\bprevious (song|track)\b", t):
        return "shortcut", "prev"
    if _has(r"\b(play|pause|resume)\b.*\b(music|song|media|track|playback|video|it)\b|^\W*(pause|resume|play)\W*$", t):
        return "shortcut", "play_pause"
    if _has(r"\b(minimi[sz]e)\b", t):
        return "shortcut", "minimize"
    if _has(r"\b(maximi[sz]e)\b", t):
        return "shortcut", "maximize"
    if _has(r"\bsnap\b.*\bleft\b|\bleft side\b", t):
        return "shortcut", "snap_left"
    if _has(r"\bsnap\b.*\bright\b|\bright side\b", t):
        return "shortcut", "snap_right"
    if _has(r"\bshow (the )?desktop\b|\bminimi[sz]e (all|everything)\b", t):
        return "shortcut", "show_desktop"
    if _has(r"\b(switch|change)\b.*\b(window|app)\b|\balt tab\b", t):
        return "shortcut", "switch"
    if _has(r"\block\b.*\b(pc|computer|laptop|screen|windows)\b|\block it\b", t):
        return "shortcut", "lock"
    if _has(r"\bscroll down\b|\bpage down\b", t):
        return "shortcut", "scroll_down"
    if _has(r"\bscroll up\b|\bpage up\b", t):
        return "shortcut", "scroll_up"
    if _has(r"\bfull ?screen\b", t):
        return "shortcut", "fullscreen"
    if _has(r"\bclose\b.*\b(this|the|that)\b.*\b(window|app|program|tab)\b|\bclose (it|this)\b", t):
        return "close", ""
    return None


def run(text: str, desk: Desktop | None = None,
        compose: Callable[[str], str | None] | None = None) -> tuple[str, dict | None]:
    desk = desk or Desktop()
    found = classify(text)
    if found is None:
        return "I didn't catch what to do on the desktop. Try 'record a video', 'volume up' or 'minimize'.", None
    kind, arg = found
    try:
        if kind == "camera":
            return desk.camera(arg)
        if kind == "shortcut":
            return desk.shortcut(arg)
        if kind == "click":
            return desk.click(arg)
        if kind == "close":
            return desk.close_window()
        if kind == "write":
            return write_in_notepad(desk, arg, compose)
        return desk.type(arg)
    except Exception as exc:  # UI Automation or keyboard unavailable (locked screen, permission, missing package)
        return f"I couldn't do that on the desktop: {exc}", {"ok": False}


def write_in_notepad(desk: Desktop, text: str, compose: Callable[[str], str | None] | None) -> tuple[str, dict | None]:
    """Open a NEW Notepad window and write in it: your words as they are, or text VEDA writes for "write a letter..."."""  # noqa: E501
    job = parse_write(text) or {}
    body = job.get("what", "")
    if job.get("compose"):
        written = compose(body) if compose else None
        if not written:
            return "I couldn't write that just now, because my language model isn't reachable.", None
        body = written.strip()
    return desk.write_in("notepad", "Notepad", "notepad.exe", body, "Notepad")
