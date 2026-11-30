"""Voice turn: audio -> denoise -> VAD -> STT -> (translate) -> assistant -> (translate back) -> speak.

The assistant and safety layer are the same as for typed chat, so "yes, do it" and "undo that" work by voice.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from veda import persona
from veda.agent.assistant import Assistant, Session
from veda.agent.router import route
from veda.voice.audio import SAMPLE_RATE, Player, Recorder
from veda.voice.correct import Corrector
from veda.voice.denoise import denoise
from veda.voice.stt import SpeechToText
from veda.voice.translate import Translator, detect_script
from veda.voice.tts import Speaker
from veda.voice.vad import speech_only

log = logging.getLogger("veda.voice")

NON_TOOL = {"smalltalk", "confirm", "confirm_again", "cancel", "undo", "help", "llm", "llm_error",
            "fun_joke", "fun_wisdom", "fun_motivate", "persona_switch", "dictation_text", "dictation_stop",
            "study_quiz", "study_answer", "study_reveal"}  # they already speak in character
STOP_PHRASES = {"stop", "stop talking", "stop it", "be quiet", "quiet", "shut up", "enough", "silence"}
MIN_SPEECH_SEC = 0.3
TAP_SEC = 0.5  # hotkey released faster than this = tap-to-talk instead of hold-to-talk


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
    intent: str | None = None
    data: Any = None


def auto_gain(audio: np.ndarray, target_peak: float = 0.6, max_gain: float = 12.0) -> tuple[np.ndarray, float]:
    """Boost quiet clips (laptop mics are often very low) so speech detection and STT see a normal level."""
    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak <= 1e-6 or peak >= target_peak:
        return audio, 1.0
    gain = min(max_gain, target_peak / peak)
    return np.clip(audio * gain, -1.0, 1.0).astype(np.float32), gain


def spoken_summary(text: str, max_chars: int) -> str:
    """Speak whole sentences only: as many of the first line's sentences as fit, never cut mid-sentence.

    Anything left over (more sentences or more lines) is pointed to the screen.
    """
    lines = [line for line in (text or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", lines[0].strip())
    kept = [sentences[0]]
    for sentence in sentences[1:]:
        if len(" ".join(kept + [sentence])) > max_chars:
            break
        kept.append(sentence)
    more = len(lines) > 1 or len(kept) < len(sentences)
    out = " ".join(kept)
    if more and out[-1] not in ".!?":
        out += "."
    return out + (" The details are on screen." if more else "")


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text.lower()).strip()


class VoicePipeline:
    def __init__(self, cfg: dict, assistant: Assistant, stt: Any = None, translator: Any = None,
                 speaker: Any = None, player: Any = None, vad: Callable[[np.ndarray], np.ndarray] | None = None,
                 denoiser: Callable[[np.ndarray], np.ndarray] = denoise, clock: Callable[[], float] = time.monotonic):
        self.cfg, self.opts, self.assistant = cfg, cfg["voice"], assistant
        self.player = player or Player()
        self.stt = stt or SpeechToText(cfg)
        self.translator = translator or Translator(cfg)
        self.speaker = speaker or Speaker(cfg, self.player)
        threshold = float(self.opts.get("vad_threshold", 0.4))
        self.vad = vad or (lambda a: speech_only(a, threshold=threshold))
        self.denoiser, self.clock = denoiser, clock
        self.last_stats: dict = {}
        self.corrector = Corrector(cfg)
        self.interrupted = threading.Event()  # set when you talk over VEDA: stop speaking and stop writing
        if hasattr(self.assistant, "llm") and self.assistant.llm is not None:
            with contextlib.suppress(AttributeError):
                self.assistant.llm.cancel = self.interrupted.is_set
        if hasattr(self.speaker, "cancel") and hasattr(self.player, "on_stop"):
            self.player.on_stop.append(self.speaker.cancel)  # interrupting also drops speech still being generated
        if hasattr(self.speaker, "switch"):
            self.assistant.registry.voice_ctl = self.speaker  # "use a female voice"

    def prepare(self, audio: np.ndarray) -> tuple[np.ndarray, dict]:
        """Level-normalize, find speech on the original signal, then (optionally) use a denoised version for STT.

        Speech detection runs before denoising: on short push-to-talk clips the denoiser can mistake soft speech
        for noise. The denoised clip is used only if it keeps most of the detected speech.
        """
        audio = np.asarray(audio, dtype=np.float32)
        gained, gain = auto_gain(audio)
        speech = self.vad(gained)  # boosted copy only to *find* speech on quiet mics
        if speech.size and self.opts.get("denoise", True):
            cleaned = self.vad(self.denoiser(gained))
            if cleaned.size >= 0.5 * speech.size:
                speech = cleaned
        # Whisper gets the original level: it normalizes internally, and boosting only amplifies noise
        # (measured: x12 boost turned "Hey Veda, how is my computer doing?" into "It's a day better ...").
        speech = (speech / gain).astype(np.float32) if gain != 1.0 else speech
        stats = {"seconds": round(audio.size / SAMPLE_RATE, 2), "rms": round(float(np.sqrt(np.mean(audio**2)))
                 if audio.size else 0.0, 5), "peak": round(float(np.abs(audio).max()) if audio.size else 0.0, 4),
                 "gain": round(gain, 1), "speech_seconds": round(speech.size / SAMPLE_RATE, 2)}
        self.last_stats = stats
        log.info("voice clip %s", stats)
        return speech, stats

    def process(self, audio: np.ndarray, session: Session) -> VoiceTurn:
        """One spoken turn."""
        t0 = self.clock()
        timings: dict[str, float] = {}
        speech, _stats = self.prepare(audio)
        timings["vad"] = self.clock() - t0
        return self.process_speech(speech, session, timings, t0)

    def process_speech(self, speech: np.ndarray, session: Session, timings: dict | None = None,
                       t0: float | None = None) -> VoiceTurn:
        """A turn from already-cleaned speech (the wake loop prepares segments itself)."""
        timings = dict(timings or {})
        t0 = self.clock() if t0 is None else t0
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

    def interrupt(self) -> None:
        """You started talking: cut the speech now, drop what is queued, and stop the model writing more."""
        self.interrupted.set()
        self.player.stop()

    def spoken_recently(self) -> str:
        fn = getattr(self.speaker, "recent_spoken", None)
        return fn() if fn else ""

    def respond(self, english: str, lang: str, session: Session, heard: str | None = None) -> VoiceTurn:
        """Answer English text and speak the reply in `lang` (also used for typed fallback)."""
        if _normalize(english) in STOP_PHRASES:
            self.player.stop()
            return VoiceTurn(heard or english, lang, english, "Okay.", "")
        t0 = self.clock()
        self.interrupted.clear()
        speak = self.opts.get("speak", True)
        heard_text = english
        dictating = getattr(self.assistant, "dictating", lambda: False)()  # typed as said: never "corrected"
        meant = None if dictating else self.corrector.explicit(english)  # "no, I said record my video": learn it
        if dictating:
            how = "none"
        elif meant:
            english, how = meant, "explicit"
        else:
            english, how = self.corrector.fix(english)  # near-miss words fixed before acting
        quick = dictating or route(english) is not None  # a rule answers it instantly
        chat = bool(speak and lang == "en" and not quick and self.opts.get("stream_speech", True)
                    and getattr(self.assistant.llm, "is_chat", lambda _t: False)(english))
        said: list[str] = []
        first: dict[str, float] = {}
        room = int(self.opts.get("max_spoken_chars", 300)) * 2

        def on_sentence(sentence: str) -> None:
            """Speak each finished sentence while the model writes the next one (the player queues them)."""
            if self.interrupted.is_set():
                return  # you interrupted: do not speak what the model wrote after that
            if sum(len(x) for x in said) < room:
                self.speaker.speak(sentence, "en")
                said.append(sentence)
                first.setdefault("t", self.clock())

        if speak and not quick and not chat:  # slow path (tools / code): say so instead of going silent
            thinking = persona.line(self.cfg, "thinking")
            self.speaker.speak(thinking if lang == "en" else self.translator.translate(thinking, "en", lang), lang)
        reply = self.assistant.handle(english, session, on_sentence=on_sentence if chat else None)
        t1 = self.clock()
        self.corrector.observe(meant or heard_text, english, how, reply.intent)
        if said:  # already spoken while it was being written
            spoken, first_audio = " ".join(said), first["t"]
        else:
            said_as = reply.data.get("spoken") if isinstance(reply.data, dict) else None
            summary = said_as if said_as is not None else spoken_summary(reply.text, int(self.opts.get("max_spoken_chars", 300)))  # noqa: E501
            is_tool_answer = reply.intent and reply.intent not in NON_TOOL
            if lang == "en" and is_tool_answer and summary:  # "Certainly, sir." before a tool answer
                summary = (persona.ack(self.cfg, len(session.history)) + " " + summary).strip()
            if how == "explicit" and lang == "en":
                summary = ("Sorry about that, I'll remember. " + summary).strip()
            spoken = summary if lang == "en" else self.translator.translate(summary, "en", lang)
            first_audio = None
            if speak and spoken and not self.interrupted.is_set():
                self.speaker.speak(spoken, lang)  # one clip: smooth speech without gaps between pieces
                first_audio = self.clock()
        timings = {"assistant": t1 - t0, "speech_out": self.clock() - t1}
        if first_audio is not None:
            timings["to_first_audio"] = first_audio - t0
        return VoiceTurn(heard or english, lang, english, reply.text, spoken, timings=timings,
                         proposal=reply.proposal, intent=reply.intent, data=reply.data)

    def respond_canned(self, reply: str, english: str, lang: str, heard: str = "") -> VoiceTurn:
        """Speak a fixed short reply (e.g. "Yes?" after the wake word) without asking the assistant."""
        spoken = reply if lang == "en" else self.translator.translate(reply, "en", lang)
        if self.opts.get("speak", True):
            self.speaker.speak(spoken, lang)
        return VoiceTurn(heard, lang, english, reply, spoken)

    def respond_typed(self, text: str, session: Session) -> VoiceTurn:
        """Typed fallback: Telugu or Hindi script is translated first, so a typed correction works too."""
        lang = detect_script(text)
        english = text if lang == "en" else self.translator.translate(text, lang, "en")
        return self.respond(english, lang, session, heard=text)

    @property
    def unclear_text(self) -> str:
        return persona.line(self.cfg, "unclear")

    def _unclear(self, heard: str, lang: str, timings: dict) -> VoiceTurn:
        text = self.unclear_text
        if self.opts.get("speak", True):
            self.speaker.speak(text, "en")
        return VoiceTurn(heard, lang, reply=text, spoken=text, unclear=True, timings=timings)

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

    show(f"Hold {hotkey} while speaking, or tap it and speak. Say 'stop' to interrupt, Ctrl+C to quit.")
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
        if audio.size < TAP_SEC * SAMPLE_RATE:  # a quick tap: keep listening until the speaker pauses
            show("listening (tap mode: stops when you pause, or tap again)...")
            audio = recorder.record_utterance(lambda: is_pressed(hotkey), max_sec)
            while is_pressed(hotkey):  # a second tap ended it: wait for release so it does not start a new turn
                sleep(0.02)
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
