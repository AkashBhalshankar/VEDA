"""Offline translation with NLLB-200 (CTranslate2): Telugu/Hindi -> English for the assistant, and back."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from veda.voice.lazy import Lazy

NLLB_CODES = {"en": "eng_Latn", "te": "tel_Telu", "hi": "hin_Deva"}


def nllb_factory(path: Path) -> tuple[Any, Any]:
    import ctranslate2
    import sentencepiece

    translator = ctranslate2.Translator(str(path), device="cpu", compute_type="int8")
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(Path(path) / "sentencepiece.bpe.model"))
    return translator, tokenizer


def detect_script(text: str) -> str:
    """Guess the language of typed text from its script: Telugu, Devanagari (Hindi) or English."""
    for ch in text:
        if "ఀ" <= ch <= "౿":
            return "te"
        if "ऀ" <= ch <= "ॿ":
            return "hi"
    return "en"


class Translator:
    def __init__(self, cfg: dict, factory: Callable[[Path], tuple[Any, Any]] | None = None):
        path = Path(cfg["voice"]["models_dir"]) / cfg["voice"]["translate_model"]
        load = factory or nllb_factory
        self.model = Lazy("nllb", lambda: load(path))

    def translate(self, text: str, src: str, tgt: str) -> str:
        """Translate line by line (keeps lists readable). Same language or empty text is returned as is."""
        if src == tgt or not text.strip():
            return text
        translator, sp = self.model.get()
        lines = text.splitlines()
        todo = [i for i, line in enumerate(lines) if line.strip()]
        batch = [[NLLB_CODES[src], *sp.encode(lines[i].strip(), out_type=str), "</s>"] for i in todo]
        results = translator.translate_batch(batch, target_prefix=[[NLLB_CODES[tgt]]] * len(batch), beam_size=1,
                                             max_decoding_length=256)
        for i, res in zip(todo, results, strict=True):
            lines[i] = sp.decode(res.hypotheses[0][1:])
        return "\n".join(lines)

    def release_idle(self, idle_sec: float) -> None:
        self.model.release_if_idle(idle_sec)
