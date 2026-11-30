"""System test with the real embedding model (skipped when Ollama or nomic-embed-text is not available)."""
# covers: F2, F3, F4, P1

import json
import urllib.request

import pytest

from tests.test_rag import build_corpus, names
from veda.config import load_config
from veda.rag.embed import OllamaEmbedder
from veda.rag.indexer import Indexer
from veda.rag.search import Searcher
from veda.rag.store import Store


def _model_ready() -> bool:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2) as r:  # noqa: S310
            return any(m["name"].startswith("nomic-embed-text") for m in json.load(r)["models"])
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _model_ready(), reason="Ollama / nomic-embed-text not available")


@pytest.fixture(scope="module")
def real_index(tmp_path_factory):
    root = tmp_path_factory.mktemp("real")
    docs = build_corpus(root / "Documents")
    cfg = load_config(None)
    cfg["rag"]["roots"] = [docs]
    store = Store(root / "rag.db")
    emb = OllamaEmbedder(cfg)
    summary = Indexer(cfg, store, emb).run()
    assert summary.embedded and summary.new == 10
    yield cfg, store, emb
    store.close()


def test_invoice_from_march_with_real_embeddings(real_index):
    cfg, store, emb = real_index
    hits, info = Searcher(cfg, store, emb).search("find the invoice from March")
    assert names(hits)[0] == "invoice_march_2024.pdf" and info["semantic"]


@pytest.mark.parametrize("question,expected", [
    ("where is the paper about borrowing money from the bank", "loan_agreement.txt"),  # no shared words
    ("my CV", "resume_akash.docx"),
    ("the bill for power", "electricity_bill.docx"),
    ("find the invoice from April", "invoice_april_2024.pdf"),
    ("what did I buy for coffee", "receipt_photo.png"),
    ("business plan for a laptop cleaning app", "ideas.md"),
])
def test_meaning_not_just_words(real_index, question, expected):
    cfg, store, emb = real_index
    hits, _ = Searcher(cfg, store, emb).search(question)
    assert expected in names(hits)[:3], names(hits)


def test_unrelated_question_finds_nothing(real_index):
    cfg, store, emb = real_index
    hits, _ = Searcher(cfg, store, emb).search("quantum chromodynamics lecture slides")
    assert hits == []
