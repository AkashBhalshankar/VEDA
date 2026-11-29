"""Text to speech with Piper (offline ONNX voices for English, Hindi and Telugu)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from veda.voice.lazy import Lazy


def piper_loader(path: Path) -> Any:
    from piper import PiperVoice

    return PiperVoice.load(str(path))


def speakable(text: str) -> str:
    """Make a reply nicer to hear: arrows, units and symbols spoken as words."""
    text = text.replace("->", " to ").replace("%", " percent")
    text = re.sub(r"(\d)\s?GB\b", r"\1 gigabytes", text)
    text = re.sub(r"(\d)\s?MB\b", r"\1 megabytes", text)
    text = re.sub(r"(\d)\s?KB\b", r"\1 kilobytes", text)
    return re.sub(r"\s+", " ", text).strip()


class Speaker:
    def __init__(self, cfg: dict, player: Any, loader: Callable[[Path], Any] | None = None):
        voice = cfg["voice"]
        load = loader or piper_loader
        models_dir = Path(voice["models_dir"])
        self.player = player
        self.voices = {lang: Lazy(f"piper {lang}", lambda p=models_dir / rel: load(p))
                       for lang, rel in (voice.get("voices") or {}).items()}

    def synthesize(self, text: str, lang: str) -> tuple[np.ndarray, int]:
        holder = self.voices.get(lang) or self.voices["en"]
        chunks = list(holder.get().synthesize(text))
        if not chunks:
            return np.zeros(0, dtype=np.int16), 22050
        return np.concatenate([c.audio_int16_array for c in chunks]), int(chunks[0].sample_rate)

    def speak(self, text: str, lang: str) -> None:
        """Start speaking (non-blocking); the player can stop it."""
        if not text.strip():
            return
        audio, rate = self.synthesize(speakable(text), lang)
        if audio.size:
            self.player.play(audio, rate)

    def release_idle(self, idle_sec: float) -> None:
        for lazy in self.voices.values():
            lazy.release_if_idle(idle_sec)
