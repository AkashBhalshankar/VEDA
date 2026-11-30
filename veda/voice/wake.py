"""Hands-free voice: always-on listening with a wake phrase ("Hey Veda", "Rey Veda", "Hey", "Rey") and a
conversation window, so follow-up questions need no wake word - like talking to a friend.

CPU budget: a cheap energy segmenter runs on every 50 ms block; Whisper runs only on finished speech segments
(one ~0.8 s English pass checks the wake phrase). While VEDA speaks, the mic is ignored (no self-echo).
"""

from __future__ import annotations

import difflib
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from veda import persona
from veda.agent.router import route
from veda.voice.audio import SAMPLE_RATE
from veda.voice.barge import BargeDetector, BargeWatcher

log = logging.getLogger("veda.voice")

# How Whisper actually writes the wake words (measured on this laptop), plus Telugu/Hindi script forms.
CALL_WORDS = {"hey", "hay", "hei", "heh", "hi", "he", "ey", "eh", "a",
              "rey", "ray", "rae", "re", "rei", "ra", "ree", "arey", "are", "arre",
              "హే", "హేయ్", "హాయ్", "ఏయ్", "రేయ్", "రే", "ఒరేయ్", "हे", "अरे", "रे"}
NAME_WORDS = {"veda", "vedha", "vedas", "vida", "veeda", "vetta", "veta", "beda", "vedda", "weda", "vader",
              "fedder", "feder", "fida", "vita", "vedaa", "better", "beta", "vada", "vetter", "vedder", "vether",
              "వేదా", "వేద", "వీదా", "వేదా,", "वेदा", "वेद"}
MERGED = ("heyveda", "reyveda", "yeveda", "raveda", "heyvida", "yevida", "revida")
KEEP_PHRASES = re.compile(r"\b(keep listening|stay awake|stay with me|stay on|let'?s (talk|chat)|talk to me|"
                          r"keep talking|listen to me|conversation mode)\b", re.IGNORECASE)
END_PHRASES = re.compile(r"^\W*(bye|goodbye|good bye|see you|that'?s all|thanks?,? that'?s all|stop listening|"
                         r"go to sleep|sleep now|nothing|no thanks)\W*$", re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,.!?;:]+", text.strip().lower()) if t]


def _like(word: str, choices: set[str], cutoff: float) -> bool:
    if word in choices:
        return True
    latin = [c for c in choices if c.isascii()]
    return bool(word.isascii() and difflib.get_close_matches(word, latin, n=1, cutoff=cutoff))


def split_wake(text: str, phrases: list[str]) -> tuple[bool, str]:
    """(woken, rest of the sentence). Matches by sound because Whisper spells "Veda" many ways.
    Up to two filler words may come first ("Okay, hey Veda ...", "So rey Veda ...")."""
    words = text.strip().split()
    for skip in range(0, min(3, len(words))):
        woken, rest = _split_wake_at(" ".join(words[skip:]), phrases)
        if woken and (skip == 0 or _tokens(words[skip])[:1] and _tokens(words[skip])[0] not in ("a", "he", "hi")):
            return woken, rest
    return False, ""


def _split_wake_at(text: str, phrases: list[str]) -> tuple[bool, str]:
    tokens = _tokens(text)
    if not tokens:
        return False, ""
    words = [p.lower().split() for p in phrases]
    wants_call_only = any(len(w) == 1 and w[0] in ("hey", "rey") for w in words)
    wants_name_only = any(w == ["veda"] for w in words)
    wants_call_name = any(len(w) == 2 for w in words)
    raw_words = text.strip().split()

    def rest_after(n: int) -> str:
        return " ".join(raw_words[n:]).strip(" ,.!?;:")

    first, second = tokens[0], tokens[1] if len(tokens) > 1 else ""
    if wants_call_name and difflib.get_close_matches(first, MERGED, n=1, cutoff=0.7):
        return True, rest_after(1)
    if first in CALL_WORDS:  # short words: exact match only (fuzzy matching turned "the" into "he")
        if second and _like(second, NAME_WORDS, 0.6):
            return (wants_call_name or wants_call_only), rest_after(2)
        if wants_call_only and first in CALL_WORDS and first not in ("a", "he", "re", "are", "hi"):
            return True, rest_after(1)
        return False, ""
    # Name alone (no "hey"/"rey" before it): only close spellings of "Veda" - "better" etc. are everyday words.
    if wants_name_only and _like(first, {"veda", "vedha", "vedaa", "vedas", "veeda", "వేదా", "वेदा"}, 0.75):
        return True, rest_after(1)
    return False, ""


class Segmenter:
    """Cuts a continuous mic stream into utterances with the Silero speech model (works at very low mic levels,
    where loudness-based detection chopped sentences and lost the wake word).

    Hysteresis: speech starts when the probability reaches `start` for two 32 ms windows and ends after
    `end_silence_sec` below `stop`. A pre-roll keeps the first syllable ("Hey ...").
    """

    WINDOW = 512  # Silero works on 32 ms windows at 16 kHz

    def __init__(self, model: Callable[[np.ndarray], np.ndarray] | None = None, start: float = 0.35,
                 stop: float = 0.2, end_silence_sec: float = 0.8, preroll_sec: float = 0.5, max_sec: float = 12.0,
                 min_speech_sec: float = 0.25):
        self.model = model or _silero()
        self.start_p, self.stop_p, self.end_silence, self.max_sec = start, stop, end_silence_sec, max_sec
        self.min_speech = min_speech_sec
        self.win_sec = self.WINDOW / SAMPLE_RATE
        self.preroll: deque[np.ndarray] = deque(maxlen=max(1, int(preroll_sec / self.win_sec)))
        self.pending = np.zeros(0, np.float32)
        self.floor = 0.003
        self.reset()

    def reset(self) -> None:
        self.active, self.frames, self.quiet, self.hits, self.speech_sec = False, [], 0.0, 0, 0.0

    @property
    def gain(self) -> float:
        """Modest fixed boost from the room noise level, so quiet mics still give Silero a usable signal."""
        return float(np.clip(0.01 / max(self.floor, 1e-4), 1.0, 20.0))

    def feed(self, block: np.ndarray) -> np.ndarray | None:
        """Add one block (any size); returns a finished utterance, else None."""
        self.pending = np.concatenate([self.pending, block.astype(np.float32)])
        finished = None
        while self.pending.size >= self.WINDOW:
            win, self.pending = self.pending[: self.WINDOW], self.pending[self.WINDOW:]
            out = self._step(win)
            finished = out if out is not None else finished
        return finished

    def _step(self, win: np.ndarray) -> np.ndarray | None:
        prob = float(np.max(self.model(np.clip(win * self.gain, -1, 1))))
        if not self.active:
            self.preroll.append(win)
            if prob >= self.start_p:
                self.hits += 1
                if self.hits >= 2:
                    self.active, self.frames, self.speech_sec = True, list(self.preroll), 2 * self.win_sec
            else:
                self.hits = 0
                rms = float(np.sqrt(np.mean(win**2)))
                self.floor = 0.98 * self.floor + 0.02 * max(rms, 1e-4)  # learn the room's noise level
            return None
        self.frames.append(win)
        if prob < self.stop_p:
            self.quiet += self.win_sec
        else:
            self.quiet = 0.0
            self.speech_sec += self.win_sec
        if self.quiet >= self.end_silence or len(self.frames) * self.win_sec >= self.max_sec:
            enough = self.speech_sec >= self.min_speech
            segment = np.concatenate(self.frames) if enough else None
            self.reset()
            self.preroll.clear()
            return segment
        return None


class StreamingSilero:
    """Silero VAD run window by window with its recurrent state carried over (how Silero is meant to stream).

    Calling the stock wrapper on single windows resets the state each time and badly under-detects speech
    (measured: 5 vs 113 speech windows on the same Telugu sentence).
    """

    CONTEXT = 64

    def __init__(self, session: Any = None):
        if session is None:
            from faster_whisper.vad import get_vad_model

            session = get_vad_model().session
        self.session = session
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)

    def __call__(self, window: np.ndarray) -> np.ndarray:
        x = np.concatenate([self.context, window.astype(np.float32)])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = window[-self.CONTEXT:].astype(np.float32)
        return np.asarray(out).reshape(-1)


def _silero() -> Callable[[np.ndarray], np.ndarray]:
    return StreamingSilero()


def chime(rate: int = 22050) -> np.ndarray:
    """A soft two-note 'I heard you' sound (int16)."""
    parts = []
    for freq, dur in ((660, 0.07), (880, 0.09)):
        t = np.arange(int(rate * dur)) / rate
        env = np.minimum(1, np.minimum(t, dur - t) * 60)
        parts.append(0.25 * env * np.sin(2 * np.pi * freq * t))
    return (np.concatenate(parts) * 32767).astype(np.int16)


@dataclass
class Wake:
    woken: bool
    command: str = ""
    language: str = "en"
    heard: str = ""


class WakeDetector:
    """Checks a speech segment for the wake phrase and returns the command that followed it (if any)."""

    def __init__(self, stt: Any, phrases: list[str]):
        self.stt, self.phrases = stt, phrases

    def _refine(self, speech: np.ndarray, quick: str) -> str:
        """The wake check uses a light model; the command itself is heard again with the accurate one (if configured)."""  # noqa: E501
        if not getattr(self.stt, "refine_command", False) or getattr(self.stt, "fast", None) is getattr(self.stt, "base", 0):  # noqa: E501
            return quick
        better = self.stt.transcribe(speech)
        found, text = split_wake(better.text, self.phrases + ["hey veda", "rey veda"])
        return text.strip() if found and text.strip() else quick

    def detect(self, speech: np.ndarray) -> Wake:
        heard = self.stt.transcribe_as(speech, "en")  # one cheap pass; also turns Telugu into rough English
        woken, rest = split_wake(heard.text, self.phrases)
        log.info("wake check heard %r -> %s", heard.text, "WAKE" if woken else "no wake phrase")
        if not woken:
            return Wake(False, heard=heard.text)
        if not rest:
            return Wake(True, heard=heard.text)
        lang = self.stt.detect_language(speech)
        if lang == "en":
            return Wake(True, self._refine(speech, rest), "en", heard.text)
        native = self.stt.transcribe(speech)  # proper Telugu/Hindi transcript for translation
        found, native_rest = split_wake(native.text, self.phrases + ["hey veda", "rey veda"])
        return Wake(True, native_rest if found else native.text, native.language, heard.text)


_debug_index = [0]


def save_debug_clip(cfg: dict, audio: np.ndarray) -> None:
    """Keep the last `voice.debug_clips` raw clips in data/voice-debug/ (off by default; for tuning only)."""
    keep = int(cfg["voice"].get("debug_clips", 0) or 0)
    if keep <= 0 or audio.size == 0:
        return
    import wave
    from pathlib import Path

    folder = Path(cfg["paths"]["data_dir"]) / "voice-debug"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"clip-{_debug_index[0] % keep:02d}.wav"
    _debug_index[0] += 1
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    log.info("saved debug clip %s", path.name)


class MicStream:
    """One continuous 16 kHz mono input stream read in 50 ms blocks."""

    def __init__(self, sd: Any = None, block_ms: int = 50):
        self.block = int(SAMPLE_RATE * block_ms / 1000)
        if sd is None:
            import sounddevice as sd
        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=self.block)
        self._stream.start()

    def read(self) -> np.ndarray:
        data, _overflowed = self._stream.read(self.block)
        return np.asarray(data, dtype=np.float32).reshape(-1)

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


def run_wake_loop(pipeline: Any, session: Any, mic: Any, is_pressed: Callable[[str], bool], hotkey: str,
                  show: Callable[[str], None], should_stop: Callable[[], bool] = lambda: False,
                  on_state: Callable[[str], None] = lambda s: None, on_turn: Callable[[Any], None] = lambda t: None,
                  on_heard: Callable[[str, bool], None] = lambda text, woke: None, lock: Any = None,
                  clock: Callable[[], float] = time.monotonic, detector: WakeDetector | None = None,
                  segmenter: Segmenter | None = None, barge_segmenter: Segmenter | None = None,
                  is_muted: Callable[[], bool] = lambda: False,
                  mute_hotkey: str = "", toggle_mute: Callable[[], None] = lambda: None) -> None:
    """Always-on loop: wake phrase or hotkey starts a conversation; follow-ups need no wake word."""
    import contextlib

    from veda.voice.pipeline import TAP_SEC, format_turn

    opts = pipeline.opts.get("wake") or {}
    phrases = list(opts.get("phrases") or ["hey veda"])
    follow_up = float(opts.get("follow_up_sec", 30))
    detector = detector or WakeDetector(pipeline.stt, phrases)
    seg = segmenter or Segmenter(max_sec=float(pipeline.opts.get("max_record_sec", 15)))
    acknowledge = (lambda: pipeline.player.play(chime(), 22050)) if pipeline.opts.get("speak", True) else (
        lambda: None)
    guard = lock or contextlib.nullcontext()
    busy = getattr(pipeline.player, "busy", lambda: False)
    hotkey_stops = bool(pipeline.opts.get("hotkey_stops_speech", True))  # the only way to cut VEDA off
    barge_on = bool(pipeline.opts.get("barge_in", True))
    barge = BargeDetector(barge_segmenter or Segmenter(max_sec=8.0), pipeline.stt, pipeline.spoken_recently if hasattr(pipeline, "spoken_recently")  # noqa: E501
                          else (lambda: ""), lambda t: split_wake(t, phrases + ["hey veda", "rey veda"]),
                          pipeline.prepare, clock, min_words=int(pipeline.opts.get("barge_min_words", 2))) if barge_on else None  # noqa: E501
    said_last = [""]
    state = {"name": "", "window_until": 0.0, "arm_window": False, "echo_until": 0.0,
             "always": bool(opts.get("always", False))}

    def set_state(name: str) -> None:
        if name != state["name"]:
            state["name"] = name
            on_state(name)

    def open_window_after_speech() -> None:
        state["arm_window"], state["window_until"] = True, 0.0

    def finish(turn: Any) -> None:
        show(format_turn(turn))
        on_turn(turn)
        said = turn.english or ""
        if turn.intent == "dictation_text":  # typed into the window: no window changes, no end-phrase checks
            return
        if turn.intent == "dictation_start":
            state["always"] = True  # no wake word needed while dictating
            return
        if turn.intent == "dictation_stop":
            state["always"] = False
            open_window_after_speech()
            return
        intent = route(said) if said else None
        if intent and intent.name == "smalltalk" and intent.args.get("kind") == "mute":
            said_last[0] = said
            state["mute_after_speech"] = True  # "mute yourself": mute once the confirmation has been spoken
        if KEEP_PHRASES.search(said):  # "keep listening": no wake word needed until "go to sleep"
            state["always"] = True
        if END_PHRASES.match(said) or persona.is_bye(turn.reply):
            state["always"] = False
            state["window_until"], state["arm_window"] = 0.0, False
        else:
            open_window_after_speech()

    def handle_barge(hit: tuple[str, str] | None) -> None:
        """You talked over VEDA: it has already stopped; now answer what you said, or just listen."""
        if hit is None:
            return
        kind, text = hit
        acknowledge()
        if kind == "command" and text:
            answer_text(text, "en")
        else:  # "stop" / "wait" / "Hey Veda": listen for what comes next, no wake word needed
            if text:
                answer_text(text, "en")
            else:
                state["window_until"], state["arm_window"] = clock() + follow_up, False
                seg.reset()
                set_state("listening")

    def watched(fn: Callable[[], Any]) -> Any:
        """Run one answer while a helper thread listens for you interrupting (the loop itself is busy answering)."""
        if barge is None:
            return fn()
        with BargeWatcher(barge, mic, pipeline.interrupt) as watcher:
            out = fn()
        if watcher.result is not None:
            state["pending_barge"] = watcher.result
        return out

    def answer_speech(speech: np.ndarray) -> None:
        set_state("thinking")
        with guard:
            turn = watched(lambda: pipeline.process_speech(speech, session))
        finish(turn)

    def answer_text(text: str, lang: str) -> None:
        set_state("thinking")
        english = text if lang == "en" else pipeline.translator.translate(text, lang, "en")
        if END_PHRASES.match(english):
            with guard:
                turn = pipeline.respond_canned(persona.smalltalk(pipeline.cfg, "bye", 0), english, lang, heard=text)
        else:
            with guard:
                turn = watched(lambda: pipeline.respond(english, lang, session, heard=text))
        finish(turn)

    names = " / ".join(f"'{p.title()}'" for p in phrases)
    show(f"Listening for {names}. Or hold/tap {hotkey}. Ctrl+C to quit.")
    ptt: list[np.ndarray] | None = None
    state["mute_after_speech"] = False
    mute_down = False
    was_muted = False
    while not should_stop():
        block = mic.read()
        now = clock()
        if mute_hotkey:  # one press = one toggle (edge, not level)
            down = is_pressed(mute_hotkey)
            if down and not mute_down:
                log.info("mute toggled by the %s hotkey", mute_hotkey)
                toggle_mute()
            mute_down = down
        if state["mute_after_speech"] and not busy():
            state["mute_after_speech"] = False
            if not is_muted():
                log.info("mute toggled by the voice command %r", said_last[0])
                toggle_mute()
        if is_muted():  # muted: the audio is thrown away, nothing is heard, transcribed or answered
            if not was_muted:
                was_muted = True
                pipeline.player.stop()
                ptt = None
                seg.reset()
                state.update(window_until=0.0, arm_window=False, always=False)
            set_state("muted")
            continue
        if was_muted:
            was_muted = False
            seg.reset()
            set_state("idle")
        if is_pressed(hotkey):  # push-to-talk always works (and interrupts speech)
            if ptt is None:
                if hotkey_stops:
                    pipeline.player.stop()
                ptt = []
                set_state("listening")
            ptt.append(block)
            continue
        if ptt is not None:
            audio, ptt = np.concatenate(ptt), None
            if audio.size < TAP_SEC * SAMPLE_RATE:  # tap = "I want to talk": open the window
                state["window_until"], state["arm_window"] = now + follow_up, False
                seg.reset()
                set_state("listening")
            else:
                speech, _ = pipeline.prepare(audio)
                if speech.size >= 0.3 * SAMPLE_RATE:
                    answer_speech(speech)
            continue
        if state.get("pending_barge"):  # you interrupted while VEDA was answering
            hit, state["pending_barge"] = state["pending_barge"], None
            handle_barge(hit)
            continue
        if busy():  # VEDA is talking: listen only for you interrupting, never for its own voice
            state["echo_until"] = now + 0.4
            seg.reset()
            set_state("speaking")
            if barge is not None:
                hit = barge.feed(block)
                if hit is not None:
                    pipeline.interrupt()
                    handle_barge(hit)
            continue
        if barge is not None:
            barge.reset()
        if now < state["echo_until"]:
            continue
        if state["arm_window"]:
            state["window_until"], state["arm_window"] = now + follow_up, False
        in_window = state["always"] or now < state["window_until"]
        set_state("listening" if in_window or seg.active else "idle")
        segment = seg.feed(block)
        if segment is None:
            pipeline.release_idle()
            continue
        speech, _ = pipeline.prepare(segment)
        save_debug_clip(pipeline.cfg, segment)
        if speech.size < 0.3 * SAMPLE_RATE:
            continue
        if in_window or clock() < state["window_until"]:
            answer_speech(speech)
            continue
        set_state("thinking")
        wake = detector.detect(speech)
        on_heard(wake.heard, wake.woken)  # the HUD shows what VEDA picked up, so it is never silently ignored
        if not wake.woken:
            continue
        acknowledge()  # instant "I heard you" before the (slower) answer
        if wake.command:
            answer_text(wake.command, wake.language)
        else:
            with guard:
                called = opts.get("reply") or persona.line(pipeline.cfg, "wake")
                turn = pipeline.respond_canned(called, "", "en", heard="(wake)")
            finish(turn)
