"""Git integration (optional): one branch per run, one commit per task/test/fix -> traceability and easy rollback."""
import re
import shlex
import shutil
import threading


class Vcs:
    def __init__(self, cfg, state, harness):
        self.cfg, self.st, self.h = cfg, state, harness
        self.lock = threading.Lock()
        mode = cfg.h("git", "enabled", default="auto")
        has_git = shutil.which("git") is not None
        if mode is True or mode == "true":
            self.on = has_git
        elif mode == "auto":
            self.on = has_git and ((cfg.root / ".git").exists() or bool(cfg.run))
        else:
            self.on = False

    def _git(self, args):
        try:
            return self.h.run_cmd("git " + args)
        except Exception as e:
            return 1, str(e)

    def start(self):
        if not self.on or self.st.data.get("branch"):
            return
        if not (self.cfg.root / ".git").exists():
            self._git("init -q")
        name = "aidlc/" + re.sub(r"[^a-zA-Z0-9._-]", "-", self.cfg.run_id)
        rc, _ = self._git(f"checkout -q -b {name}")
        if rc != 0:
            self._git(f"checkout -q {name}")
        self.st.data["branch"] = name
        self.st.save()

    def commit(self, msg, files):
        """Commits exactly these files (parallel-safe). Returns short sha, or None if nothing was committed."""
        if not self.on or not files:
            return None
        with self.lock:
            q = " ".join(shlex.quote(f) for f in files)
            self._git(f"add -- {q}")
            rc, _ = self._git(f"-c user.name=AIDLC -c user.email=aidlc@local commit -q -m {shlex.quote(msg)} -- {q}")
            if rc != 0:
                return None
            rc, out = self._git("rev-parse --short HEAD")
            return out.strip() if rc == 0 else None

    def tag(self, name):
        if self.on:
            self._git(f"tag -f {shlex.quote(name)}")
