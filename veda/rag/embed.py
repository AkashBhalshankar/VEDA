"""Embeddings from the local Ollama (`nomic-embed-text`). Nothing leaves the machine."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import numpy as np

DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "
MAX_CHARS = 2000  # nomic-embed-text has a 2048-token window


class EmbedError(Exception):
    """The embedding service is not reachable or the model is missing."""


class OllamaEmbedder:
    def __init__(self, cfg: dict, post=None):
        self.host = cfg["ollama"]["host"].rstrip("/")
        self.model = cfg["rag"].get("embed_model", "nomic-embed-text")
        self.timeout = float(cfg["rag"].get("embed_timeout_sec", 120))
        self.batch = int(cfg["rag"].get("embed_batch", 16))
        self._post = post or self._http_post

    def _http_post(self, url: str, body: dict) -> dict:
        req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - local Ollama URL
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise EmbedError(f"embedding service unavailable: {exc}") from exc

    def _embed(self, texts: list[str]) -> np.ndarray:
        data = self._post(f"{self.host}/api/embed", {"model": self.model, "input": texts, "keep_alive": "30m"})
        vectors = data.get("embeddings")
        if not vectors or len(vectors) != len(texts):
            raise EmbedError(f"model '{self.model}' returned no embeddings (is it pulled?)")
        m = np.asarray(vectors, dtype=np.float32)
        return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        parts = [self._embed([DOC_PREFIX + t[:MAX_CHARS] for t in texts[i:i + self.batch]])
                 for i in range(0, len(texts), self.batch)]
        return np.concatenate(parts) if parts else np.zeros((0, 0), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([QUERY_PREFIX + text[:MAX_CHARS]])[0]
