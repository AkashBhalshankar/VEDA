"""Web search with a fallback chain: your own SearXNG, Brave (free key), then DuckDuckGo (no key, no Docker)."""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

log = logging.getLogger("veda.web")

# Pages that are rarely useful as research sources (social feeds, video, image boards, login walls).
LOW_VALUE = ("pinterest.", "facebook.", "instagram.", "tiktok.", "youtube.", "youtu.be", "twitter.", "x.com",
             "reddit.com/r/", "quora.com", "linkedin.com/posts", "linkedin.com/pulse", "amazon.", "flipkart.")


FREE_ENGINES = ["auto", "google", "yandex", "bing", "yahoo", "mojeek", "brave"]  # tried in this order


class SearchError(Exception):
    """No search backend could answer (offline, blocked or rate limited)."""


@dataclass
class Result:
    title: str
    url: str
    snippet: str = ""
    source: str = ""  # which backend found it


def domain_of(url: str) -> str:
    """'https://www.news.example.co.in/a' -> 'example.co.in' (registrable-ish domain, good enough to count sources)."""
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "gov", "ac", "net", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def norm_url(url: str) -> str:
    p = urlparse(url)
    return f"{(p.hostname or '').removeprefix('www.')}{p.path.rstrip('/')}".lower()


def useful(url: str) -> bool:
    low = url.lower()
    return urlparse(low).scheme in ("http", "https") and not any(bad in low for bad in LOW_VALUE)


def dedupe(results: list[Result]) -> list[Result]:
    seen, out = set(), []
    for r in results:
        key = norm_url(r.url)
        if key and key not in seen:
            seen.add(key)
            out.append(r)
    return out


class WebSearch:
    """`backends` is injectable for tests: {name: callable(query, n) -> list[Result]}."""

    def __init__(self, cfg: dict, backends: dict | None = None):
        self.opts = cfg.get("web") or {}
        self.timeout = float(self.opts.get("timeout_sec", 12))
        self.backends = backends or {"searxng": self._searxng, "brave": self._brave, "duckduckgo": self._ddg}
        self.last_backend = ""
        self.sleep = time.sleep  # tests replace it
        self.gap_sec = float(self.opts.get("pause_sec", 0.7))  # search engines refuse bursts of queries

    def order(self) -> list[str]:
        choice = str(self.opts.get("backend", "auto")).lower()
        if choice != "auto":
            return [choice] if choice in self.backends else []
        names = []
        if self.opts.get("searxng_url"):
            names.append("searxng")
        if self._brave_key():
            names.append("brave")
        return names + ["duckduckgo"]

    def search(self, query: str, n: int | None = None) -> list[Result]:
        """Results for the query; if nothing matches, once more with the 7 most useful words (long queries often fail)."""  # noqa: E501
        words = [w for w in query.split() if len(w) > 2 or w.isdigit()]
        if self.gap_sec:
            self.sleep(self.gap_sec)
        try:
            found = self._search(query, n)
            error = None
        except SearchError as exc:
            found, error = [], exc
        if not found and len(words) > 7:
            for attempt in (words[:7], words[:5]):  # shorter and shorter; a pause in between helps rate limits
                self.sleep(max(self.gap_sec * 2, 0))
                try:
                    return self._search(" ".join(attempt), n)
                except SearchError as exc:
                    error = error or exc
        if not found and error:
            raise error
        return found

    def _search(self, query: str, n: int | None = None) -> list[Result]:
        n = n or int(self.opts.get("max_results", 8))
        errors = []
        for name in self.order():
            try:
                found = [r for r in self.backends[name](query, n) if r.url]
            except Exception as exc:  # network, rate limit, bad key: try the next backend
                log.warning("search backend %s failed: %s", name, exc)
                errors.append(f"{name}: {str(exc)[:80]}")
                continue
            if found:
                self.last_backend = name
                return dedupe(found)[:n]
        if errors:
            raise SearchError("; ".join(errors))
        return []

    # ---- backends -------------------------------------------------------------------------------

    def _ddg(self, query: str, n: int) -> list[Result]:
        from ddgs import DDGS

        last: Exception | None = None
        for engine in self.opts.get("free_engines") or FREE_ENGINES:  # no key needed; one engine often fails alone
            try:
                rows = DDGS(timeout=int(self.timeout)).text(
                    query, max_results=n, region=self.opts.get("region", "us-en"), backend=engine)
            except Exception as exc:  # "No results found", rate limit, timeout
                last = exc
                continue
            if rows:
                return [Result(r.get("title", ""), r.get("href", ""), r.get("body", ""), f"free:{engine}")
                        for r in rows]
        if last:
            raise last
        return []

    def _searxng(self, query: str, n: int) -> list[Result]:
        base = str(self.opts.get("searxng_url", "")).rstrip("/")
        r = httpx.get(f"{base}/search", params={"q": query, "format": "json"}, timeout=self.timeout)
        r.raise_for_status()
        return [Result(x.get("title", ""), x.get("url", ""), x.get("content", ""), "searxng")
                for x in r.json().get("results", [])[:n]]

    def _brave_key(self) -> str:
        return str(self.opts.get("brave_api_key") or os.environ.get("BRAVE_API_KEY", "")).strip()

    def _brave(self, query: str, n: int) -> list[Result]:
        r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": min(n, 20)},
                      headers={"X-Subscription-Token": self._brave_key(), "Accept": "application/json"},
                      timeout=self.timeout)
        r.raise_for_status()
        rows = (r.json().get("web") or {}).get("results", [])
        return [Result(x.get("title", ""), x.get("url", ""), re.sub(r"<[^>]+>", "", x.get("description", "")),
                       "brave") for x in rows[:n]]
