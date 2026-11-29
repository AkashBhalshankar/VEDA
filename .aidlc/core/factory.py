"""Backlog queue with WIP limits and per-idea budgets (the 'factory floor')."""
import json
import re
import shutil
import time
from pathlib import Path


class Backlog:
    OPEN = ("in_progress", "paused", "escalated")

    def __init__(self, cfg):
        self.cfg = cfg
        self.dir = cfg.aidlc / "backlog"
        self.ideas = self.dir / "ideas"
        self.ideas.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "backlog.json"

    def load(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def save(self, items):
        self.path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def add(self, src, budget=None, blueprint=None):
        src = Path(src.lstrip("@"))
        if not src.is_file():
            raise SystemExit(f"Idea file not found: {src}")
        items = self.load()
        n = max([int(i["id"][1:]) for i in items] + [0]) + 1
        slug = f"i{n}-" + re.sub(r"[^a-z0-9]+", "-", src.stem.lower()).strip("-")[:30]
        dst = self.ideas / f"{slug}.md"
        shutil.copy(src, dst)
        item = {"id": f"I{n}", "slug": slug, "idea": str(dst), "status": "queued", "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "budget_tokens": budget or self.cfg.h("factory", "default_idea_budget_tokens", default=1_000_000),
                "blueprint": blueprint, "tokens": 0, "live_url": None}
        items.append(item)
        self.save(items)
        return item

    def open_items(self):
        return [i for i in self.load() if i["status"] in self.OPEN]

    def next_queued(self):
        return next((i for i in self.load() if i["status"] == "queued"), None)

    def get(self, ident):
        return next((i for i in self.load() if i["id"].lower() == ident.lower() or i["slug"] == ident), None)

    def update(self, ident, **kw):
        items = self.load()
        for i in items:
            if i["id"] == ident:
                i.update(kw)
        self.save(items)
