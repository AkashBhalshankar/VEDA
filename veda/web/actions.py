"""What VEDA says in web mode. Every action returns (text, data); nothing here changes your files except new
reports in the reports folder."""

from __future__ import annotations

import re
from typing import Any

from veda.web import llm
from veda.web.fetch import FetchError, fetch_page
from veda.web.research import SUMMARY_SYSTEM, Researcher, check_bullets, extract_topic, extractive, is_startup, passages
from veda.web.search import SearchError, WebSearch, domain_of, useful

_I = re.IGNORECASE
Reply = tuple[str, Any]
URL_RE = re.compile(r"https?://[^\s<>\"')]+", _I)
SEARCH_LEAD = re.compile(
    r"^\W*(please\s+|can you\s+|could you\s+)*(search|google|look ?up|find)\b( the)?( web| internet| online)?( for| up)?"  # noqa: E501
    r"\s*|^\W*(what'?s|what is) the latest (news )?(on|about)\s*", _I)
SEARCH_TAIL = re.compile(r"\b(on|in|from) (the )?(web|internet|google)\b|\bonline\b|\bplease\b", _I)


class WebActions:
    def __init__(self, cfg: dict, search: WebSearch | None = None, researcher: Researcher | None = None,
                 fetch=fetch_page, chat=llm.chat, notify=None):
        self.cfg = cfg
        self.opts = cfg.get("web") or {}
        self.search = search or WebSearch(cfg)
        self.fetch, self.chat = fetch, chat
        self.researcher = researcher or Researcher(cfg, self.search, fetch, chat, notify=self._notify)
        self.notify = notify

    def _notify(self, text: str) -> None:
        if self.notify:
            self.notify(text)

    def _off(self) -> Reply | None:
        if not self.opts.get("enabled", True):
            return "Web access is switched off (web.enabled in veda.yaml).", None
        return None

    # ---- search ---------------------------------------------------------------------------------

    @staticmethod
    def query_of(text: str) -> str:
        q = SEARCH_LEAD.sub("", text.strip())
        q = SEARCH_TAIL.sub(" ", q)
        return re.sub(r"\s+", " ", q).strip(" ?.!,")

    def web_search(self, query: str) -> Reply:
        if off := self._off():
            return off
        q = self.query_of(query) or query.strip()
        if not q:
            return "What should I search for?", None
        try:
            results = [r for r in self.search.search(q) if useful(r.url)][:5]
        except SearchError:
            return "I couldn't reach a search engine. Check the internet connection and try again.", None
        if not results:
            return f"No web results for '{q}'.", {"results": []}
        lines = [f"Top web results for '{q}' ({self.search.last_backend}):"]
        for i, r in enumerate(results, 1):
            lines.append(f"  {i}. {r.title[:90]}  -  {domain_of(r.url)}")
            lines.append(f"       {r.url}")
            if r.snippet:
                lines.append(f"       {r.snippet[:160]}")
        lines.append("Say 'summarize <link>' to read one, or 'research <topic>' for a full report.")
        return "\n".join(lines), {"results": [r.__dict__ for r in results]}

    # ---- one page -------------------------------------------------------------------------------

    def read_page(self, text: str) -> Reply:
        if off := self._off():
            return off
        m = URL_RE.search(text)
        if not m:
            return "Give me the link to read, for example: 'summarize https://example.com/article'.", None
        url = m.group(0).rstrip(".,;")
        try:
            page = self.fetch(url, self.opts)
        except FetchError as exc:
            return f"I couldn't read that page: {exc}.", None
        body = page.text[:6000]
        bullets: list[str] = []
        if self.chat and self.opts.get("research", {}).get("use_model", True):
            raw = self.chat(self.cfg, SUMMARY_SYSTEM, f"Question: summarize this page\n\n[1] {body}", num_predict=220)
            bullets, _, _ = check_bullets(raw or "", {1: body})
        if not bullets:
            bullets, _ = extractive([(1, p) for p in passages(body)[:3]])
        title = page.title or domain_of(url)
        out = [f"{title[:100]} ({domain_of(url)}):", *[f"  - {re.sub(r' ?\[1\]', '', b)}" for b in bullets], f"Source: {url}"]  # noqa: E501
        return "\n".join(out), {"url": url, "title": page.title, "chars": len(page.text)}

    # ---- research ---------------------------------------------------------------------------------

    def research(self, text: str) -> Reply:
        if off := self._off():
            return off
        startup = is_startup(text)
        topic = extract_topic(text)
        if startup and len(topic) < 4:
            topic = "software and AI startup ideas"
        if len(topic) < 3:
            return "What should I research? For example: 'research electric scooters in India'.", None
        if not self.researcher.start(topic, startup):
            return "A research job is already running. " + self.researcher.status_text(), None
        kind = "startup research" if startup else "research"
        return (f"On it. I'm doing {kind} on '{topic[:70]}' in the background: several searches, reading real pages, "
                "then a cited report with the gaps flagged. It takes a few minutes; I'll tell you when it's saved. "
                "Ask 'research status' any time."), {"topic": topic, "startup": startup}

    def research_status(self) -> Reply:
        return self.researcher.status_text(), dict(self.researcher.progress)

    def research_stop(self) -> Reply:
        if self.researcher.stop():
            return "Stopping the research after the current step.", None
        return "No research is running.", None

    def research_reports(self) -> Reply:
        files = self.researcher.reports(5)
        if not files:
            return "No research reports yet. Say 'research <topic>' to make one.", {"reports": []}
        lines = ["Latest research reports:"] + [f"  {i}. {f.name}" for i, f in enumerate(files, 1)]
        lines.append(f"Folder: {files[0].parent}")
        return "\n".join(lines), {"reports": [str(f) for f in files]}
