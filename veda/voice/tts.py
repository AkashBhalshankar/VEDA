"""Text to speech with Piper (offline ONNX voices for English, Hindi and Telugu)."""

from __future__ import annotations

import queue
import re
import threading
import time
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


# Voices you can switch between. Kokoro voices sound the most human (about twice as fast as real time on this laptop);
# Piper voices are lighter and faster. name -> (engine, voice id or file, gender, how to describe it)
VOICES: dict[str, tuple[str, str, str, str]] = {
    "heart": ("kokoro", "af_heart", "female", "Heart, a warm American woman"),
    "bella": ("kokoro", "af_bella", "female", "Bella, a bright American woman"),
    "nicole": ("kokoro", "af_nicole", "female", "Nicole, a soft calm American woman"),
    "sarah": ("kokoro", "af_sarah", "female", "Sarah, a friendly American woman"),
    "emma": ("kokoro", "bf_emma", "female", "Emma, a British woman"),
    "isabella": ("kokoro", "bf_isabella", "female", "Isabella, a British woman"),
    "adam": ("kokoro", "am_adam", "male", "Adam, an American man"),
    "michael": ("kokoro", "am_michael", "male", "Michael, an American man"),
    "george": ("kokoro", "bm_george", "male", "George, a British man"),
    "jenny": ("piper", "en_GB-jenny_dioco-medium.onnx", "female", "Jenny, a British woman (fast)"),
    "amy": ("piper", "en_US-amy-medium.onnx", "female", "Amy, an American woman (fast)"),
    "lessac": ("piper", "en_US-lessac-medium.onnx", "female", "Lessac, a calm American woman (fast)"),
    "alan": ("piper", "en_GB-alan-medium.onnx", "male", "Alan, a British man (fast)"),
    "ryan": ("piper", "en_US-ryan-medium.onnx", "male", "Ryan, an American man (fast)"),
}
KOKORO_FILES = ("kokoro/kokoro-v1.0.int8.onnx", "kokoro/voices-v1.0.bin")


def pick_voice(text: str, current: str | None, available: list[str] | None = None) -> str | None:
    """'use a female voice' -> a female voice (the next one if already on a female voice); 'ryan' -> ryan;
    'another voice' / 'change your voice' -> the next voice in the list."""
    low = (text or "").lower()
    names = [n for n in VOICES if available is None or n in available]
    for name in names:
        if re.search(rf"\b{name}\b", low):
            return name
    pool = None
    if re.search(r"\b(female|woman|women|girl|lady|feminine)\b", low):
        pool = [n for n in names if VOICES[n][2] == "female"]
    elif re.search(r"\b(male|man|men|boy|masculine|guy)\b", low):
        pool = [n for n in names if VOICES[n][2] == "male"]
    elif re.search(r"\b(another|different|other|change|next|new)\b", low):
        pool = names
    if not pool:
        return None
    if current in pool:
        return pool[(pool.index(current) + 1) % len(pool)]
    return pool[0]


def kokoro_loader(model: Path, voices: Path) -> Any:
    from kokoro_onnx import Kokoro

    return Kokoro(str(model), str(voices))


class Speaker:
    def __init__(self, cfg: dict, player: Any, loader: Callable[[Path], Any] | None = None,
                 kokoro: Callable[[Path, Path], Any] | None = None):
        voice = cfg["voice"]
        self.tts = voice.get("tts") or {}
        load = loader or piper_loader
        models_dir = Path(voice["models_dir"])
        self.player = player
        self._load, self.models_dir = load, models_dir
        self.voices = {lang: Lazy(f"piper {lang}", lambda p=models_dir / rel: load(p))
                       for lang, rel in (voice.get("voices") or {}).items()}
        self.db = cfg.get("paths", {}).get("db_file")
        self.engine, self.kokoro_voice = "piper", "af_heart"
        self._kokoro_load = kokoro or kokoro_loader
        self._kokoro = Lazy("kokoro", lambda: self._kokoro_load(models_dir / KOKORO_FILES[0], models_dir / KOKORO_FILES[1]))  # noqa: E501
        self._gen, self._pending = 0, 0
        self.said: list[tuple[float, str]] = []  # (time, text) of recent sentences, newest last
        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self.current = None
        want = str(self.tts.get("engine", "auto")).lower()
        saved = self._saved()
        if saved in VOICES and self._available(saved) and (want != "piper" or VOICES[saved][0] == "piper"):
            self._use(saved)
        else:
            en = str((voice.get("voices") or {}).get("en", ""))
            piper_name = next((n for n, v in VOICES.items() if v[0] == "piper" and en.endswith(v[1])), None)
            default = str(self.tts.get("kokoro_voice", "heart"))
            if want in ("auto", "kokoro") and default in VOICES and self._available(default):
                self._use(default)
            else:
                self.current = piper_name

    # ---- voices ----
    def kokoro_ready(self) -> bool:
        if not all((self.models_dir / f).is_file() for f in KOKORO_FILES):
            return False
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return self._kokoro_load is not kokoro_loader  # an injected loader (tests)
        return True

    def _available(self, name: str) -> bool:
        engine, ident = VOICES[name][0], VOICES[name][1]
        if engine == "kokoro":
            return self.kokoro_ready()
        return (self.models_dir / "piper" / ident).is_file()

    def available(self) -> list[str]:
        return [n for n in VOICES if self._available(n)]

    def _saved(self) -> str | None:
        if not self.db:
            return None
        try:
            from veda import db
            return db.get_setting(self.db, "voice.en")
        except Exception:  # no database yet (tests, first run)
            return None

    def _use(self, name: str) -> None:
        engine, ident = VOICES[name][0], VOICES[name][1]
        if engine == "kokoro":
            self.engine, self.kokoro_voice = "kokoro", ident
        else:
            self.engine = "piper"
            path = self.models_dir / "piper" / ident
            self.voices["en"] = Lazy("piper en", lambda p=path: self._load(p))
        self.current = name

    def switch(self, text: str) -> tuple[str, dict | None]:
        """Change the English voice from a sentence like 'use a female voice'; remembered for next time."""
        have = self.available()
        if re.search(r"\b(what|which|list)\b.*\bvoices?\b|\bvoices (do you|can you)\b", text or "", re.I):
            names = "; ".join(VOICES[n][3] for n in have)
            return f"I can speak as {names}. Say 'use the emma voice' or 'use a male voice'.", {"voices": have}
        name = pick_voice(text, self.current, have)
        if name is None:
            return "Which voice? Say female, male, or a name: " + ", ".join(have) + ".", None
        self._use(name)
        if self.db:
            from veda import db
            db.set_setting(self.db, "voice.en", name)
        return f"Okay, this is {VOICES[name][3].split(' (')[0]}. Is this one better?", {"voice": name}

    # ---- speaking ----
    def _to_int16(self, audio: np.ndarray) -> np.ndarray:
        if audio.dtype != np.int16:
            audio = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        return audio

    def synthesize(self, text: str, lang: str) -> tuple[np.ndarray, int]:
        if lang == "en" and self.engine == "kokoro":
            ident = self.kokoro_voice
            audio, rate = self._kokoro.get().create(text, voice=ident, speed=float(self.tts.get("kokoro_speed", 1.0)),
                                                    lang="en-gb" if ident.startswith("b") else "en-us")
            return self._pad(self._to_int16(np.asarray(audio)), int(rate)), int(rate)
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
        """Start speaking (non-blocking); the player can stop it. Kokoro is slower than real time on a laptop CPU, so
        it is generated on a background thread, one sentence ahead of what is playing."""
        if not text.strip():
            return
        self.said = [*self.said[-11:], (time.monotonic(), speakable(text))]
        if self.engine == "kokoro" and lang == "en":
            self._enqueue(speakable(text), lang)
            return
        audio, rate = self.synthesize(speakable(text), lang)
        if audio.size:
            self.player.play(audio, rate)

    def _enqueue(self, text: str, lang: str) -> None:
        hold = getattr(self.player, "hold", None)
        if hold:
            hold()  # the player counts as busy while speech is still being generated
        self._pending += 1
        self._queue.put((self._gen, text, lang))
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, name="veda-speaker", daemon=True)
            self._worker.start()

    def _run(self) -> None:
        while True:
            try:
                gen, text, lang = self._queue.get(timeout=1.0)
            except queue.Empty:
                if self._queue.empty():
                    return
                continue
            try:
                if gen == self._gen:
                    audio, rate = self.synthesize(text, lang)
                    if audio.size and gen == self._gen:
                        self.player.play(audio, rate)
            except Exception:  # a failed sentence is skipped, never a crash
                pass
            finally:
                self._pending = max(0, self._pending - 1)
                release = getattr(self.player, "release", None)
                if release:
                    release()

    def recent_spoken(self, window_sec: float = 45.0) -> str:
        """What VEDA has said in the last moments: the microphone's echo of it must not count as you interrupting."""
        cutoff = time.monotonic() - window_sec
        return " ".join(t for at, t in self.said if at >= cutoff)

    def cancel(self) -> None:
        """Drop speech that has not been generated yet (used when you interrupt)."""
        self._gen += 1

    def wait(self, timeout: float = 30.0) -> None:
        """Block until generated speech has been handed to the player (tests, shutdown)."""
        end = time.monotonic() + timeout
        while self._pending and time.monotonic() < end:
            time.sleep(0.01)

    def release_idle(self, idle_sec: float) -> None:
        for lazy in [*self.voices.values(), self._kokoro]:
            lazy.release_if_idle(idle_sec)
