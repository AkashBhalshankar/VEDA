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
    text = re.sub(r"\bRs\.? ?(\d[\d,]*(?:\.\d+)?)", lambda m: m.group(1).replace(",", "") + " rupees", text)
    text = text.replace("|", ", ").replace("->", " to ").replace("%", " percent").replace("_", " ")
    text = re.sub(r"(\d)\s?GB\b", r"\1 gigabytes", text)
    text = re.sub(r"(\d)\s?MB\b", r"\1 megabytes", text)
    text = re.sub(r"(\d)\s?KB\b", r"\1 kilobytes", text)
    return re.sub(r"\s+", " ", text).strip()


class Speaker:
    def __init__(self, cfg: dict, player: Any, loader: Callable[[Path], Any] | None = None):
        voice = cfg["voice"]
        self.tts = voice.get("tts") or {}
        load = loader or piper_loader
        models_dir = Path(voice["models_dir"])
        self.player = player
        self.voices = {lang: Lazy(f"piper {lang}", lambda p=models_dir / rel: load(p))
                       for lang, rel in (voice.get("voices") or {}).items()}

    def synthesize(self, text: str, lang: str) -> tuple[np.ndarray, int]:
        holder = self.voices.get(lang) or self.voices["en"]
        chunks = list(holder.get().synthesize(text, self._syn_config()))
        if not chunks:
            return np.zeros(0, dtype=np.int16), 22050
        rate = int(chunks[0].sample_rate)
        gap = np.zeros(int(rate * float(self.tts.get("sentence_pause_sec", 0.25))), dtype=np.int16)
        parts: list[np.ndarray] = []
        for chunk in chunks:  # a short pause between sentences sounds like a person, not a stream
            if parts:
                parts.append(gap)
            parts.append(chunk.audio_int16_array)
        return self._pad(np.concatenate(parts), rate), rate

    def _pad(self, audio: np.ndarray, rate: int) -> np.ndarray:
        """Silent lead-in with a tiny fade-in, and a silent tail: Bluetooth earbuds wake up late and would clip the
        first syllable or the last word of a short phrase."""
        fade = min(int(rate * 0.008), len(audio))
        if fade:
            audio = audio.copy()
            audio[:fade] = (audio[:fade] * np.linspace(0.0, 1.0, fade)).astype(np.int16)
        lead = np.zeros(int(rate * float(self.tts.get("lead_in_sec", 0.12))), dtype=np.int16)
        tail = np.zeros(int(rate * float(self.tts.get("tail_sec", 0.2))), dtype=np.int16)
        return np.concatenate([lead, audio, tail])

    def _syn_config(self) -> Any:
        """Voice character: slower and steadier reads clearer and less robotic."""
        try:
            from piper import SynthesisConfig
        except ImportError:  # old piper: use the voice's own defaults
            return None
        return SynthesisConfig(length_scale=float(self.tts.get("length_scale", 1.08)),
                               noise_scale=float(self.tts.get("noise_scale", 0.667)),
                               noise_w_scale=float(self.tts.get("noise_w", 0.8)))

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
