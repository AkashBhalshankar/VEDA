"""Self-learning: observe events + user corrections -> distill lessons -> (approval) -> inject into future context."""
import difflib
import hashlib
import json
import re


class Learner:
    def __init__(self, cfg, state):
        self.cfg, self.state = cfg, state
        self.path = cfg.learn_dir / "lessons.json"

    # ---------- storage ----------
    def load(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def save(self, lessons):
        self.path.write_text(json.dumps(lessons, indent=2), encoding="utf-8")
        md = ["# Approved lessons (injected into agent context)\n"]
        md += [f"- ({l['id']}) {l['text']}  _[{', '.join(l.get('tags', []))}]_" for l in lessons if l["status"] == "approved"]
        (self.cfg.learn_dir / "lessons.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # ---------- observe ----------
    def record_correction(self, text, context=""):
        self.state.log("user_correction", text=text, context=context)
        self.state.data["hints"].append(text)
        self.state.save()

    # ---------- apply ----------
    def relevant(self, text, k=5):
        words = set(re.findall(r"[a-z]{4,}", text.lower()))
        scored = []
        for l in self.load():
            if l["status"] != "approved":
                continue
            lw = set(re.findall(r"[a-z]{4,}", (l["text"] + " " + " ".join(l.get("tags", []))).lower()))
            score = len(words & lw) + l.get("evidence", 1) * 0.1
            if words & lw:
                scored.append((score, l["text"]))
        return [t for _, t in sorted(scored, reverse=True)[:k]]

    # ---------- reflect ----------
    def reflect(self, runner):
        evs = []
        if self.state.events_path.exists():
            evs = [json.loads(l) for l in self.state.events_path.read_text().splitlines() if l.strip()]
        cursor = self.state.data.get("learn_cursor", 0)
        digest = [e for e in evs[cursor:] if e["type"] in ("heal_success", "user_correction", "heal_escalated")]
        self.state.data["learn_cursor"] = len(evs)
        self.state.save()
        if not digest:
            return []
        digest = digest[-25:]  # token saving: only recent, relevant events
        new = runner.call_json("reflector", extra={"events": json.dumps(digest)[:6000]})
        return self.merge(new if isinstance(new, list) else [])

    def merge(self, candidates):
        lessons = self.load()
        added = []
        for c in candidates:
            text = (c.get("text") or "").strip()
            if not text:
                continue
            match = next((l for l in lessons if difflib.SequenceMatcher(None, l["text"].lower(), text.lower()).ratio() > 0.8), None)
            if match:
                match["evidence"] = match.get("evidence", 1) + 1
                continue
            status = "pending" if self.cfg.h("learn", "require_approval", default=True) else "approved"
            l = {"id": hashlib.sha1(text.encode()).hexdigest()[:6], "text": text, "tags": c.get("tags", []), "status": status, "evidence": 1}
            lessons.append(l)
            added.append(l)
        cap = self.cfg.h("learn", "max_lessons", default=30)
        if len(lessons) > cap:  # evict pending + low-evidence first
            lessons.sort(key=lambda l: (l["status"] == "approved", l.get("evidence", 1)), reverse=True)
            lessons = lessons[:cap]
        self.save(lessons)
        return added

    # ---------- human control ----------
    def set_status(self, ids, status):
        lessons = self.load()
        for l in lessons:
            if ids == "all" or l["id"] in ids:
                l["status"] = status
        if status == "rejected":
            lessons = [l for l in lessons if l["status"] != "rejected"]
        self.save(lessons)
