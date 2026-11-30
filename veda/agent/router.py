"""Rule-based intent router: common commands are answered without calling the (slow, CPU-only) LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Intent:
    name: str
    args: dict = field(default_factory=dict)


_I = re.IGNORECASE
# Order matters: first match wins.
_RULES: list[tuple[str, re.Pattern]] = [
    ("undo", re.compile(r"^\W*(please\s+)?(undo|revert|restore)\b", _I)),
    ("confirm_again", re.compile(r"\bconfirm again\b|\byes,?\s+really\b|\bi'?m sure\b", _I)),
    ("confirm", re.compile(r"^\W*(yes|yeah|yep|ok(ay)?|sure|go ahead|do it|confirm(ed)?|approve[d]?)\b", _I)),
    ("smalltalk:greeting", re.compile(
        r"^\W*(hi|hello|hey|hai|yo|namaste|namaskaram|good (morning|afternoon|evening))\W*(there|veda)?\W*$", _I)),
    ("smalltalk:how_are_you", re.compile(
        r"\bhow (are|r) (you|u)\b|\bhow'?re you\b|^\W*what'?s up\W*(veda)?\W*$|\bhow'?s it going\b"
        r"|\bhow is it going\b", _I)),
    ("smalltalk:who", re.compile(r"\bwho are you\b|\bwhat('?s| is) your name\b", _I)),
    ("smalltalk:keep_listening", re.compile(
        r"\b(keep listening|stay awake|stay with me|let'?s (talk|chat)|talk to me|keep talking|listen to me|"
        r"conversation mode)\b", _I)),
    ("smalltalk:mute", re.compile(
        r"\bmute (yourself|your mic|the mic|the microphone|the assistant)\b|^\W*(please )?mute( now)?(\W+veda)?\W*$|"
        r"\bgo (on )?mute\b|\bturn (off|the mic off) (the )?(mic|microphone)\b", _I)),
    ("smalltalk:thanks", re.compile(r"^\W*(thanks|thank you|thx|thank u)\b(\W+(veda|so much|a lot))*\W*$", _I)),
    ("smalltalk:bye", re.compile(
        r"^\W*(bye|good ?bye|see you|good night|that'?s all|thanks?,? that'?s all|go to sleep|sleep now|"
        r"stop listening)\b(\W+veda)?\W*$", _I)),
    ("smalltalk:feeling", re.compile(r"\bi'?m (so |very |really )?(tired|bored|sad|stressed|exhausted|sleepy)\b", _I)),
    ("cancel", re.compile(r"^\W*(no|nope|cancel|stop|don'?t|never\s?mind|abort)\b", _I)),
    ("clean_junk", re.compile(
        r"\b(clean|clear|delete|remove|empty|free up)\b.*\b(junk|jump|chunk|june|temp|temporary|cache|space)\b",
                              _I)),
    ("find_junk", re.compile(r"\bjunk\b|\b(temp|temporary) files\b|\bremovable files\b", _I)),
    ("find_duplicates", re.compile(r"\bduplicat", _I)),
    ("find_old_files", re.compile(r"\bold (files|stuff)\b|\bunused files\b|\bnot (used|opened|touched)\b", _I)),
    ("largest_files", re.compile(r"\b(largest|biggest|huge|large)\b.*\bfiles?\b", _I)),
    ("disk_health", re.compile(r"\bsmart\b|\b(disk|drive|ssd|hdd) health\b", _I)),
    ("disk_usage", re.compile(
        r"\b(what'?s|what is|who'?s)\b.*\beating\b|\beating\b.*\b(disk|disc|space|storage|drive)\b"
        r"|\b(disk|disc|storage|drive)\b.*\b(usage|full|space)\b"
        r"|\bwhat'?s?\b.*\b(taking|using|hogging)\b.*\b(space|disk|disc|storage)\b|\bfree space\b"
        r"|\b(disk|disc) usage\b", _I)),
    ("temperatures", re.compile(r"\btemperatures?\b|\btemps\b|\bhow hot\b|\boverheat", _I)),
    ("startup_apps", re.compile(r"\bstart\s?up\b|\bboot (apps|programs)\b", _I)),
    ("kill_process", re.compile(
        r"\b(kill|terminate|force[- ]close|end (process|task))\s+(process\s+)?(?P<target>[\w.\- ]+?)\s*[.!?]*$", _I)),
    ("top_processes", re.compile(
        r"\bprocess(es)?\b|\btask manager\b|\bwhat'?s?\b.*\b(using|eating|hogging)\b.*\b(memory|ram|cpu)\b"
        r"|\b(top|heavy|heaviest) (apps|programs)\b", _I)),
    ("index_status", re.compile(
        r"\b(index|indexing)\b.*\b(status|progress|done|finished|ready|how far)\b|\bhow (far|many files)\b.*\bindex",
        _I)),
    ("index_files", re.compile(
        r"^\W*(please\s+)?(re-?)?index\b|\b(update|rebuild|refresh|build|start)\b.*\b(file )?(search )?index\b|"
        r"\bindex (my|the|all)\b", _I)),
    # after the PC rules above, so "find what's eating my disk" is still a disk question; before system_health,
    # so "find the status report" is a file search
    ("search_files", re.compile(
        r"^\W*(please\s+)?(can you\s+|could you\s+)?(find|search( for)?|look for|locate|"
        r"where (is|are|was|did i (put|save|keep|store)))\b(?!\s+out\b)|"
        r"\bi need (the|my|a)\b.*\b(file|document|pdf)\b", _I)),
    ("system_health", re.compile(
        r"\bhealth\b|\bstatus\b|\bhow\b.*\b(pc|computer|laptop|system|machine)\b"
        r"|\b(cpu|ram|memory|battery|uptime)\b",
        _I)),
    ("help", re.compile(r"^\W*(help|what can you do|commands)\W*$", _I)),
]

_PATH_RE = re.compile(r"\"([^\"]+)\"|'([A-Za-z]:\\[^']*)'|([A-Za-z]:\\[^\s\"'?,]*)", _I)
_DRIVE_RE = re.compile(r"\b([A-Za-z]):?\s+drive\b|\bdrive\s+([A-Za-z]):?(?=\W|$)|\b([A-Za-z]):(?=\s|$|[?.!,])", _I)
_DAYS_RE = re.compile(r"\b(\d{1,5})\s*days?\b", _I)


def extract_path(text: str) -> str | None:
    """Pull a folder out of the text: a quoted path, C:\\something, or 'D drive'."""
    m = _PATH_RE.search(text)
    if m:
        return next(g for g in m.groups() if g)
    m = _DRIVE_RE.search(text)
    if m:
        return next(g for g in m.groups() if g).upper() + ":\\"
    return None


def route(text: str) -> Intent | None:
    """Return the matching intent, or None to hand the text to the LLM."""
    text = (text or "").strip()
    if not text:
        return None
    for name, pattern in _RULES:
        m = pattern.search(text)
        if not m:
            continue
        if name in ("confirm", "cancel") and len(text.split()) > 6:
            continue  # "ok, what's eating my disk?" is a question, not an approval
        args: dict = {}
        if name in ("disk_usage", "largest_files", "find_duplicates", "find_old_files"):
            path = extract_path(text)
            if path:
                args["path"] = path
        if name == "find_old_files":
            days = _DAYS_RE.search(text)
            if days:
                args["days"] = int(days.group(1))
        if name == "search_files":
            args["query"] = text
        if name == "index_files":
            path = extract_path(text)
            if path:
                args["path"] = path
        if name == "top_processes" and re.search(r"\bcpu\b", text, _I):
            args["sort"] = "cpu"
        if name == "kill_process":
            args["target"] = m.group("target").strip()
        if name.startswith("smalltalk:"):
            name, args["kind"] = name.split(":", 1)
        return Intent(name, args)
    return None
