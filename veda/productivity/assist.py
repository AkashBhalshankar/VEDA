"""Small voice helpers: dictation into any window, explain the screen, work on what you copied."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

Ask = Callable[[str, str], "str | None"]  # (system prompt, user text) -> the model's answer, None if unreachable

STOP_DICTATION = re.compile(r"^\W*(?:ok(?:ay)?\W+|please\W+)?(?:stop|end|finish|exit|cancel)\W+(?:the\W+)?dictat\w*\W*$|"  # noqa: E501
                            r"^\W*(?:i'?m|i am)\W+done\W+(?:dictating|typing)\W*$", re.I)
NEW_LINE = re.compile(r"\s*\bnew (line|paragraph)\b[.,]?\s*", re.I)


def dictated(text: str) -> str:
    """What gets typed for a spoken chunk: "new line" / "new paragraph" become real line breaks."""
    out = NEW_LINE.sub(lambda m: "\n\n" if m.group(1).lower() == "paragraph" else "\n", text.strip())
    return out + (" " if out and not out.endswith("\n") else "")


class Dictation:
    """While on, everything you say is typed into the window that has focus, until "stop dictation"."""

    def __init__(self, paste: Callable[[str], bool] | None = None):
        self.active = False
        self.chars = 0
        self._paste = paste

    def start(self) -> tuple[str, Any]:
        self.active, self.chars = True, 0
        return ("Dictation is on. Click where you want the words, then just talk. "
                "Say 'new line' for a line break and 'stop dictation' when you're done."), {"dictation": True}

    def stop(self) -> tuple[str, Any]:
        was, self.active = self.active, False
        return ("Dictation is off." if was else "Dictation wasn't on."), {"dictation": False, "chars": self.chars}

    def feed(self, text: str) -> tuple[str, str | None, Any]:
        """(reply text, intent, data) for one spoken chunk while dictating."""
        if STOP_DICTATION.match(text):
            reply, data = self.stop()
            return reply, "dictation_stop", data
        chunk = dictated(text)
        if not chunk.strip():
            return "", "dictation_text", {"spoken": ""}
        paste = self._paste
        if paste is None:
            from veda.tools.desktop import paste_text

            paste = paste_text
        try:
            ok = paste(chunk)
        except Exception as exc:  # no keyboard access (locked screen, secure desktop)
            self.active = False
            return f"Dictation stopped, I couldn't type: {exc}", "dictation_stop", {"spoken": None}
        self.chars += len(chunk)
        return chunk.strip(), "dictation_text", {"spoken": "", "typed": ok}


EXPLAIN = ("You explain what is on the user's computer screen from text read off it by OCR (it may be messy). "
           "In 2 to 4 short plain sentences say what it is. If it shows an error, say what it means and the most "
           "likely fix. No markdown.")


def explain_screen(text: str, ask: Ask, question: str = "") -> tuple[str, Any]:
    if not text.strip():
        return "I can't see any text on the screen to explain.", None
    body = f"Screen text:\n{text[:3500]}" + (f"\n\nThe user asks: {question}" if question else "")
    answer = ask(EXPLAIN, body)
    if not answer:
        return "I read the screen, but my language model isn't reachable to explain it right now.", {"text": text[:1500]}  # noqa: E501
    return answer, {"screen_text": text[:1500]}


CLIP_JOBS = (
    ("summarize", re.compile(r"\b(summari[sz]e|summary|shorten|tl;?dr)\b", re.I),
     "Summarize the text in 2 to 4 short sentences."),
    ("translate", re.compile(r"\btranslate\b", re.I), "Translate the text. Output only the translation."),
    ("fix", re.compile(r"\b(fix|correct|proofread|improve|rewrite|polish|grammar)\b", re.I),
     "Fix the grammar and spelling and improve clarity without changing the meaning. Output only the new text."),
    ("explain", re.compile(r"\bexplain\b", re.I), "Explain the text simply in 2 to 4 sentences."),
)
TARGET = re.compile(r"\b(?:to|into|in)\s+(english|telugu|hindi|tamil|kannada|french|german|spanish)\b", re.I)


def clip_job(request: str) -> tuple[str, str] | None:
    for name, pattern, instruction in CLIP_JOBS:
        if pattern.search(request):
            if name == "translate":
                target = TARGET.search(request)
                instruction = f"Translate the text into {target.group(1).title() if target else 'English'}. " \
                              "Output only the translation."
            return name, instruction
    return None


def clip_assist(request: str, ask: Ask, get: Callable[[], str | None], put: Callable[[str], bool]) -> tuple[str, Any]:
    """Summarize / translate / fix / explain what is on the clipboard; fixes and translations go back on it."""
    job = clip_job(request)
    if job is None:
        return "Tell me what to do with it: summarize, translate, fix or explain.", None
    text = (get() or "").strip()
    if not text:
        return "Your clipboard has no text. Copy something first.", None
    name, instruction = job
    answer = ask("You help with text the user copied. " + instruction + " No preface, no markdown.", text[:4000])
    if not answer:
        return "My language model isn't reachable right now, so I couldn't do that.", None
    if name in ("fix", "translate") and put(answer):
        return f"{answer}\n\nThat's on your clipboard now, just paste it.", {"clipboard": answer}
    return answer, {"clipboard": answer}
