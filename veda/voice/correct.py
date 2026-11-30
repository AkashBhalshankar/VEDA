"""Self-correcting speech: fix near-miss words before VEDA acts, and learn corrections from the conversation.

How a sentence like "open camera recall myself" becomes "open camera record myself":
  1. learned fixes first (things you have corrected before, or that worked twice);
  2. otherwise try replacing each unknown word with a similar-sounding VEDA word, and keep the change only if the
     result is a command VEDA understands and the original was not (so normal chat is never rewritten).
How it learns: "no, I said record" teaches it at once; a sentence VEDA did not understand, followed within a minute by a
similar sentence that worked, teaches it the difference; a fix that worked twice is remembered.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import time
from collections.abc import Callable

from veda import db
from veda.agent.router import route
from veda.tools.apps import ALIASES, APPS

log = logging.getLogger("veda.voice")

# Words VEDA's commands are built from. A heard word close in sound to one of these may be a mishearing.
VOCAB = {
    "open", "launch", "start", "stop", "pause", "resume", "continue", "record", "recording", "video", "camera",
    "webcam", "photo", "picture", "selfie", "screenshot", "volume", "louder", "quieter", "mute", "unmute", "music",
    "song", "track", "next", "previous", "minimize", "maximize", "snap", "desktop", "window", "lock", "scroll",
    "click", "press", "type", "close", "fullscreen", "notepad", "calculator", "paint", "settings", "browser",
    "terminal", "explorer", "reminder", "remind", "timer", "focus", "junk", "clean", "disk", "memory", "battery",
    "health", "files", "largest", "biggest", "duplicate", "downloads", "search", "research", "weather", "joke",
    "screen", "system", "undo", "myself", "yourself", "show", "tell", "write", "note", "todo", "expense",
} | {w for name in list(APPS) + list(ALIASES) for w in name.split()}

CUES = {"camera", "webcam", "video", "photo", "picture", "selfie", "screenshot", "volume", "music", "song", "screen",
        "notepad", "calculator", "window", "recording", "desktop", "settings", "browser", "explorer"}
WEAK = {None, "open_app", "confirm", "cancel"}
STOP_WORDS = {"the", "and", "you", "your", "can", "are", "for", "this", "that", "with", "please", "what", "how"}
CLASS = str.maketrans({"l": "r", "d": "t", "g": "k", "c": "k", "q": "k", "b": "p", "v": "f", "w": "f", "z": "s",
                       "x": "k", "j": "s"})
CORRECTION = re.compile(r"^\W*(?:no\W+|nope\W+|not that\W+)?(?:i said|i meant|i mean|what i said was|i was saying|"
                        r"i actually said)\W+(.+?)\W*$", re.IGNORECASE)
HINT_COMMANDS = ("open camera", "record my video", "take a photo", "pause the recording", "stop recording",
                 "volume up", "volume down", "open notepad", "minimize this window", "take a screenshot",
                 "what is eating my disk", "remind me in ten minutes", "which apps are open", "how many tabs are open",
                 "list the files in my downloads", "write hello in notepad", "what's the weather", "play some music",
                 "close notepad", "what did I say", "stop talking")


def hint_prompt() -> str:
    """Text that biases Whisper toward the words VEDA understands (it lowers mishearing of command words)."""
    return "Hey Veda, " + ", ".join(HINT_COMMANDS) + "."


def skeleton(word: str) -> str:
    """Rough sound of a word: vowels dropped, similar consonants merged ("recall" ~ "record")."""
    w = re.sub(r"[^a-z]", "", word.lower())
    first, rest = w[:1], re.sub(r"[aeiouy]", "", w[1:])
    return re.sub(r"(.)\1+", r"\1", (first + rest).translate(CLASS))


def similarity(a: str, b: str) -> float:
    a, b = a.lower(), b.lower()
    spelled = difflib.SequenceMatcher(None, a, b).ratio()
    sound = difflib.SequenceMatcher(None, skeleton(a), skeleton(b)).ratio() * 0.97
    return max(spelled, sound)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z']+|\d+", text)


def _norm(text: str) -> str:
    return " ".join(t.lower() for t in _tokens(text))


class Corrector:
    def __init__(self, cfg: dict, router: Callable[[str], object] = route, clock: Callable[[], float] = time.time):
        self.db = cfg["paths"]["db_file"]
        opts = (cfg.get("voice") or {}).get("correct") or {}
        self.enabled = bool(opts.get("enabled", True))
        self.min_sim = float(opts.get("min_similarity", 0.72))
        self.window = float(opts.get("learn_window_sec", 60))
        self.router, self.clock = router, clock
        self.last: tuple[str, float] | None = None  # (what was heard, when) for "no, I said ..."
        self.unknown: tuple[str, float] | None = None  # the last sentence VEDA could not act on

    # ---- storage ----
    def _load(self) -> dict:
        try:
            data = json.loads(db.get_setting(self.db, "voice.corrections") or "{}")
        except (ValueError, TypeError):
            data = {}
        return {"words": data.get("words", {}), "phrases": data.get("phrases", {})}

    def _save(self, data: dict) -> None:
        for kind in ("words", "phrases"):
            if len(data[kind]) > 400:  # keep the most-confirmed fixes
                keep = sorted(data[kind].items(), key=lambda kv: -kv[1]["n"])[:400]
                data[kind] = dict(keep)
        db.set_setting(self.db, "voice.corrections", json.dumps(data))

    def learned(self) -> dict:
        return self._load()

    def forget(self) -> None:
        db.set_setting(self.db, "voice.corrections", "{}")

    def teach(self, heard: str, intended: str, strength: int = 1, allow_phrase: bool = True) -> None:
        """Remember that `heard` should have been `intended`. Word-level when only a word or two differ."""
        a, b = _tokens(heard.lower()), _tokens(intended.lower())
        if not a or not b or a == b:
            return
        data = self._load()
        ops = [op for op in difflib.SequenceMatcher(None, a, b).get_opcodes() if op[0] == "replace"]
        word_level = bool(ops) and all(i2 - i1 == 1 and j2 - j1 == 1 for _, i1, i2, j1, j2 in ops) and len(ops) <= 2
        if word_level:
            for _, i1, _, j1, _ in ops:
                h, w = a[i1], b[j1]
                if len(h) >= 3 and similarity(h, w) >= 0.4 and h not in STOP_WORDS:
                    e = data["words"].setdefault(h, {"to": w, "n": 0})
                    e["n"] = e["n"] + strength if e["to"] == w else strength
                    e["to"] = w
        elif allow_phrase:
            key = _norm(heard)
            e = data["phrases"].setdefault(key, {"to": _norm(intended), "n": 0})
            e["n"] = e["n"] + strength if e["to"] == _norm(intended) else strength
            e["to"] = _norm(intended)
        self._save(data)
        log.info("learned speech fix: %r -> %r", heard, intended)

    # ---- fixing ----
    def _score(self, text: str) -> str | None:
        r = self.router(text)
        return getattr(r, "name", None)

    def fix(self, text: str) -> tuple[str, str]:
        """Return (text to act on, how it was fixed: '', 'learned' or 'guessed')."""
        if not self.enabled or not text.strip():
            return text, ""
        data = self._load()
        key = _norm(text)
        if key in data["phrases"] and data["phrases"][key]["n"] >= 2:
            return data["phrases"][key]["to"], "learned"
        toks = _tokens(text)
        changed = False
        for i, t in enumerate(toks):
            e = data["words"].get(t.lower())
            if e and e["n"] >= 2:
                toks[i], changed = e["to"], True
        if changed:
            new = " ".join(toks)
            if self._score(new) not in WEAK:  # a taught word is used only where it makes a command VEDA knows
                return new, "learned"
        if self._score(text) not in WEAK or len(toks) > 14:
            return text, ""  # already understood (or too long to be a command): leave it alone
        return self._guess(toks, text)

    def _guess(self, toks: list[str], text: str) -> tuple[str, str]:
        if not any(t.lower() in CUES for t in toks):
            return text, ""  # no desktop word in it at all: it is ordinary talk, never guess
        options: list[list[tuple[str, float]]] = []
        for t in toks:
            low = t.lower()
            alts = [(low, 1.0)]
            if len(low) >= 4 and low not in VOCAB and low not in STOP_WORDS:
                close = sorted(((v, similarity(low, v)) for v in VOCAB if len(v) >= 4), key=lambda x: -x[1])[:3]
                alts += [(v, s) for v, s in close if s >= self.min_sim]
            options.append(alts)
        best: tuple[float, str] | None = None
        base = self._score(text)

        def consider(parts: list[str], score: float) -> None:
            nonlocal best
            cand = " ".join(parts)
            name = self._score(cand)
            if name == "desktop" and name != base and (best is None or score > best[0]):
                best = (score, cand)

        lows = [t.lower() for t in toks]
        swappable = [i for i, o in enumerate(options) if len(o) > 1]
        for i in swappable:
            for w, s in options[i][1:]:
                consider([w if k == i else lows[k] for k in range(len(lows))], s)
        for i in swappable:  # two mishearings in one sentence
            for j in swappable:
                if j <= i:
                    continue
                for w1, s1 in options[i][1:]:
                    for w2, s2 in options[j][1:]:
                        parts = [w1 if k == i else w2 if k == j else lows[k] for k in range(len(lows))]
                        consider(parts, (s1 + s2) / 2 - 0.01)
        if best is None:
            return text, ""
        log.info("speech fix guessed: %r -> %r", text, best[1])
        return best[1], "guessed"

    # ---- learning from the conversation ----
    def explicit(self, text: str) -> str | None:
        """"No, I said record my video": returns what was meant and teaches it (None if this isn't a correction)."""
        m = CORRECTION.match(text or "")
        if not m or self.last is None or self.clock() - self.last[1] > 300:
            return None
        meant = m.group(1).strip()
        self.teach(self.last[0], meant, strength=2)
        return meant

    def observe(self, heard: str, acted_on: str, how: str, intent: str | None) -> None:
        """After each turn: learn from fixes that worked, and from an unclear sentence followed by a clear one."""
        now = self.clock()
        self.last = (heard, now)
        understood = intent not in (None, "llm", "llm_error", "smalltalk", "help")
        if how == "guessed" and understood:
            self.teach(heard, acted_on, strength=1, allow_phrase=False)  # worked once; twice and it is trusted
        elif understood and self.unknown and now - self.unknown[1] <= self.window:
            before = self.unknown[0]
            if similarity(_norm(before), _norm(heard)) >= 0.45 and _norm(before) != _norm(heard):
                self.teach(before, heard, strength=1, allow_phrase=False)
        self.unknown = (heard, now) if not understood else None
