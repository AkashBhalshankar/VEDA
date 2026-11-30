"""One non-streaming call to the local Ollama model (None when it is unreachable)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request


def chat(cfg: dict, system: str, user: str, num_predict: int = 250, post=None) -> str | None:
    host = cfg["ollama"]["host"].rstrip("/")
    body = {"model": cfg["ollama"]["brain_model"], "stream": False, "keep_alive": cfg["ollama"].get("keep_alive", "30m"),  # noqa: E501
            "options": {"num_predict": num_predict, "temperature": 0.2, "num_ctx": 4096,
                        **({"num_thread": cfg["ollama"]["num_thread"]} if cfg["ollama"].get("num_thread") else {})},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        if post is not None:
            data = post(f"{host}/api/chat", body)
        else:
            req = urllib.request.Request(f"{host}/api/chat", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=float(cfg["ollama"].get("timeout_sec", 180)) + 120) as resp:  # noqa: S310
                data = json.loads(resp.read())
        return (data.get("message") or {}).get("content", "").strip() or None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None
