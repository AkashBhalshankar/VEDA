"""Windows microphone input level (optional): a louder mic means a cleaner signal, less amplified noise."""

from __future__ import annotations

import logging

log = logging.getLogger("veda.voice")


def set_input_level(level: float | None) -> float | None:
    """Set the default microphone's volume (0.0 to 1.0). Returns the level now, or None if it was left alone."""
    if level is None:
        return None
    try:
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        mic = AudioUtilities.GetMicrophone()
        vol = cast(mic.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        before = vol.GetMasterVolumeLevelScalar()
        vol.SetMasterVolumeLevelScalar(max(0.0, min(1.0, float(level))), None)
        log.info("microphone input level %.0f%% -> %.0f%%", before * 100, float(level) * 100)
        return float(level)
    except Exception as exc:  # not Windows, no pycaw, or no microphone: hearing still works at the current level
        log.info("could not set the microphone level: %s", exc)
        return None
