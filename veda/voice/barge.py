"""Barge-in: talk over VEDA and it stops and listens.

While VEDA speaks, the microphone also hears VEDA's own voice from the speakers. So a sound alone is never enough to
interrupt: the audio is turned into text and compared with what VEDA is saying. Words that match what VEDA is saying
are its echo and are ignored; new words (a question, "stop", "wait", "Hey Veda") interrupt it.
"""

from __future__ import annotations

import difflib
import re
import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from veda.voice.audio import SAMPLE_RATE

INTERRUPT = re.compile(r"^\W*(stop|wait|hold on|hang on|pause|one (second|moment|sec)|just a (second|moment|sec)|"
                       r"excuse me|sorry|never ?mind|enough|quiet|shut up|listen|okay veda|ok veda|veda)\b[\s,.!?]*(?P<rest>.*)$",  # noqa: E501
                       re.IGNORECASE | re.DOTALL)


NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",  # noqa: E501
                "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty",
                "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand"}


def _words(text: str) -> list[str]:
    """Lower-case words without numbers: the microphone hears "twelve" where the text says "12"."""
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if not w.isdigit() and w not in NUMBER_WORDS]


def echo_score(heard: str, spoken: str) -> float:
    """How much of what was heard is just VEDA's own words (0 = none, 1 = all of it)."""
    h, sp = _words(heard), _words(spoken)
    if not h or not sp:
        return 0.0
    share = sum(1 for w in h if w in set(sp)) / len(h)
    hs, ss = " ".join(h), " ".join(sp)
    run = difflib.SequenceMatcher(None, hs, ss).find_longest_match(0, len(hs), 0, len(ss)).size / max(1, len(hs))
    return max(share, run)


def decide(heard: str, spoken: str, wake_split: Callable[[str], tuple[bool, str]], min_words: int = 2,
           echo_limit: float = 0.6) -> tuple[str, str] | None:
    """What to do about something heard while VEDA speaks.

    Returns None (ignore it: silence or VEDA's own echo), ("command", text) (stop and answer text), or
    ("stop", rest) (stop and listen; `rest` is anything said after the stop word).
    """
    text = (heard or "").strip()
    if len(_words(text)) < 1:
        return None
    woken, rest = wake_split(text)
    if woken:
        return ("command", rest.strip()) if rest.strip() else ("stop", "")
    m = INTERRUPT.match(text)
    if m and echo_score(text, spoken) < echo_limit + 0.2:
        return "stop", m.group("rest").strip()
    if len(_words(text)) >= min_words and echo_score(text, spoken) < echo_limit:
        return "command", text
    return None


class BargeDetector:
    """Feeds microphone blocks while VEDA is speaking; says when you really interrupted."""

    def __init__(self, segmenter: Any, stt: Any, spoken: Callable[[], str], wake_split: Callable[[str], tuple[bool, str]],  # noqa: E501
                 prepare: Callable[[np.ndarray], tuple[np.ndarray, dict]], clock: Callable[[], float],
                 min_words: int = 2, cooldown_sec: float = 1.2):
        self.seg, self.stt, self.spoken, self.wake_split = segmenter, stt, spoken, wake_split
        self.prepare, self.clock, self.min_words, self.cooldown = prepare, clock, min_words, cooldown_sec
        self._last = -1e9

    def reset(self) -> None:
        self.seg.reset()

    def feed(self, block: np.ndarray) -> tuple[str, str] | None:
        segment = self.seg.feed(block)
        if segment is None:
            return None
        now = self.clock()
        if now - self._last < self.cooldown:  # speech-to-text is costly while VEDA is also speaking
            return None
        speech, _ = self.prepare(segment)
        if speech.size < 0.35 * SAMPLE_RATE:
            return None
        self._last = now
        heard = self.stt.transcribe_as(speech, "en").text
        return decide(heard, self.spoken(), self.wake_split, self.min_words)


class BargeWatcher:
    """While VEDA is thinking and speaking a long answer, the main loop is busy, so a helper thread listens instead."""

    def __init__(self, detector: BargeDetector, mic: Any, on_barge: Callable[[], None]):
        self.detector, self.mic, self.on_barge = detector, mic, on_barge
        self.result: tuple[str, str] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> BargeWatcher:
        self.detector.reset()
        self._thread = threading.Thread(target=self._run, name="veda-barge", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                block = self.mic.read()
            except Exception:  # the microphone went away: stop watching, the main loop will notice
                return
            try:
                hit = self.detector.feed(block)
            except Exception:  # a failed check must never break the answer being spoken
                hit = None
            if hit is not None:
                self.result = hit
                self.on_barge()
                return

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
