"""Light noise suppression: spectral gating in numpy (no PyTorch).

The quietest frames of the clip give a per-frequency noise profile; each time-frequency bin is then scaled by a
soft (Wiener-like) mask. This removes steady noise such as fans and hum; it is a CPU-friendly stand-in for
DeepFilterNet (which needs PyTorch, ~1 GB).
"""

from __future__ import annotations

import numpy as np


def denoise(audio: np.ndarray, n_fft: int = 512, hop: int = 128, strength: float = 1.5,
            noise_quantile: float = 0.15) -> np.ndarray:
    """Return a denoised copy of a mono float32 signal (same length)."""
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size < n_fft * 4:
        return audio.copy()
    window = np.hanning(n_fft).astype(np.float32)
    padded = np.pad(audio, (n_fft, n_fft), mode="reflect")
    count = 1 + (len(padded) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(count)[:, None]
    spec = np.fft.rfft(padded[idx] * window, axis=1)
    mag = np.abs(spec)

    energy = mag.sum(axis=1)
    quiet = np.argsort(energy)[: max(1, int(count * noise_quantile))]
    threshold = mag[quiet].mean(axis=0) + strength * mag[quiet].std(axis=0)
    mask = mag**2 / (mag**2 + threshold**2 + 1e-12)
    kernel = np.ones(3) / 3  # smooth over time to avoid "musical noise"
    mask = np.apply_along_axis(lambda m: np.convolve(m, kernel, mode="same"), 0, mask)

    frames = np.fft.irfft(spec * mask, n=n_fft, axis=1) * window
    out = np.zeros(len(padded), dtype=np.float64)
    norm = np.zeros(len(padded), dtype=np.float64)
    for i in range(count):
        out[i * hop: i * hop + n_fft] += frames[i]
        norm[i * hop: i * hop + n_fft] += window**2
    out = out / np.maximum(norm, 1e-8)
    return out[n_fft: n_fft + len(audio)].astype(np.float32)
