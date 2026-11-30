"""Microphone capture (push-to-talk) and queued speaker playback via sounddevice."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

import numpy as np

SAMPLE_RATE = 16000


def _sounddevice() -> Any:
    import sounddevice

    return sounddevice


class Recorder:
    """Records 16 kHz mono float32 audio while `keep_going()` is true."""

    def __init__(self, sd: Any = None, sample_rate: int = SAMPLE_RATE, block_ms: int = 50):
        self.sd, self.sample_rate = sd, sample_rate
        self.block = int(sample_rate * block_ms / 1000)

    def record(self, keep_going: Callable[[], bool], max_sec: float) -> np.ndarray:
        sd = self.sd or _sounddevice()
        frames, total, limit = [], 0, int(max_sec * self.sample_rate)
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32", blocksize=self.block) as stream:
            while total < limit and keep_going():
                data, _overflowed = stream.read(self.block)
                chunk = np.asarray(data, dtype=np.float32).reshape(-1)
                frames.append(chunk)
                total += len(chunk)
        return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)

    def record_utterance(self, stop: Callable[[], bool], max_sec: float, silence_sec: float = 1.0,
                         wait_sec: float = 6.0) -> np.ndarray:
        """Tap-to-talk: record until the speaker pauses (energy endpointing), `stop()` is true, or `max_sec`.

        The first 0.3 s set the noise floor; speech starts when a block is clearly louder; recording ends after
        `silence_sec` of quiet once speech started, or after `wait_sec` if nobody speaks.
        """
        sd = self.sd or _sounddevice()
        block_sec = self.block / self.sample_rate
        frames: list[np.ndarray] = []
        floor_blocks: list[float] = []
        floor, started, quiet = None, False, 0.0
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32", blocksize=self.block) as stream:
            while len(frames) * block_sec < max_sec and not stop():
                data, _overflowed = stream.read(self.block)
                chunk = np.asarray(data, dtype=np.float32).reshape(-1)
                frames.append(chunk)
                rms = float(np.sqrt(np.mean(chunk**2))) if chunk.size else 0.0
                if floor is None:
                    floor_blocks.append(rms)
                    if len(floor_blocks) * block_sec >= 0.3:
                        floor = max(float(np.median(floor_blocks)), 1e-4)
                    continue
                if not started:
                    if rms > max(3 * floor, floor + 0.002):
                        started = True
                    elif len(frames) * block_sec >= wait_sec:
                        break
                    continue
                quiet = quiet + block_sec if rms < max(2 * floor, floor + 0.001) else 0.0
                if quiet >= silence_sec:
                    break
        return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)


class Player:
    """Plays clips one after another on a background thread, so speech can start while the rest is prepared.
    `stop()` drops everything queued and cuts the current clip (interrupt)."""

    def __init__(self, sd: Any = None):
        self.sd = sd
        self._queue: queue.Queue = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._holds = 0
        self.on_stop: list = []

    def _dev(self) -> Any:
        return self.sd or _sounddevice()

    def hold(self) -> None:
        """Count as busy while speech is still being generated for this player."""
        with self._lock:
            self._holds += 1
            self._idle.clear()

    def release(self) -> None:
        with self._lock:
            self._holds = max(0, self._holds - 1)
            if self._holds == 0 and self._queue.empty() and self._worker is None:
                self._idle.set()

    def play(self, audio: np.ndarray, sample_rate: int) -> None:
        """Queue a clip (non-blocking)."""
        with self._lock:
            self._idle.clear()
            self._queue.put((audio, sample_rate))
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="veda-player", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            try:
                audio, rate = self._queue.get(timeout=0.5)
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        if self._holds == 0:
                            self._idle.set()
                        self._worker = None
                        return
                continue
            try:
                dev = self._dev()
                dev.play(audio, rate)
                dev.wait()
            except Exception:  # no audio device: skip the clip rather than crash the assistant
                pass

    def stop(self) -> None:
        """Interrupt: clear the queue and stop the clip that is playing."""
        for hook in list(self.on_stop):
            try:
                hook()
            except Exception:  # a hook must never block an interrupt
                pass
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        try:
            self._dev().stop()
        except Exception:  # nothing playing / no device: stopping is best effort
            pass

    def busy(self) -> bool:
        """True while something is playing or queued."""
        return not self._idle.is_set()

    def wait(self, timeout: float | None = None) -> None:
        """Block until everything queued has played."""
        self._idle.wait(timeout)


def load_audio(path: str) -> np.ndarray:
    """Read any audio file as 16 kHz mono float32 (uses faster-whisper's decoder)."""
    from faster_whisper.audio import decode_audio

    return decode_audio(path, sampling_rate=SAMPLE_RATE)
