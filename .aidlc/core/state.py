import copy
import json
import threading
import time

DEFAULT = {
    "status": "new", "phase": None, "completed_phases": [], "approved_gates": [],
    "tokens": {"in": 0, "out": 0}, "task_tokens": {}, "features": [], "tasks": [],
    "heal": {}, "audit_rounds": 0, "live_url": None, "last_cmd": None,
    "learn_cursor": 0, "hints": [], "dry_run": False, "pause_reason": None,
    "deployments": [], "commits": [], "installed": None, "branch": None, "scaffold_committed": False,
    "quality": {}, "smoke": None, "deploy_files": False, "new_lessons": [], "spec_model": {},
}


class State:
    """All run state lives in .aidlc/state (run.json = snapshot, events.jsonl = append-only log)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.path = cfg.state_dir / "run.json"
        self.events_path = cfg.state_dir / "events.jsonl"
        self.data = self._load()

    def _load(self):
        d = copy.deepcopy(DEFAULT)
        if self.path.exists():
            try:
                d.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass
        return d

    def save(self):
        with self.lock:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def log(self, type_, **data):
        with self.lock:
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "type": type_, **data}
            with open(self.events_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")

    def add_tokens(self, tin, tout, task_id=None):
        with self.lock:
            self.data["tokens"]["in"] += tin
            self.data["tokens"]["out"] += tout
            if task_id:
                self.data["task_tokens"][task_id] = self.data["task_tokens"].get(task_id, 0) + tin + tout
            self.save()

    # ---- board helpers ----
    def task(self, tid):
        return next((t for t in self.data["tasks"] if t["id"] == tid), None)

    def feature(self, fid):
        return next((f for f in self.data["features"] if f["id"] == fid), None)

    def set_task(self, tid, **kw):
        with self.lock:
            self.task(tid).update(kw)
            self.save()

    def ready_tasks(self):
        done = {t["id"] for t in self.data["tasks"] if t["status"] == "done"}
        return [t for t in self.data["tasks"]
                if t["status"] == "todo" and all(d in done for d in t.get("deps", []))]

    def feature_files(self, fid):
        out = []
        for t in self.data["tasks"]:
            if t.get("feature") == fid:
                out += t.get("written") or t.get("files") or []
        return sorted(set(out))

    def reset(self):
        self.data = copy.deepcopy(DEFAULT)
        self.save()
