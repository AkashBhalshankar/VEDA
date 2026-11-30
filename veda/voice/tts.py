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


# English voices you can switch between: name -> (file in models/piper, gender, how to describe it)
VOICES: dict[str, tuple[str, str, str]] = {
    "jenny": ("en_GB-jenny_dioco-medium.onnx", "female", "Jenny, a British woman"),
    "amy": ("en_US-amy-medium.onnx", "female", "Amy, an American woman"),
    "lessac": ("en_US-lessac-medium.onnx", "female", "Lessac, a calm American woman"),
    "alan": ("en_GB-alan-medium.onnx", "male", "Alan, a British man"),
    "ryan": ("en_US-ryan-medium.onnx", "male", "Ryan, an American man"),
}


def pick_voice(text: str, current: str | None) -> str | None:
    """'use a female voice' -> a female voice (the next one if already on a female voice); 'ryan' -> ryan;
    'another voice' / 'change your voice' -> the next voice in the list."""
    low = (text or "").lower()
    for name in VOICES:
        if re.search(rf"\b{name}\b", low):
            return name
    names = list(VOICES)
    pool = None
    if re.search(r"\b(female|woman|women|girl|lady|feminine)\b", low):
        pool = [n for n in names if VOICES[n][1] == "female"]
    elif re.search(r"\b(male|man|men|boy|masculine|guy)\b", low):
        pool = [n for n in names if VOICES[n][1] == "male"]
    elif re.search(r"\b(another|different|other|change|next|new)\b", low):
        pool = names
    if not pool:
        return None
    if current in pool:
        return pool[(pool.index(current) + 1) % len(pool)]
    return pool[0]


class Speaker:
    def __init__(self, cfg: dict, player: Any, loader: Callable[[Path], Any] | None = None):
        voice = cfg["voice"]
        self.tts = voice.get("tts") or {}
        load = loader or piper_loader
        models_dir = Path(voice["models_dir"])
        self.player = player
        self._load, self.models_dir = load, models_dir
        self.voices = {lang: Lazy(f"piper {lang}", lambda p=models_dir / rel: load(p))
                       for lang, rel in (voice.get("voices") or {}).items()}
        self.db = cfg.get("paths", {}).get("db_file")
        self.current = None
        saved = self._saved()
        if saved in VOICES and (models_dir / "piper" / VOICES[saved][0]).is_file():
            self._use(saved)
        else:
            en = str((voice.get("voices") or {}).get("en", ""))
            self.current = next((n for n, v in VOICES.items() if en.endswith(v[0])), None)

    def _saved(self) -> str | None:
        if not self.db:
            return None
        try:
            from veda import db
            return db.get_setting(self.db, "voice.en")
        except Exception:  # no database yet (tests, first run)
            return None

    def _use(self, name: str) -> None:
        path = self.models_dir / "piper" / VOICES[name][0]
        self.voices["en"] = Lazy("piper en", lambda p=path: self._load(p))
        self.current = name

    def switch(self, text: str) -> tuple[str, dict | None]:
        """Change the English voice from a sentence like 'use a female voice'; remembered for next time."""
        if re.search(r"\b(what|which|list)\b.*\bvoices?\b|\bvoices (do you|can you)\b", text or "", re.I):
            names = "; ".join(v[2] for v in VOICES.values())
            return f"I can speak as {names}. Say 'use the amy voice' or 'use a male voice'.", {"voices": list(VOICES)}
        name = pick_voice(text, self.current)
        if name is None:
            return "Which voice? Say female, male, or a name: " + ", ".join(VOICES) + ".", None
        if not (self.models_dir / "piper" / VOICES[name][0]).is_file():
            return f"The {name} voice isn't downloaded yet.", None
        self._use(name)
        if self.db:
            from veda import db
            db.set_setting(self.db, "voice.en", name)
        return f"Okay, this is {VOICES[name][2]}. Is this one better?", {"voice": name}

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
