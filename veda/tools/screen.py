"""Read the text on your screen: a screenshot (kept only in memory) run through the local OCR."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np


def grab_screen() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def read_screen(ocr: Any, grab: Callable[[], Any] = grab_screen) -> str:
    """Text found on the primary screen, top to bottom ('' if none, or OCR is not installed)."""
    if not ocr.available:
        raise RuntimeError("OCR is not installed (pip install rapidocr-onnxruntime)")
    image = grab()
    result = ocr.read_array(np.asarray(image.convert("RGB")))
    return result.strip()
