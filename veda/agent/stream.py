"""Streaming replies: cut a growing text into whole sentences so each can be spoken as soon as it is finished."""

from __future__ import annotations

import re

ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e", "no", "approx", "inc"}
_END = re.compile(r"[.!?]+[\"')\]]*(?=\s)")  # a terminator followed by whitespace ("3.5" and "e.g.x" never split)
_TERMINATED = re.compile(r"[.!?][\"')\]]*\s*$")


class SentenceSplitter:
    """Feed pieces of text as they arrive; `feed()` returns the sentences that are now complete."""

    def __init__(self, min_chars: int = 12):
        self.buffer = ""
        self.min_chars = min_chars

    def feed(self, piece: str) -> list[str]:
        self.buffer += piece or ""
        out: list[str] = []
        start = 0
        for m in _END.finditer(self.buffer):
            candidate = self.buffer[start:m.end()].strip()
            last_word = re.findall(r"[A-Za-z.]+", candidate.rstrip(".!?\"')]"))[-1:] or [""]
            if last_word[0].lower().rstrip(".") in ABBREVIATIONS or len(candidate) < self.min_chars:
                continue  # "Dr." or a very short fragment: keep growing the sentence
            out.append(candidate)
            start = m.end()
        self.buffer = self.buffer[start:]
        return out

    def flush(self) -> str:
        """What is left when the text ends. Only a finished sentence is returned: a dangling half sentence (the
        model ran out of room) is dropped, so VEDA never stops mid-sentence."""
        rest, self.buffer = self.buffer.strip(), ""
        return rest if rest and _TERMINATED.search(rest) else ""


def whole_sentences(text: str) -> str:
    """The text without a dangling half sentence at the end (unchanged if it already ends cleanly)."""
    text = (text or "").strip()
    if not text or _TERMINATED.search(text):
        return text
    cut = max((m.end() for m in re.finditer(r"[.!?][\"')\]]*(?=\s)", text)), default=0)
    return text[:cut].strip() if cut else text
