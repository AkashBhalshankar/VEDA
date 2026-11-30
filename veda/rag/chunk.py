"""Split text into overlapping chunks at paragraph / sentence boundaries."""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _pieces(text: str, size: int) -> list[str]:
    """Paragraphs, with oversized ones split into sentences and then hard-cut."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            out.append(para)
            continue
        for sentence in _SENTENCE.split(para):
            while len(sentence) > size:  # no punctuation at all (code, tables): cut at a space if possible
                cut = sentence.rfind(" ", 0, size)
                cut = cut if cut > size // 2 else size
                out.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if sentence:
                out.append(sentence)
    return out


def chunk_text(text: str, size: int = 900, overlap: int = 150, max_chunks: int = 200) -> list[str]:
    """Chunks of about `size` characters; each starts with the tail of the previous one (`overlap`)."""
    text = (text or "").strip()
    if not text:
        return []
    chunks: list[str] = []
    current = ""
    for piece in _pieces(text, size):
        if current and len(current) + len(piece) + 1 > size:
            chunks.append(current)
            tail = current[-overlap:] if overlap > 0 else ""
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail  # start the overlap on a word boundary
            current = (tail + " " + piece).strip() if tail else piece
        else:
            current = (current + "\n" + piece).strip() if current else piece
        if len(chunks) >= max_chunks:
            return chunks
    if current and len(chunks) < max_chunks:
        chunks.append(current)
    return chunks
