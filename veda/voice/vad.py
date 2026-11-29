"""Voice activity detection with the Silero VAD model bundled in faster-whisper (ONNX, offline)."""

from __future__ import annotations

import numpy as np

from veda.voice.audio import SAMPLE_RATE


def speech_only(audio: np.ndarray, threshold: float = 0.5, min_silence_ms: int = 400,
                pad_ms: int = 200) -> np.ndarray:
    """Keep only the speech parts of the clip; returns an empty array when nobody spoke."""
    from faster_whisper.vad import VadOptions, collect_chunks, get_speech_timestamps

    audio = np.asarray(audio, dtype=np.float32)
    if audio.size == 0:
        return audio
    opts = VadOptions(threshold=threshold, min_silence_duration_ms=min_silence_ms, speech_pad_ms=pad_ms)
    stamps = get_speech_timestamps(audio, opts, sampling_rate=SAMPLE_RATE)
    if not stamps:
        return np.zeros(0, dtype=np.float32)
    chunks, _ = collect_chunks(audio, stamps, sampling_rate=SAMPLE_RATE)
    return np.concatenate(chunks).astype(np.float32)
