"""Speech to text with faster-whisper: a small base model detects the language (and handles English); Telugu
and Hindi go to their own models because stock small/base Whisper write them in the wrong script."""

from __future__ import annotations

import difflib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from veda.voice.correct import hint_prompt
from veda.voice.lazy import Lazy

log = logging.getLogger("veda.voice")


@dataclass
class Transcript:
    text: str
    language: str
    language_prob: float
    avg_logprob: float
    no_speech_prob: float
    model: str
    confident: bool
    seconds: float = 0.0


def model_path(models_dir: Path, name: str) -> str:
    """A path inside models_dir if it exists there, else the name as given (a Whisper size or absolute path)."""
    candidate = Path(models_dir) / name
    return str(candidate) if candidate.exists() else name


def whisper_factory(models_dir: Path, compute_type: str, cpu_threads: int) -> Callable[[str], Any]:
    def load(path: str) -> Any:
        from faster_whisper import WhisperModel

        # download_root keeps any download (when a size name is configured) on the models drive, not C:
        return WhisperModel(path, device="cpu", compute_type=compute_type, cpu_threads=cpu_threads,
                            download_root=str(Path(models_dir) / "whisper"))

    return load


def pick_language(info: Any, allowed: list[str]) -> tuple[str, float]:
    """Best language among the allowed ones (Whisper may say 'ta' for Telugu or 'ur' for Hindi)."""
    probs = dict(info.all_language_probs or [(info.language, info.language_probability)])
    best = max(allowed, key=lambda lang: probs.get(lang, 0.0))
    return best, float(probs.get(best, 0.0))


class SpeechToText:
    def __init__(self, cfg: dict, factory: Callable[[str], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        voice = cfg["voice"]
        self.opts, self.languages, self.clock = voice["stt"], list(voice["languages"]), clock
        forced = str(voice.get("language") or "auto").lower()
        self.forced = forced if forced in self.languages else None
        models_dir = Path(voice["models_dir"])
        load = factory or whisper_factory(models_dir, self.opts["compute_type"], int(self.opts["cpu_threads"]))
        base = model_path(models_dir, self.opts["model"])
        self.base = Lazy(f"whisper {self.opts['model']}", lambda: load(base), clock)
        wake_name = self.opts.get("wake_model") or self.opts["model"]  # a lighter model can do the "Hey Veda" check
        if wake_name == self.opts["model"]:
            self.fast = self.base
        else:
            wake_path = model_path(models_dir, wake_name)
            self.fast = Lazy(f"whisper {wake_name}", lambda: load(wake_path), clock)
        self.fast_name = wake_name
        self.refine_command = bool(self.opts.get("refine_command", False))
        self.by_lang = {}
        for lang, name in (self.opts.get("models") or {}).items():
            path = model_path(models_dir, name)
            self.by_lang[lang] = Lazy(f"whisper {name}", lambda p=path: load(p), clock)

    def transcribe(self, audio: np.ndarray) -> Transcript:
        """Detect the language, transcribe with the right model and judge confidence."""
        start = self.clock()
        secs = audio.size / 16000
        # a short command gets a wider search (measured: fewer mistakes, ~0.2 s slower); long speech stays fast
        beam = int(self.opts.get("beam_size", 5)) if secs <= float(self.opts.get("beam_max_sec", 10)) else 1
        kwargs = {"beam_size": beam, "without_timestamps": True, "condition_on_previous_text": False}
        used = self.opts["model"]
        # the command-word hint helps short commands but makes Whisper repeat them over long speech
        hint = self._hint() if secs <= float(self.opts.get("hint_max_sec", 8)) else ""
        if self.forced:  # language fixed in config: skip detection
            lang, prob = self.forced, 1.0
            model = self.by_lang.get(lang, self.base)
            opts = {**kwargs, "initial_prompt": hint} if lang == "en" and hint else kwargs
            segments, _ = model.get().transcribe(audio, language=lang, **opts)
            used = self.opts["models"][lang] if lang in self.by_lang else used
        else:
            segments, info = self.base.get().transcribe(audio, **kwargs)  # segments decode lazily
            lang, prob = pick_language(info, self.languages)
            if lang in self.by_lang:
                segments, _ = self.by_lang[lang].get().transcribe(audio, language=lang, **kwargs)
                used = self.opts["models"][lang]
            elif lang != info.language:
                segments, _ = self.base.get().transcribe(audio, language=lang, **kwargs)
        segs = list(segments)
        text = " ".join(s.text.strip() for s in segs).strip()
        text = self._unecho(text, hint)
        avg = float(np.mean([s.avg_logprob for s in segs])) if segs else -10.0
        no_speech = float(max((s.no_speech_prob for s in segs), default=1.0))
        confident = (bool(text) and avg >= float(self.opts["min_avg_logprob"])
                     and no_speech <= float(self.opts["max_no_speech_prob"]))
        result = Transcript(text, lang, prob, avg, no_speech, used, confident, self.clock() - start)
        log.info("stt %s (%.2f) via %s in %.1fs, logprob %.2f: %s", lang, prob, used, result.seconds, avg, text)
        return result

    def _hint(self) -> str:
        """Words VEDA understands, given to Whisper as a prompt so command words are heard correctly."""
        return hint_prompt() if self.opts.get("hints", True) else ""

    def _with_hint(self, kwargs: dict) -> dict:
        hint = self._hint()
        return {**kwargs, "initial_prompt": hint} if hint else kwargs

    @staticmethod
    def _unecho(text: str, hint: str) -> str:
        """On silence or noise Whisper sometimes just repeats its prompt: treat that as nothing heard."""
        if hint and text and difflib.SequenceMatcher(None, text.lower(), hint.lower()).ratio() > 0.85:
            return ""
        return text

    def transcribe_as(self, audio: np.ndarray, language: str) -> Transcript:
        """One fast pass with the base model in a fixed language (used to check for the wake phrase)."""
        start = self.clock()
        extra = self._with_hint({}) if language == "en" else {}
        segments, _ = self.fast.get().transcribe(audio, language=language, beam_size=1, without_timestamps=True,
                                                 condition_on_previous_text=False, **extra)
        segs = list(segments)
        text = self._unecho(" ".join(s.text.strip() for s in segs).strip(), self._hint())
        avg = float(np.mean([s.avg_logprob for s in segs])) if segs else -10.0
        no_speech = float(max((s.no_speech_prob for s in segs), default=1.0))
        return Transcript(text, language, 1.0, avg, no_speech, self.fast_name, bool(text),
                          self.clock() - start)

    def detect_language(self, audio: np.ndarray) -> str:
        """Most likely allowed language (forced language from config wins)."""
        if self.forced:
            return self.forced
        lang, _prob, probs = self.fast.get().detect_language(audio)
        best = max(self.languages, key=lambda code: dict(probs).get(code, 0.0))
        return best

    def release_idle(self, idle_sec: float) -> None:
        for lazy in {id(x): x for x in [self.base, self.fast, *self.by_lang.values()]}.values():
            lazy.release_if_idle(idle_sec)
