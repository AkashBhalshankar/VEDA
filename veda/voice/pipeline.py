"""Voice turn: audio -> denoise -> VAD -> STT -> (translate) -> assistant -> (translate back) -> speak.

The assistant and safety layer are the same as for typed chat, so "yes, do it" and "undo that" work by voice.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from veda.agent.assistant import Assistant, Session
from veda.voice.audio import SAMPLE_RATE, Player, Recorder
from veda.voice.denoise import denoise
from veda.voice.stt import SpeechToText
from veda.voice.translate import Translator, detect_script
from veda.voice.tts import Speaker
from veda.voice.vad import speech_only

log = logging.getLogger("veda.voice")

UNCLEAR = "Didn't catch that, say again or type it."
STOP_PHRASES = {"stop", "stop talking", "stop it", "be quiet", "quiet", "shut up", "enough", "silence"}
MIN_SPEECH_SEC = 0.3


@dataclass
class VoiceTurn:
    heard: str
    language: str
    english: str = ""
    reply: str = ""
    spoken: str = ""
    unclear: bool = False
    timings: dict = field(default_factory=dict)
    proposal: dict | None = None


def spoken_summary(text: str, max_chars: int) -> str:
    """First line of the reply, shortened; long replies point to the screen."""
    lines = [line for line in (text or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    first = lines[0].strip()
    longer = len(lines) > 1 or len(first) > max_chars
    if len(first) > max_chars:
        cut = first[:max_chars]
        clause = cut.rfind(", ")
        cut = cut[:clause] if clause > max_chars // 2 else cut.rsplit(" ", 1)[0]  # prefer a clause boundary
        first = cut.rstrip(",;:") + "..."
    return first + (" Details are on screen." if longer else "")


def split_for_speech(text: str, max_part: int = 45) -> list[str]:
    """Split into short clauses so the first one can be spoken while the rest is translated/synthesized."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        current = ""
        for clause in re.split(r"(?<=,)\s+", sentence):
            if current and len(current) + 1 + len(clause) > max_part:
                parts.append(current)
                current = clause
            else:
                current = f"{current} {clause}".strip()
        if current:
            parts.append(current)
    return [p for p in parts if p.strip()]


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text.lower()).strip()


class VoicePipeline:
    def __init__(self, cfg: dict, assistant: Assistant, stt: Any = None, translator: Any = None,
                 speaker: Any = None, player: Any = None, vad: Callable[[np.ndarray], np.ndarray] = speech_only,
                 denoiser: Callable[[np.ndarray], np.ndarray] = denoise, clock: Callable[[], float] = time.monotonic):
        self.cfg, self.opts, self.assistant = cfg, cfg["voice"], assistant
        self.player = player or Player()
        self.stt = stt or SpeechToText(cfg)
        self.translator = translator or Translator(cfg)
        self.speaker = speaker or Speaker(cfg, self.player)
        self.vad, self.denoiser, self.clock = vad, denoiser, clock

    def process(self, audio: np.ndarray, session: Session) -> VoiceTurn:
        """One spoken turn."""
        t0 = self.clock()
        timings: dict[str, float] = {}
        if self.opts.get("denoise", True):
            audio = self.denoiser(audio)
        speech = self.vad(audio)
        timings["vad"] = self.clock() - t0
        if speech.size < MIN_SPEECH_SEC * SAMPLE_RATE:
            return self._unclear("", "en", timings)
        heard = self.stt.transcribe(speech)
        timings["stt"] = heard.seconds
        if not heard.confident:
            return self._unclear(heard.text, heard.language, timings)
        t1 = self.clock()
        english = heard.text if heard.language == "en" else self.translator.translate(heard.text, heard.language, "en")
        timings["translate_in"] = self.clock() - t1
        before_respond = self.clock() - t0
        turn = self.respond(english, heard.language, session, heard=heard.text)
        turn.timings = {**timings, **turn.timings, "total": self.clock() - t0}
        if "to_first_audio" in turn.timings:  # speech end -> first spoken word (the latency that matters)
            turn.timings["first_audio"] = before_respond + turn.timings.pop("to_first_audio")
        log.info("voice turn %s: %s", heard.language, {k: round(v, 2) for k, v in turn.timings.items()})
        return turn

    def respond(self, english: str, lang: str, session: Session, heard: str | None = None) -> VoiceTurn:
        """Answer English text and speak the reply in `lang` (also used for typed fallback)."""
        if _normalize(english) in STOP_PHRASES:
            self.player.stop()
            return VoiceTurn(heard or english, lang, english, "Okay.", "")
        t0 = self.clock()
        reply = self.assistant.handle(english, session)
        t1 = self.clock()
        summary = spoken_summary(reply.text, int(self.opts.get("max_spoken_chars", 100)))
        spoken_parts, first_audio = [], None
        for part in split_for_speech(summary):  # speak clause by clause: audio starts after the first one
            said = part if lang == "en" else self.translator.translate(part, "en", lang)
            spoken_parts.append(said)
            if self.opts.get("speak", True):
                self.speaker.speak(said, lang)
                first_audio = first_audio or self.clock()
        timings = {"assistant": t1 - t0, "speech_out": self.clock() - t1}
        if first_audio is not None:
            timings["to_first_audio"] = first_audio - t0
        return VoiceTurn(heard or english, lang, english, reply.text, " ".join(spoken_parts), timings=timings,
                         proposal=reply.proposal)

    def respond_typed(self, text: str, session: Session) -> VoiceTurn:
        """Typed fallback: Telugu or Hindi script is translated first, so a typed correction works too."""
        lang = detect_script(text)
        english = text if lang == "en" else self.translator.translate(text, lang, "en")
        return self.respond(english, lang, session, heard=text)

    def _unclear(self, heard: str, lang: str, timings: dict) -> VoiceTurn:
        if self.opts.get("speak", True):
            self.speaker.speak(UNCLEAR, "en")
        return VoiceTurn(heard, lang, reply=UNCLEAR, spoken=UNCLEAR, unclear=True, timings=timings)

    def release_idle(self) -> None:
        idle = float(self.opts.get("idle_unload_sec", 300))
        for part in (self.stt, self.translator, self.speaker):
            part.release_idle(idle)


def format_turn(turn: VoiceTurn) -> str:
    """What the terminal shows after a turn."""
    lines = []
    if turn.heard:
        lines.append(f"you ({turn.language})> {turn.heard}")
        if turn.english and turn.english != turn.heard:
            lines.append(f"  (english) {turn.english}")
    lines.append("veda> " + turn.reply)
    if turn.spoken and turn.language != "en" and not turn.unclear:
        lines.append(f"  (spoken, {turn.language}) {turn.spoken}")
    if "total" in turn.timings:
        first = turn.timings.get("first_audio")
        lines.append(f"  [{turn.timings['total']:.1f}s" + (f", speaking after {first:.1f}s]" if first is not None
                                                           else "]"))
    return "\n".join(lines)


def run_loop(pipeline: VoicePipeline, session: Session, recorder: Recorder, is_pressed: Callable[[str], bool],
             hotkey: str, show: Callable[[str], None], read_typed: Callable[[str], str],
             should_stop: Callable[[], bool] = lambda: False, sleep: Callable[[float], None] = time.sleep,
             on_state: Callable[[str], None] = lambda state: None,
             on_turn: Callable[[VoiceTurn], None] = lambda turn: None, lock: Any = None) -> None:
    """Push-to-talk loop: hold the hotkey to talk; pressing it while VEDA speaks interrupts the speech.

    `on_state` gets idle / listening / thinking / speaking (for the HUD); `lock` serializes access to the assistant
    when the loop runs inside the web server.
    """
    max_sec = float(pipeline.opts.get("max_record_sec", 15))
    guard = lock or contextlib.nullcontext()
    state = "idle"

    def set_state(new: str) -> None:
        nonlocal state
        if new != state:
            state = new
            on_state(new)

    show(f"Hold {hotkey} and speak. Say 'stop' to interrupt, Ctrl+C to quit.")
    on_state(state)
    while not should_stop():
        if not is_pressed(hotkey):
            if state == "speaking" and not getattr(pipeline.player, "busy", lambda: False)():
                set_state("idle")
            pipeline.release_idle()
            sleep(0.03)
            continue
        pipeline.player.stop()
        set_state("listening")
        show("listening...")
        audio = recorder.record(lambda: is_pressed(hotkey), max_sec)
        set_state("thinking")
        with guard:
            turn = pipeline.process(audio, session)
        show(format_turn(turn))
        on_turn(turn)
        if turn.unclear:
            typed = read_typed("type instead (Enter to skip)> ").strip()
            if typed:
                with guard:
                    turn = pipeline.respond_typed(typed, session)
                show(format_turn(turn))
                on_turn(turn)
        set_state("speaking" if pipeline.opts.get("speak", True) and turn.spoken else "idle")
