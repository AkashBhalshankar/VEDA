"""One object that owns the index, the embedder and the indexer; created lazily on first use."""

from __future__ import annotations

import threading

from veda.rag.embed import OllamaEmbedder
from veda.rag.indexer import Indexer
from veda.rag.search import Searcher
from veda.rag.store import Store


class RagService:
    def __init__(self, cfg: dict, embedder=None, ocr=None):
        self.cfg, self._embedder, self._ocr = cfg, embedder, ocr
        self._store: Store | None = None
        self._indexer: Indexer | None = None
        self._searcher: Searcher | None = None
        self._lock = threading.Lock()

    def _build(self) -> None:
        with self._lock:
            if self._store is None:
                embedder = self._embedder or OllamaEmbedder(self.cfg)
                self._store = Store(self.cfg["rag"]["index_file"])
                self._indexer = Indexer(self.cfg, self._store, embedder, self._ocr)
                self._searcher = Searcher(self.cfg, self._store, embedder)

    @property
    def store(self) -> Store:
        self._build()
        return self._store  # type: ignore[return-value]

    @property
    def indexer(self) -> Indexer:
        self._build()
        return self._indexer  # type: ignore[return-value]

    @property
    def searcher(self) -> Searcher:
        self._build()
        return self._searcher  # type: ignore[return-value]

    def close(self) -> None:
        if self._store is not None:
            self._indexer.stop()  # type: ignore[union-attr]
            self._store.close()
            self._store = None
