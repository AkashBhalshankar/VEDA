"""Hybrid search: keywords (BM25) + embeddings + file names, with date and file-type hints from the question."""

from __future__ import annotations

import calendar
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from veda.rag.embed import EmbedError
from veda.rag.store import Store, fts_query

log = logging.getLogger("veda.rag")

STOPWORDS = {
    "a", "an", "the", "my", "me", "mine", "i", "we", "our", "of", "in", "on", "at", "to", "for", "from", "with",
    "about", "and", "or", "is", "are", "was", "were", "did", "do", "does", "that", "this", "these", "those", "it",
    "find", "search", "look", "looking", "locate", "show", "get", "open", "give", "tell", "where", "which", "what",
    "put", "save", "saved", "kept", "keep", "stored", "have", "had", "can", "could", "you", "please", "veda",
    "file", "files", "document", "documents", "doc", "docs", "folder", "somewhere", "there", "one", "last", "next",
    "ago", "all", "any", "some", "latest", "recent", "newest", "oldest", "pdf", "docx", "word", "image", "picture",
    "photo", "screenshot", "today", "yesterday", "week", "month", "year", "tonight",
}
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
_WORD = re.compile(r"[A-Za-z0-9]+")
RRF_K = 60


@dataclass
class Parsed:
    words: list[str]
    month: int | None = None
    year: int | None = None
    exts: set[str] | None = None
    date_range: tuple[float, float] | None = None
    range_label: str = ""


@dataclass
class Hit:
    path: str
    name: str
    folder: str
    score: float
    snippet: str = ""
    mtime: float = 0.0
    size: int = 0
    why: list[str] = field(default_factory=list)


def parse_query(text: str, now: datetime | None = None) -> Parsed:
    """Split a question into search words and hints (month, year, relative dates, file type)."""
    now = now or datetime.now()
    tokens = [t.lower() for t in _WORD.findall(text)]
    p = Parsed(words=[])
    low = " ".join(tokens)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if "yesterday" in tokens:
        p.date_range, p.range_label = ((day - timedelta(days=1)).timestamp(), day.timestamp()), "yesterday"
    elif "today" in tokens or "tonight" in tokens:
        p.date_range, p.range_label = (day.timestamp(), (day + timedelta(days=1)).timestamp()), "today"
    elif "last week" in low:
        start = day - timedelta(days=day.weekday() + 7)
        p.date_range, p.range_label = (start.timestamp(), (start + timedelta(days=7)).timestamp()), "last week"
    elif "this week" in low:
        start = day - timedelta(days=day.weekday())
        p.date_range, p.range_label = (start.timestamp(), (start + timedelta(days=7)).timestamp()), "this week"
    elif "last month" in low:
        first = day.replace(day=1)
        prev = (first - timedelta(days=1)).replace(day=1)
        p.date_range, p.range_label = (prev.timestamp(), first.timestamp()), "last month"
    elif "this month" in low:
        start = day.replace(day=1)
        p.date_range, p.range_label = (start.timestamp(), (day + timedelta(days=1)).timestamp()), "this month"
    elif "last year" in low:
        p.year, p.range_label = now.year - 1, "last year"
    elif "this year" in low:
        p.year, p.range_label = now.year, "this year"
    for t in tokens:
        is_month = t in MONTHS and (t != "may" or re.search(r"\b(in|from|of|during|last|this) may\b", low))
        if is_month and p.month is None:
            p.month = MONTHS[t]
        elif re.fullmatch(r"(19|20)\d\d", t) and p.year is None:
            p.year = int(t)
    exts: set[str] = set()
    for t in tokens:
        if t in ("pdf", "pdfs"):
            exts |= {".pdf"}
        elif t in ("docx", "word"):
            exts |= {".docx"}
        elif t in ("image", "images", "picture", "pictures", "photo", "photos", "screenshot", "screenshots"):
            exts |= _IMAGE_EXTS
    p.exts = exts or None
    drop = set(MONTHS) if p.month else set()
    p.words = [t for t in tokens if t not in STOPWORDS and t not in drop and not re.fullmatch(r"(19|20)\d\d", t)
               and len(t) > 1]
    return p


def _month_tokens(month: int) -> list[str]:
    full, abbr = calendar.month_name[month].lower(), calendar.month_abbr[month].lower()
    return list({full, abbr})


def _mentions_month(text: str, month: int, year: int | None) -> bool:
    low = text.lower()
    if any(re.search(rf"\b{t}\b", low) for t in _month_tokens(month)):
        return True
    num = f"{month:02d}"
    pats = [rf"\b{num}[/\-.]\d{{1,2}}[/\-.](19|20)?\d\d\b", rf"\b\d{{1,2}}[/\-.]{num}[/\-.](19|20)?\d\d\b",
            rf"\b(19|20)\d\d[/\-.]{num}\b"]
    return any(re.search(pat, low) for pat in pats)


class Searcher:
    def __init__(self, cfg: dict, store: Store, embedder):
        self.opts, self.store, self.embedder = cfg["rag"], store, embedder

    def search(self, question: str, top_k: int | None = None, now: datetime | None = None) -> tuple[list[Hit], dict]:
        """Best files for a question. Returns (hits, info) where info explains filters and degraded modes."""
        top_k = top_k or int(self.opts.get("top_k", 5))
        parsed = parse_query(question, now)
        info: dict = {"words": parsed.words, "semantic": True, "relaxed": []}
        pool = int(self.opts.get("candidates", 40))
        words = parsed.words or [w for w in (t.lower() for t in _WORD.findall(question)) if len(w) > 1]
        q = fts_query(words)

        file_of_chunk: dict[int, int] = {}
        rankings: dict[str, list[int]] = {"kw": [], "name": [], "vec": []}

        kw = self.store.keyword_chunks(q, pool * 3)
        chunk_rows = self.store.chunk_rows([c for c, _ in kw])
        seen: set[int] = set()
        for cid, _ in kw:
            row = chunk_rows.get(cid)
            if row and row["file_id"] not in seen:
                seen.add(row["file_id"])
                rankings["kw"].append(row["file_id"])
            if row:
                file_of_chunk[cid] = row["file_id"]
        rankings["name"] = [fid for fid, _ in self.store.keyword_names(q, pool)]

        best_chunk: dict[int, tuple[float, int]] = {}  # file -> (similarity, chunk id)
        try:
            ids, mat = self.store.vectors()
            if len(ids):
                qv = self.embedder.embed_query(" ".join(words) if words else question)
                sims = mat @ qv
                order = np.argsort(-sims)[: pool * 3]
                floor = max(float(self.opts.get("min_similarity", 0.55)), float(sims[order[0]]) - 0.15)
                vrows = self.store.chunk_rows([int(ids[i]) for i in order])
                for i in order:
                    sim, cid = float(sims[i]), int(ids[i])
                    row = vrows.get(cid)
                    if sim < floor or not row:
                        continue
                    file_of_chunk[cid] = row["file_id"]
                    if row["file_id"] not in best_chunk:
                        best_chunk[row["file_id"]] = (sim, cid)
                        rankings["vec"].append(row["file_id"])
            else:
                info["semantic"] = False
        except EmbedError:
            info["semantic"] = False

        weights = {"kw": 1.0, "name": 1.3, "vec": 1.0}
        score: dict[int, float] = defaultdict(float)
        why: dict[int, list[str]] = defaultdict(list)
        labels = {"kw": "words in the text", "name": "file name", "vec": "similar meaning"}
        for key, ranked in rankings.items():
            for rank, fid in enumerate(ranked):
                score[fid] += weights[key] / (RRF_K + rank + 1)
                why[fid].append(labels[key])
        if not score:
            return [], info

        files = self.store.file_rows(score)
        texts = self._texts_for(score, file_of_chunk, chunk_rows, parsed)
        if parsed.exts:
            kept = {fid for fid in score if Path(files[fid]["path"]).suffix.lower() in parsed.exts}
            if kept:
                score = {fid: s for fid, s in score.items() if fid in kept}
            else:
                info["relaxed"].append("file type")
        if parsed.date_range:
            lo, hi = parsed.date_range
            kept = {fid for fid in score if lo <= (files[fid]["mtime"] or 0) < hi}
            if kept:
                score = {fid: s for fid, s in score.items() if fid in kept}
            else:
                info["relaxed"].append(parsed.range_label)
        for fid in list(score):
            bonus = self._date_bonus(files[fid], texts.get(fid, ""), parsed)
            if bonus:
                score[fid] += bonus[0]
                why[fid].append(bonus[1])

        ranked = sorted(score, key=lambda f: -score[f])[:top_k]
        hits = [Hit(files[f]["path"], files[f]["name"], str(Path(files[f]["path"]).parent), score[f],
                    self._snippet(texts.get(f, ""), words), files[f]["mtime"] or 0.0, files[f]["size"] or 0,
                    why[f]) for f in ranked]
        return hits, info

    def _texts_for(self, files, file_of_chunk, chunk_rows, parsed) -> dict[int, str]:
        """Text of each candidate's best chunk(s), for snippets and month checks."""
        texts: dict[int, list[str]] = defaultdict(list)
        wanted = [c for c, f in file_of_chunk.items() if f in files]
        rows = dict(chunk_rows)
        rows.update(self.store.chunk_rows([c for c in wanted if c not in rows]))
        for cid in wanted:
            if cid in rows:
                texts[file_of_chunk[cid]].append(rows[cid]["text"])
        return {f: "\n".join(t) for f, t in texts.items()}

    def _date_bonus(self, row, text: str, parsed: Parsed) -> tuple[float, str] | None:
        bonus, label = 0.0, ""
        month_hit = False
        if parsed.month:
            haystack = row["name"] + "\n" + text
            if _mentions_month(haystack, parsed.month, parsed.year):
                bonus += 0.02
                month_hit = True
            if row["mtime"] and datetime.fromtimestamp(row["mtime"]).month == parsed.month:
                bonus += 0.01
                month_hit = True
            label = calendar.month_name[parsed.month]
        if parsed.year:
            year_hit = str(parsed.year) in row["name"] + text or (
                row["mtime"] and datetime.fromtimestamp(row["mtime"]).year == parsed.year)
            if year_hit:
                bonus += 0.01
                label = (label + " " if label else "") + str(parsed.year)
                month_hit = True
        return (bonus, f"matches {label}") if bonus and month_hit else None

    @staticmethod
    def _snippet(text: str, words: list[str], width: int = 160) -> str:
        if not text:
            return ""
        best = text.split("\n")[0]
        low = text.lower()
        for w in words:
            at = low.find(w.lower())
            if at >= 0:
                start = max(0, at - width // 3)
                best = text[start:start + width]
                break
        return re.sub(r"\s+", " ", best[:width]).strip()
