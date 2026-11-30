"""Download the speech models VEDA needs into voice.models_dir (default: models/).

    python scripts/setup_voice_models.py

Downloads (about 0.8 GB): Whisper base + small (CTranslate2) and Piper voices for English, Hindi and Telugu.
The Telugu Whisper model and NLLB need a one-time conversion: run scripts/convert_models.ps1
(or copy already converted folders into models/).
"""

from __future__ import annotations

import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from veda.config import load_config  # noqa: E402

PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
VOICES = {
    "en_GB-alan-medium": "en/en_GB/alan/medium/",
    "en_US-lessac-medium": "en/en_US/lessac/medium/",
    "hi_IN-pratham-medium": "hi/hi_IN/pratham/medium/",
    "te_IN-maya-medium": "te/te_IN/maya/medium/",
}
NEED_GB = 1.0


def main() -> int:
    models = Path(load_config(ROOT / "veda.yaml")["voice"]["models_dir"])
    models.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(models).free / 1024**3
    print(f"Models folder: {models} ({free_gb:.1f} GB free, need about {NEED_GB} GB)")
    if free_gb < NEED_GB + 1:
        print("Not enough free space; set voice.models_dir in veda.yaml to a bigger drive.")
        return 1

    from faster_whisper import download_model

    for size in ("base", "small"):
        target = models / "whisper" / size
        if (target / "model.bin").exists():
            print(f"whisper {size}: already there")
            continue
        print(f"whisper {size}: downloading...")
        download_model(size, output_dir=str(target))

    piper = models / "piper"
    piper.mkdir(exist_ok=True)
    for name, folder in VOICES.items():
        for ext in (".onnx", ".onnx.json"):
            target = piper / (name + ext)
            if target.exists():
                continue
            print(f"piper {name}{ext}: downloading...")
            urllib.request.urlretrieve(PIPER + folder + name + ext, target)  # noqa: S310 - fixed https URL

    for needed in ("whisper/telugu-small-ct2", "nllb-200-distilled-600M-ct2"):
        if not (models / needed / "model.bin").exists():
            print(f"missing {needed}: run scripts/convert_models.ps1")
    print("Done. Check with: python -m veda doctor --skip-llm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
