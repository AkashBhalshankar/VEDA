"""File intelligence (Phase 4): extraction, chunking, the index, incremental indexing, hybrid search, tools."""
# covers: F1, F2, F3, F4, P1

import hashlib
import os
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from veda.agent.assistant import Assistant, Session
from veda.agent.registry import Registry
from veda.agent.router import route
from veda.rag.chunk import chunk_text
from veda.rag.embed import EmbedError, OllamaEmbedder
from veda.rag.extract import Ocr, extract
from veda.rag.indexer import Indexer, is_secret_name
from veda.rag.search import Searcher, parse_query
from veda.rag.service import RagService
from veda.rag.store import Store, fts_query, name_tokens

# ---- helpers -------------------------------------------------------------------------------------


class HashEmbedder:
    """Deterministic stand-in for Ollama: hashed bag of words, so similar wording = similar vectors."""

    def __init__(self, down=False):
        self.down, self.calls = down, 0

    def _vec(self, text):
        v = np.zeros(256, dtype=np.float32)
        for w in re.findall(r"[a-z0-9]+", text.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_documents(self, texts):
        if self.down:
            raise EmbedError("down")
        self.calls += 1
        return np.vstack([self._vec(t) for t in texts]) if texts else np.zeros((0, 256), np.float32)

    def embed_query(self, text):
        if self.down:
            raise EmbedError("down")
        return self._vec(text)


def make_pdf(path: Path, lines: list[str]) -> Path:
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")  # noqa: E731
    content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    return path


def write(path: Path, text: str, when: datetime | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if when:
        os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def make_image(path: Path, text: str) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (900, 200), "white")
    try:
        font = ImageFont.truetype("arial.ttf", 48)
    except OSError:
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((20, 60), text, fill="black", font=font)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


def build_corpus(root: Path) -> Path:
    """A small, realistic Documents folder (the 'bundled test set')."""
    make_pdf(root / "Finance" / "invoice_march_2024.pdf", [
        "INVOICE #1042", "Date: 14 March 2024", "Bill to: Akash", "Web design services", "Amount due: 450 USD"])
    make_pdf(root / "Finance" / "invoice_april_2024.pdf", [
        "INVOICE #1051", "Date: 09 April 2024", "Bill to: Akash", "Hosting services", "Amount due: 120 USD"])
    make_pdf(root / "Finance" / "invoice_february_2024.pdf", [
        "INVOICE #1033", "Date: 20 February 2024", "Bill to: Akash", "Logo design", "Amount due: 300 USD"])
    make_docx(root / "Finance" / "electricity_bill.docx", [
        "Electricity bill for the month of March 2024", "Units used 310", "Please pay before the due date"])
    make_docx(root / "Work" / "resume_akash.docx", [
        "Akash Bhalshankar", "AI engineer. Python, machine learning, voice assistants.", "Experience: 2 years"])
    write(root / "Notes" / "meeting_notes.txt", "Weekly sync. Discussed roadmap and hiring plans.")
    write(root / "Notes" / "loan_agreement.txt",
          "Loan agreement between the bank and Akash. Interest rate 9.5 percent per year, repayment over 36 months.")
    write(root / "Notes" / "ideas.md", "# Startup ideas\n\nA voice assistant that cleans your laptop.\n")
    write(root / "Code" / "script.py", "def backup():\n    print('copy files to the external drive')\n")
    make_image(root / "Pictures" / "receipt_photo.png", "Coffee shop receipt total 12.50")
    return root


@pytest.fixture
def docs(tmp_path):
    return build_corpus(tmp_path / "Documents")


@pytest.fixture
def rag_cfg(cfg, docs):
    cfg["rag"]["roots"] = [docs]
    cfg["rag"]["index_file"] = docs.parent / "data" / "rag.db"
    return cfg


@pytest.fixture
def built(rag_cfg):
    """An index of the test set built with the fake embedder."""
    store = Store(rag_cfg["rag"]["index_file"])
    emb = HashEmbedder()
    indexer = Indexer(rag_cfg, store, emb)
    indexer.run()
    yield rag_cfg, store, emb, indexer
    store.close()


def names(hits):
    return [h.name for h in hits]


# ---- F1: extraction and chunking -----------------------------------------------------------------


def test_extract_text_markdown_html_and_encodings(tmp_path):
    opts = {"max_file_mb": 1}
    assert extract(write(tmp_path / "a.txt", "Hello\n\n\n\nWorld  again"), opts).text == "Hello\n\nWorld again"
    assert "Startup" in extract(write(tmp_path / "b.md", "# Startup ideas"), opts).text
    assert extract(write(tmp_path / "c.html", "<p>Hi <b>there</b></p>"), opts).text == "Hi there"
    (tmp_path / "d.txt").write_bytes("caf\xe9 au lait".encode("cp1252"))
    assert extract(tmp_path / "d.txt", opts).text == "caf\xe9 au lait"
    (tmp_path / "e.txt").write_bytes("hello".encode("utf-16"))
    assert extract(tmp_path / "e.txt", opts).text == "hello"


def test_extract_pdf_and_docx(tmp_path):
    pdf = make_pdf(tmp_path / "x.pdf", ["Invoice number 77", "Total 10 USD"])
    out = extract(pdf, {})
    assert "Invoice number 77" in out.text and out.kind == "pdf"
    word = make_docx(tmp_path / "y.docx", ["First paragraph", "Second paragraph"])
    assert "Second paragraph" in extract(word, {}).text


def test_extract_reports_reasons_instead_of_failing(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"this is not a pdf")
    assert extract(tmp_path / "bad.pdf", {}).reason.startswith("unreadable")
    (tmp_path / "bad.docx").write_bytes(b"nope")
    assert extract(tmp_path / "bad.docx", {}).reason.startswith("unreadable")
    (tmp_path / "empty.txt").write_bytes(b"")
    assert extract(tmp_path / "empty.txt", {}).reason == "empty file"
    (tmp_path / "x.bin").write_bytes(b"1234")
    assert extract(tmp_path / "x.bin", {}).reason == "unsupported type"
    big = make_pdf(tmp_path / "big.pdf", ["hello"])
    assert extract(big, {"max_file_mb": 0.000001}).reason.startswith("larger than")
    blank = make_pdf(tmp_path / "blank.pdf", [])
    assert "no text layer" in extract(blank, {}).reason


def test_extract_text_file_is_truncated_not_skipped(tmp_path):
    p = write(tmp_path / "huge.txt", "word " * 10000)
    out = extract(p, {"max_file_mb": 0.001})
    assert out.text and len(out.text) < 2000


def test_ocr_reads_text_in_an_image(tmp_path):
    pytest.importorskip("rapidocr_onnxruntime")
    img = make_image(tmp_path / "scan.png", "Coffee shop receipt total 12.50")
    out = extract(img, {"ocr": True})
    assert "receipt" in out.text.lower() and out.kind == "image"
    assert extract(img, {"ocr": False}).reason == "OCR is off"


def test_ocr_missing_or_oversized_images_are_skipped(tmp_path, monkeypatch):
    img = make_image(tmp_path / "scan.png", "hello")
    missing = Ocr()
    monkeypatch.setattr(Ocr, "available", property(lambda self: False))
    assert extract(img, {}, missing).reason == "OCR not installed"
    monkeypatch.undo()
    pytest.importorskip("rapidocr_onnxruntime")
    assert extract(img, {"ocr_max_mb": 0.000001}).reason == "image too large for OCR"


def test_chunking_overlaps_and_respects_limits():
    text = "\n\n".join(f"Paragraph {i}. " + "word " * 40 for i in range(12))
    chunks = chunk_text(text, size=500, overlap=100)
    assert len(chunks) > 3 and all(len(c) <= 700 for c in chunks)
    assert chunks[1].split()[0] in chunks[0]  # the next chunk starts with the tail of the previous one
    assert chunk_text("") == [] and chunk_text("   ") == []
    assert chunk_text("short") == ["short"]
    assert len(chunk_text(text, size=200, overlap=0, max_chunks=3)) == 3
    unbroken = chunk_text("x" * 2500, size=900, overlap=0)
    assert [len(c) for c in unbroken] == [900, 900, 700]
    sentences = chunk_text("One sentence here. " * 100, size=300, overlap=50)
    assert all(c.endswith(".") or c.endswith("here") for c in sentences)


# ---- store ---------------------------------------------------------------------------------------


def test_name_tokens_and_safe_fts_queries(tmp_path):
    assert name_tokens(r"D:\Docs\Invoice_March-2024.pdf") == "D Docs Invoice March 2024 pdf"
    assert name_tokens("MyTaxReport2023.pdf") == "My Tax Report2023 pdf"
    assert fts_query(['say "hi"', "AND", ""]) == '"say hi" OR "AND"'
    store = Store(tmp_path / "s.db")
    store.put_file(str(tmp_path / "a.txt"), 5, 1.0, "text", "ok", chunks=["quote \" and * operators OR NOT"])
    assert store.keyword_chunks(fts_query(['"', "*", "NOT", "operators"]), 5)  # user text can never be FTS syntax
    store.close()


def test_store_replaces_removes_and_counts(tmp_path):
    store = Store(tmp_path / "s.db")
    vec = np.eye(3, dtype=np.float32)
    store.put_file("C:/a.txt", 5, 1.0, "text", "ok", chunks=["one", "two"], vectors=vec[:2])
    store.put_file("C:/b.txt", 5, 1.0, "text", "ok", chunks=["three"])
    store.put_file("C:/c.png", 5, 1.0, "image", "skipped", "OCR not installed")
    s = store.stats()
    assert (s["files"], s["skipped"], s["chunks"], s["unembedded"]) == (2, 1, 3, 1)
    ids, mat = store.vectors()
    assert len(ids) == 2 and mat.shape == (2, 3)
    store.put_file("C:/a.txt", 6, 2.0, "text", "ok", chunks=["uno"], vectors=vec[:1])  # replace
    assert store.stats()["chunks"] == 2 and len(store.vectors()[0]) == 1
    assert [t for _, t in store.unembedded()] == ["three"]
    store.set_vectors([i for i, _ in store.unembedded()], vec[:1])
    assert store.stats()["unembedded"] == 0
    assert store.remove(["C:/a.txt", "C:/b.txt"]) == 2 and store.stats()["chunks"] == 0
    assert store.keyword_chunks('"uno"', 5) == [] and store.known()["C:/c.png"][2] == "skipped"
    assert store.keyword_chunks("", 5) == [] and store.keyword_names("", 5) == []
    store.close()


# ---- embedder ------------------------------------------------------------------------------------


def test_ollama_embedder_batches_prefixes_and_normalizes(cfg):
    sent = []

    def post(url, body):
        sent.append((url, body))
        return {"embeddings": [[3.0, 4.0]] * len(body["input"])}

    cfg["rag"]["embed_batch"] = 2
    emb = OllamaEmbedder(cfg, post=post)
    out = emb.embed_documents(["a", "b", "c"])
    assert out.shape == (3, 2) and np.allclose(np.linalg.norm(out, axis=1), 1.0)
    assert [len(b["input"]) for _, b in sent] == [2, 1] and sent[0][1]["input"][0] == "search_document: a"
    assert sent[0][0].endswith("/api/embed") and sent[0][1]["model"] == "nomic-embed-text"
    assert emb.embed_query("hello").shape == (2,) and sent[-1][1]["input"] == ["search_query: hello"]
    assert emb.embed_documents([]).size == 0


def test_ollama_embedder_errors_become_embed_error(cfg, monkeypatch):
    emb = OllamaEmbedder(cfg, post=lambda url, body: {"embeddings": []})
    with pytest.raises(EmbedError, match="pulled"):
        emb.embed_query("x")
    import urllib.error
    import urllib.request

    def refuse(*a, **k):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(EmbedError, match="unavailable"):
        OllamaEmbedder(cfg).embed_query("x")


# ---- F2: incremental indexer ---------------------------------------------------------------------


def test_first_run_indexes_everything_readable(built):
    cfg, store, emb, indexer = built
    s = indexer.status()["summary"]
    assert s["new"] == 10 and s["updated"] == 0 and s["removed"] == 0 and s["errors"] == 0
    stats = store.stats()
    assert stats["files"] == 10 and stats["unembedded"] == 0 and stats["chunks"] >= 10


def test_second_run_does_nothing_and_changes_are_picked_up(built, docs):
    cfg, store, emb, indexer = built
    calls = emb.calls
    again = indexer.run()
    assert (again.new, again.updated, again.removed, again.unchanged) == (0, 0, 0, 10) and emb.calls == calls
    write(docs / "Notes" / "meeting_notes.txt", "Weekly sync. New topic: quarterly budget review.")
    write(docs / "Notes" / "fresh.txt", "A brand new file about gardening")
    (docs / "Notes" / "ideas.md").unlink()
    third = indexer.run()
    assert (third.new, third.updated, third.removed) == (1, 1, 1)
    assert store.keyword_chunks('"budget"', 5) and not store.keyword_chunks('"roadmap"', 5)  # old text is gone
    assert not store.keyword_chunks('"startup"', 5)  # deleted file left the index


def test_secrets_hidden_and_junk_folders_are_never_indexed(rag_cfg, docs):
    write(docs / ".env", "API_KEY=abc123")
    write(docs / "passwords.txt", "bank: hunter2")
    write(docs / "id_rsa", "-----BEGIN PRIVATE KEY-----")
    write(docs / "server.pem", "-----BEGIN CERTIFICATE-----")
    write(docs / "my credentials.txt", "user: root")
    write(docs / ".hidden" / "secret.txt", "hidden folder")
    write(docs / "node_modules" / "pkg" / "readme.md", "dependency docs")
    write(docs / "project" / ".git" / "config.txt", "git internals")
    write(docs / "tax_notes.txt", "keep this out")
    rag_cfg["rag"]["exclude_names"] = ["tax_*"]
    store = Store(rag_cfg["rag"]["index_file"])
    Indexer(rag_cfg, store, HashEmbedder()).run()
    paths = set(store.known())
    assert not any(any(bad in p.lower() for bad in (".env", "passwords", "id_rsa", ".pem", "credentials", ".hidden",
                                                    "node_modules", ".git", "tax_notes")) for p in paths)
    assert len(paths) == 10  # only the test set
    store.close()


def test_is_secret_name():
    assert all(is_secret_name(n) for n in (".env", "prod.env", "id_rsa", "id_ed25519.pub", "cert.pfx", "vault.kdbx",
                                           "Passwords.txt", "api_token.json", "my secrets.docx", "private.key"))
    assert not any(is_secret_name(n) for n in ("invoice.pdf", "environment.txt", "tokenizer notes.md",
                                               "resume.docx", "venv_setup.txt"))


def test_data_folder_and_unreadable_files_do_not_stop_a_run(rag_cfg, docs):
    (docs / "Finance" / "broken.pdf").write_bytes(b"garbage")
    make_pdf(docs / "Finance" / "scanned.pdf", [])
    rag_cfg["rag"]["roots"] = [docs, docs.parent]  # also covers the data/ folder next to Documents
    write(docs.parent / "data" / "notes.txt", "VEDA's own data must not be indexed")
    rag_cfg["paths"]["data_dir"] = docs.parent / "data"
    store = Store(rag_cfg["rag"]["index_file"])
    s = Indexer(rag_cfg, store, HashEmbedder()).run([docs])
    assert s.errors == 1 and s.skipped == 1 and s.new == 10
    assert store.known()[str(docs / "Finance" / "broken.pdf")][2] == "error"
    assert store.stats()["files"] == 10
    s2 = Indexer(rag_cfg, store, HashEmbedder()).run([docs.parent])
    assert not any(p.startswith(str(docs.parent / "data")) for p in store.known()) and s2.seen >= 12
    store.close()


def test_skipped_files_are_still_found_by_name(rag_cfg, docs, monkeypatch):
    monkeypatch.setattr(Ocr, "available", property(lambda self: False))
    store = Store(rag_cfg["rag"]["index_file"])
    emb = HashEmbedder()
    s = Indexer(rag_cfg, store, emb).run()
    assert s.skipped == 1
    hits, _ = Searcher(rag_cfg, store, emb).search("receipt photo")
    assert names(hits)[0] == "receipt_photo.png"
    store.close()


def test_embedder_down_degrades_to_keywords_then_recovers(rag_cfg):
    store = Store(rag_cfg["rag"]["index_file"])
    emb = HashEmbedder(down=True)
    s = Indexer(rag_cfg, store, emb).run()
    assert s.embedded is False and "keyword" in s.text() and store.stats()["unembedded"] > 0
    hits, info = Searcher(rag_cfg, store, emb).search("loan agreement interest")
    assert names(hits)[0] == "loan_agreement.txt" and info["semantic"] is False
    emb.down = False
    s2 = Indexer(rag_cfg, store, emb).run()  # nothing changed on disk, but pending vectors are filled in
    assert s2.embedded is True and store.stats()["unembedded"] == 0
    hits, info = Searcher(rag_cfg, store, emb).search("loan agreement interest")
    assert info["semantic"] is True and names(hits)[0] == "loan_agreement.txt"
    store.close()


def test_missing_root_keeps_its_index_and_stop_conditions(rag_cfg, docs):
    store = Store(rag_cfg["rag"]["index_file"])
    indexer = Indexer(rag_cfg, store, HashEmbedder())
    indexer.run()
    gone = docs.parent / "UnpluggedDrive"
    s = indexer.run([docs, gone])  # a missing root must not wipe anything
    assert s.removed == 0 and store.stats()["files"] == 10
    s = indexer.run([gone])
    assert s.removed == 0 and s.seen == 0 and store.stats()["files"] == 10
    write(docs / "Notes" / "later.txt", "later")
    stopped = indexer.run(should_stop=lambda: True)
    assert stopped.stopped and stopped.new == 0 and "Stopped early" in stopped.text()
    timed = indexer.run(max_seconds=-1)
    assert timed.stopped
    forced = indexer.run(force=True)
    assert forced.updated == 10 and forced.new == 1
    store.close()


def test_background_run_reports_progress_and_allows_one_at_a_time(rag_cfg):
    store = Store(rag_cfg["rag"]["index_file"])
    indexer = Indexer(rag_cfg, store, HashEmbedder())
    assert indexer.start() is True
    assert indexer.start() is False  # a second request while one runs is refused
    indexer.wait(60)
    st = indexer.status()
    assert st["running"] is False and st["summary"]["new"] == 10 and st["error"] == ""
    indexer.stop()
    store.close()


def test_a_crashing_run_does_not_stay_running(rag_cfg, monkeypatch):
    store = Store(rag_cfg["rag"]["index_file"])
    indexer = Indexer(rag_cfg, store, HashEmbedder())
    monkeypatch.setattr(indexer.store, "known", lambda: (_ for _ in ()).throw(RuntimeError("disk error")))
    assert indexer.start() is True
    indexer.wait(30)
    assert indexer.status()["running"] is False and "disk error" in indexer.status()["error"]
    store.close()


def test_max_files_cap(rag_cfg):
    rag_cfg["rag"]["max_files"] = 3
    store = Store(rag_cfg["rag"]["index_file"])
    assert Indexer(rag_cfg, store, HashEmbedder()).run().seen == 3
    store.close()


# ---- F3: hybrid search ---------------------------------------------------------------------------


def test_parse_query_extracts_hints():
    now = datetime(2026, 11, 30, 12, 0)
    p = parse_query("find the invoice from March", now)
    assert p.words == ["invoice"] and p.month == 3 and p.year is None and p.exts is None
    p = parse_query("where is my resume pdf from 2023", now)
    assert p.words == ["resume"] and p.year == 2023 and p.exts == {".pdf"}
    assert parse_query("find the photo of the receipt", now).exts >= {".png", ".jpg"}
    assert parse_query("notes from last week", now).range_label == "last week"
    y_lo, y_hi = parse_query("files from yesterday", now).date_range
    assert datetime.fromtimestamp(y_lo) == datetime(2026, 11, 29)
    assert datetime.fromtimestamp(y_hi) == datetime(2026, 11, 30)
    y = parse_query("budget from last year", now)
    assert y.year == 2025 and y.words == ["budget"]
    assert parse_query("what I saved today", now).range_label == "today"
    assert parse_query("stuff from this month", now).range_label == "this month"
    last, this = parse_query("stuff from last month", now), parse_query("stuff from this month", now)
    assert last.date_range[0] < this.date_range[0]
    assert parse_query("send it to me in may", now).month == 5 and parse_query("you may find it", now).month is None


def test_invoice_from_march_is_in_the_top_three(built):
    """Phase 4 acceptance: 'find the invoice from March' returns the right file in the top 3."""
    cfg, store, emb, _ = built
    hits, info = Searcher(cfg, store, emb).search("find the invoice from March")
    assert "invoice_march_2024.pdf" in names(hits)[:3]
    assert names(hits)[0] == "invoice_march_2024.pdf"  # in this test set it is actually first
    assert info["semantic"] is True and any("March" in w for w in hits[0].why)
    assert hits[0].folder.endswith("Finance") and "INVOICE #1042" in hits[0].snippet


@pytest.mark.parametrize("question,expected", [
    ("find the invoice from April", "invoice_april_2024.pdf"),
    ("find the invoice from February", "invoice_february_2024.pdf"),
    ("where is my resume", "resume_akash.docx"),
    ("search for the loan agreement interest rate", "loan_agreement.txt"),
    ("that coffee shop receipt", "receipt_photo.png"),
    ("what was the electricity bill", "electricity_bill.docx"),
    ("startup ideas about a laptop cleaner", "ideas.md"),
    ("the script that backs up files", "script.py"),
    ("weekly sync roadmap hiring", "meeting_notes.txt"),
])
def test_natural_questions_find_the_right_file(built, question, expected):
    cfg, store, emb, _ = built
    hits, _ = Searcher(cfg, store, emb).search(question)
    assert expected in names(hits)[:3], names(hits)


def test_file_type_hint_filters_and_falls_back(built):
    cfg, store, emb, _ = built
    s = Searcher(cfg, store, emb)
    hits, info = s.search("invoice pdf")
    assert hits and all(h.name.endswith(".pdf") for h in hits) and info["relaxed"] == []
    hits, info = s.search("startup ideas pdf")  # no matching PDF: the type filter is dropped, not an empty answer
    assert hits and "file type" in info["relaxed"]


def test_date_ranges_filter_by_modified_time_and_fall_back(rag_cfg, docs):
    now = datetime.now()
    write(docs / "Reports" / "report_recent.txt", "quarterly report numbers", now)
    write(docs / "Reports" / "report_old.txt", "quarterly report numbers", datetime(2020, 3, 5))
    store = Store(rag_cfg["rag"]["index_file"])
    emb = HashEmbedder()
    Indexer(rag_cfg, store, emb).run()
    s = Searcher(rag_cfg, store, emb)
    hits, info = s.search("quarterly report from today")
    assert names(hits) == ["report_recent.txt"] and info["relaxed"] == []
    hits, info = s.search("quarterly report from March")  # no content mentions March: mtime month breaks the tie
    assert names(hits)[0] == "report_old.txt"
    hits, info = s.search("quarterly report from yesterday")  # nothing was modified yesterday: filter dropped
    assert hits and "yesterday" in info["relaxed"]
    hits, _ = s.search("quarterly report 2020")
    assert names(hits)[0] == "report_old.txt"
    store.close()


def test_search_edge_cases(built, tmp_path):
    cfg, store, emb, _ = built
    s = Searcher(cfg, store, emb)
    assert s.search("zzzqqq nonexistentword")[0] == []
    assert s.search("")[0] == []
    assert len(s.search("invoice", top_k=2)[0]) == 2
    empty = Store(tmp_path / "empty.db")
    assert Searcher(cfg, empty, emb).search("invoice") == ([], {"words": ["invoice"], "semantic": False,
                                                                 "relaxed": []})
    empty.close()


# ---- F4: tools, router, assistant ----------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "find the invoice from March", "where is my resume", "search my files for the loan agreement",
    "Find that PDF about taxes", "look for the meeting notes", "locate my passport scan",
    "where did I save the lease", "can you find the electricity bill", "I need the contract document"])
def test_router_sends_file_questions_to_search(text):
    intent = route(text)
    assert intent and intent.name == "search_files" and intent.args["query"] == text


@pytest.mark.parametrize("text,name", [
    ("index my files", "index_files"), ("please index my documents", "index_files"),
    ("rebuild the search index", "index_files"), ("update the file index", "index_files"),
    ("index D:\\Work", "index_files"), ("what is the index status", "index_status"),
    ("is the indexing finished", "index_status"),
    # PC questions must not be hijacked by the file search
    ("find junk", "find_junk"), ("find duplicates in D:\\", "find_duplicates"),
    ("find what's eating my disk", "disk_usage"), ("find my largest files", "largest_files"),
    ("find out how my computer is doing", "system_health"), ("where is my disk space going", "disk_usage"),
    ("what's my status", "system_health"), ("kill notepad", "kill_process"),
    ("show me the system health", "system_health")])
def test_router_file_vs_pc_questions(text, name):
    assert route(text).name == name


def test_index_files_path_is_passed_to_the_tool():
    assert route("index D:\\Work").args == {"path": "D:\\Work"}


@pytest.fixture
def reg(rag_cfg, safety):
    service = RagService(rag_cfg, embedder=HashEmbedder())
    r = Registry(rag_cfg, safety, junk_env={}, rag=service)
    yield r
    service.close()


def test_search_before_indexing_explains_what_to_do(reg):
    out = reg.call("search_files", {"query": "invoice"})
    assert "haven't indexed" in out.text and "index my files" in out.text
    assert "empty" in reg.call("index_status").text


def test_index_then_search_and_status_tools(reg, docs):
    started = reg.call("index_files")
    assert "Indexing" in started.text and str(docs) in started.text
    reg.rag.indexer.wait(60)
    assert "10 files searchable" in reg.call("index_status").text
    out = reg.call("search_files", {"query": "find the invoice from March"})
    first = out.text.splitlines()[0]
    assert first == "Best match: invoice_march_2024.pdf in Finance."
    assert "Top 3:" in out.text and out.data["hits"][0]["name"] == "invoice_march_2024.pdf"
    assert "10 files searchable" in reg.call("index_status").text and "Last run: 10 new" in reg.call(
        "index_status").text
    reg.cfg["rag"]["min_similarity"] = 0.7  # the toy hash embedder gives unrelated texts a little similarity
    assert "No files matched 'qqqzzzxxx'" in reg.call("search_files", {"query": "qqqzzzxxx"}).text


def test_index_files_for_one_folder_and_bad_folder(reg, docs):
    assert "Not a folder" in reg.call("index_files", {"path": str(docs / "nope")}).text
    assert str(docs / "Notes") in reg.call("index_files", {"path": str(docs / "Notes")}).text
    reg.rag.indexer.wait(60)
    assert reg.rag.store.stats()["files"] == 3


def test_status_while_indexing_and_search_while_indexing(reg, monkeypatch):
    assert reg.rag.store  # builds the index
    reg.rag.indexer.progress.update(running=True, done=4, total=20)
    assert "4 of 20" in reg.call("index_status").text
    assert "Still building" in reg.call("search_files", {"query": "invoice"}).text
    assert "4 of 20" in reg.call("index_files").text  # a start request while running just reports the progress


def test_assistant_answers_a_file_question_without_the_llm(reg, docs):
    class NoLlm:
        def run(self, text, history=None):
            raise AssertionError("the LLM must not be needed for file search")

    reg.call("index_files")
    reg.rag.indexer.wait(60)
    a = Assistant(reg.cfg, reg.safety, reg, llm=NoLlm())
    reply = a.handle("find the invoice from March", Session())
    assert reply.intent == "search_files" and "invoice_march_2024.pdf" in reply.text


def test_the_search_is_read_only(reg, docs):
    before = {p: (p.stat().st_mtime, p.stat().st_size) for p in docs.rglob("*") if p.is_file()}
    reg.call("index_files")
    reg.rag.indexer.wait(60)
    reg.call("search_files", {"query": "invoice"})
    after = {p: (p.stat().st_mtime, p.stat().st_size) for p in docs.rglob("*") if p.is_file()}
    assert before == after


def test_service_is_lazy_and_closes(rag_cfg):
    service = RagService(rag_cfg, embedder=HashEmbedder())
    assert not rag_cfg["rag"]["index_file"].exists()  # nothing is created until first use
    assert service.store is service.store and service.searcher and service.indexer
    assert rag_cfg["rag"]["index_file"].exists()
    service.close()
    service.close()  # closing twice is harmless


def test_search_timing_is_interactive(built):
    cfg, store, emb, _ = built
    s = Searcher(cfg, store, emb)
    t = time.perf_counter()
    for _ in range(20):
        s.search("find the invoice from March")
    assert (time.perf_counter() - t) / 20 < 0.25


# ---- CLI -----------------------------------------------------------------------------------------


def test_cli_index_prints_progress_and_summary(rag_cfg, docs):
    from veda import main

    service = RagService(rag_cfg, embedder=HashEmbedder())
    out = []
    assert main.run_index(rag_cfg, rag=service, sleep=lambda s: time.sleep(0.01), out=out.append) == 0
    assert out[0].startswith("Indexing ") and "Indexed 10 files (10 new" in out[-1]
    assert main.run_index(rag_cfg, str(docs / "nope"), rag=service, out=out.append) == 1
    assert out[-1].startswith("Not a folder")
    out.clear()
    assert main.run_index(rag_cfg, str(docs / "Notes"), rag=service, sleep=lambda s: time.sleep(0.01),
                          out=out.append) == 0
    assert "0 new" in out[-1]  # already indexed
    service.close()


def test_cli_index_reports_an_error(rag_cfg, monkeypatch):
    from veda import main

    service = RagService(rag_cfg, embedder=HashEmbedder())
    monkeypatch.setattr(service.indexer.store, "known", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    out = []
    assert main.run_index(rag_cfg, rag=service, sleep=lambda s: time.sleep(0.01), out=out.append) == 1
    assert "boom" in out[-1]
    service.close()


def test_cli_parser_knows_index_and_find():
    from veda.main import build_parser

    args = build_parser().parse_args(["index", r"D:\Work", "--force"])
    assert (args.command, args.path, args.force) == ("index", r"D:\Work", True)
    assert build_parser().parse_args(["find", "the", "invoice"]).query == ["the", "invoice"]


def test_long_documents_get_vectors_for_the_opening_only(rag_cfg, docs):
    rag_cfg["rag"]["max_embed_chunks"] = 2
    rag_cfg["rag"]["chunk_chars"] = 200
    rag_cfg["rag"]["chunk_overlap"] = 0
    write(docs / "Notes" / "long.txt", "\n\n".join(f"Section {i} about topic{i}. " + "filler " * 20 for i in range(10)))
    store = Store(rag_cfg["rag"]["index_file"])
    emb = HashEmbedder()
    Indexer(rag_cfg, store, emb).run()
    row = store.conn.execute("SELECT id, n_chunks FROM files WHERE name = 'long.txt'").fetchone()
    sizes = store.conn.execute("SELECT length(vec) FROM chunks WHERE file_id = ? ORDER BY ord", (row["id"],))
    vecs = [r[0] for r in sizes]
    assert row["n_chunks"] > 4 and all(v > 0 for v in vecs[:2]) and all(v == 0 for v in vecs[2:])
    assert store.keyword_chunks('"topic9"', 3)  # the tail is still found by keywords
    assert store.stats()["unembedded"] == 0  # and the tail is not retried as pending
    store.close()
