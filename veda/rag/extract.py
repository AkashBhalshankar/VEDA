"""Turn a file into plain text. Every extractor is defensive: a bad file yields a reason, never an exception."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("veda.rag")

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini",
             ".cfg", ".xml", ".html", ".htm", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".cpp", ".h",
             ".cs", ".go", ".rs", ".sql", ".sh", ".ps1", ".bat", ".tex", ".rtf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
DOC_EXTS = {".pdf", ".docx"}
ALL_EXTS = TEXT_EXTS | IMAGE_EXTS | DOC_EXTS

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t\r\f\v]+")
_BLANKS = re.compile(r"\n{3,}")


@dataclass
class Extracted:
    """Text of a file, or `reason` when nothing could be read (the file is then skipped, not failed)."""

    text: str = ""
    reason: str = ""
    kind: str = ""


def clean(text: str) -> str:
    """Normalize whitespace but keep paragraph breaks (the chunker splits on them)."""
    text = text.replace("\x00", " ")
    text = _SPACE.sub(" ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return _BLANKS.sub("\n\n", text).strip()


def _read_text(path: Path, limit: int) -> str:
    data = path.read_bytes()[:limit]
    # utf-16 only with a BOM: without one it "decodes" any even-length bytes into nonsense
    encodings = ["utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else []
    for enc in (*encodings, "utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    if path.suffix.lower() in (".html", ".htm", ".xml"):
        text = _TAG.sub(" ", text)
    return text


def _read_pdf(path: Path, max_pages: int) -> Extracted:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        return Extracted(reason="encrypted PDF", kind="pdf")
    parts = []
    for page in reader.pages[:max_pages]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # one broken page should not lose the rest
            continue
    text = "\n\n".join(parts)
    if not text.strip():
        return Extracted(reason="PDF has no text layer (scanned?)", kind="pdf")
    return Extracted(text, kind="pdf")


def _read_docx(path: Path) -> Extracted:
    import docx

    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))
    return Extracted("\n".join(parts), kind="docx")


class Ocr:
    """RapidOCR, loaded on first use (it is optional: without it images are indexed by file name only)."""

    def __init__(self) -> None:
        self._engine = None
        self._missing = False

    @property
    def available(self) -> bool:
        if self._engine is None and not self._missing:
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
            except Exception as exc:  # not installed / model load failure
                log.info("OCR unavailable: %s", exc)
                self._missing = True
        return self._engine is not None

    def read(self, path: Path) -> str:
        return self.read_array(str(path))

    def read_array(self, image) -> str:
        """Text in an image file path or a numpy array (reading order, one line per text box)."""
        if not self.available:
            return ""
        result, _ = self._engine(image)
        return "\n".join(line[1] for line in (result or []))


def extract(path: Path, opts: dict, ocr: Ocr | None = None) -> Extracted:
    """Extract text from `path` according to its type and the size limits in `opts` (the `rag` config)."""
    ext = path.suffix.lower()
    try:
        size = path.stat().st_size
        limit = int(float(opts.get("max_file_mb", 20)) * 1024 * 1024)
        if size == 0:
            return Extracted(reason="empty file")
        if ext in TEXT_EXTS:
            return Extracted(clean(_read_text(path, min(size, limit))), kind="text")
        if size > limit:
            return Extracted(reason=f"larger than {opts.get('max_file_mb', 20)} MB")
        if ext == ".pdf":
            out = _read_pdf(path, int(opts.get("max_pdf_pages", 200)))
        elif ext == ".docx":
            out = _read_docx(path)
        elif ext in IMAGE_EXTS:
            if not opts.get("ocr", True):
                return Extracted(reason="OCR is off", kind="image")
            engine = ocr or Ocr()
            if not engine.available:
                return Extracted(reason="OCR not installed", kind="image")
            if size > float(opts.get("ocr_max_mb", 10)) * 1024 * 1024:
                return Extracted(reason="image too large for OCR", kind="image")
            out = Extracted(engine.read(path), kind="image")
        else:
            return Extracted(reason="unsupported type")
    except Exception as exc:  # corrupt file, password, odd encoding...
        return Extracted(reason=f"unreadable ({type(exc).__name__})")
    out.text = clean(out.text)
    if not out.text and not out.reason:
        out.reason = "no text found"
    return out
