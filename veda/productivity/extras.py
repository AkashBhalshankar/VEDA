"""Words for clipboard history, conversions, the calculator and screen reading (mixed into `Productivity`)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from veda.productivity.store import FMT
from veda.tools import convert as conv

_I = re.IGNORECASE
_NTH = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": 1, "latest": 1, "previous": 2,
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def _shorten(text: str, width: int = 70) -> str:
    one = re.sub(r"\s+", " ", text).strip()
    return one if len(one) <= width else one[: width - 1].rstrip() + "..."


def which_item(text: str) -> int | None:
    """'copy item 3', 'the second one', 'paste the last thing I copied' -> 1-based position (newest = 1)."""
    m = re.search(r"\b(?:item|number|no\.?|#)\s*(\d+)\b|\b(\d+)(?:st|nd|rd|th)\b", text, _I)
    if m:
        return int(m.group(1) or m.group(2))
    for word, n in _NTH.items():
        if re.search(rf"\b{word}\b", text, _I):
            return n
    m = re.search(r"\b(\d+)\b", text)
    return int(m.group(1)) if m else None


class ExtraActions:
    """Needs `self.clips` (ClipboardHistory), `self.clipboard` (backend or a loader), `self.cfg`, `self.now`."""

    clips: Any
    cfg: dict
    now: Any

    def _backend(self) -> Any:
        if self.clipboard is None:
            from veda.productivity.clip import WinClipboard

            self.clipboard = WinClipboard()
        return self.clipboard

    # ---- clipboard --------------------------------------------------------------------------

    def clipboard_history(self, text: str = "") -> tuple[str, Any]:
        query = re.sub(r"\b(show|list|find|search|what|did|i|copy|copied|my|the|in|clipboard|history|for|recent|"
                       r"recently|about|with|have|that|me|a|an|is|was|were|last)\b", " ", text, flags=_I)
        query = re.sub(r"\s+", " ", query).strip(" ?.!,")
        rows = self.clips.recent(8, query)
        if not rows:
            if not self.cfg["clipboard"].get("enabled", True):
                return "Clipboard history is turned off (clipboard.enabled in veda.yaml).", []
            return (f"Nothing in your clipboard history about '{query}'." if query else
                    "Your clipboard history is empty so far."), []
        head = f"Clipboard history{f' matching {query!r}' if query else ''} (newest first):"
        lines = [head]
        for i, r in enumerate(rows, 1):
            when = datetime.strptime(r["ts"], FMT).strftime("%a %H:%M")
            lines.append(f"  {i}. {when}  {_shorten(r['text'])}")
        lines.append("Say 'copy item 2 again' to put one back on the clipboard.")
        return "\n".join(lines), rows

    def clipboard_copy(self, text: str = "") -> tuple[str, Any]:
        n = which_item(text) or 1
        rows = self.clips.recent(max(n, 1))
        if len(rows) < n:
            return f"I only remember {len(rows)} copied item{'s' if len(rows) != 1 else ''}.", None
        item = rows[n - 1]
        if not self._backend().set_text(item["text"]):
            return "I couldn't reach the clipboard just now. Try again.", None
        return f"Copied item {n} back to the clipboard: {_shorten(item['text'], 50)}", item

    def clipboard_clear(self) -> tuple[str, Any]:
        n = self.clips.clear()
        return (f"Cleared {n} item{'s' if n != 1 else ''} from your clipboard history." if n else
                "Your clipboard history was already empty."), {"cleared": n}

    # ---- conversions and arithmetic ---------------------------------------------------------

    def convert_units(self, text: str) -> tuple[str, Any]:
        answer = conv.convert(text)
        return (answer, None) if answer else ("I can convert length, weight, volume, temperature, speed, area, time "
                                              "and data sizes. Try: 'convert 5 km to miles'.", None)

    def calculate(self, text: str) -> tuple[str, Any]:
        answer = conv.calculate(text)
        if answer is None:
            return "I couldn't work that out. Try plain arithmetic like '15 percent of 2400' or '12 * (3 + 4)'.", None
        return f"{answer}", {"result": answer}
