from pathlib import Path
import yaml

AIDLC_DIR = Path(__file__).resolve().parent.parent


def _load(path):
    p = Path(path)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


class Config:
    """Loads pipeline/harness/policies/project config.
    run=None  -> single-project mode (state in .aidlc/state, project = parent of .aidlc)
    run=NAME  -> factory mode (state in .aidlc/runs/NAME, project in <workspace>/NAME) so many ideas can coexist."""

    def __init__(self, root=None, run=None):
        self.aidlc = AIDLC_DIR
        self.run = run
        self.pipeline = _load(self.aidlc / "pipeline.yaml")
        self.harness = _load(self.aidlc / "harness.yaml")
        self.policies = _load(self.aidlc / "policies.yaml")
        base = self.aidlc / "runs" / run if run else self.aidlc
        if root:
            self.root = Path(root).resolve()
        elif run:
            self.root = (AIDLC_DIR.parent / self.h("factory", "workspace_dir", default="workspace") / run).resolve()
        else:
            self.root = AIDLC_DIR.parent
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_dir = base / "state"
        self.context_dir = base / "context"
        self.learn_dir = self.aidlc / "learn"          # lessons are shared across all runs
        self.project_path = base / "project.yaml"
        for d in (self.state_dir, self.context_dir, self.learn_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.project = _load(self.project_path)

    def h(self, *keys, default=None):
        cur = self.harness
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur

    def save_project(self, data):
        self.project = data
        self.project_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    @property
    def spec_path(self):
        return self.context_dir / "spec.md"

    @property
    def run_id(self):
        return self.run or self.root.name

    def cmd(self, name):
        return (self.project.get("commands") or {}).get(name)
