"""Harness engineering: budgets, loop detection, retry caps, sandbox. Every agent inherits this."""
import hashlib
import os
import re
import shlex
import subprocess
from pathlib import Path


class Escalate(Exception):
    """Stop and hand control to the human (budget hit, loop detected, no progress...)."""

    def __init__(self, reason, key=None, detail=""):
        super().__init__(reason)
        self.reason, self.key, self.detail = reason, key, detail


class Pause(Exception):
    """Waiting for a human approval gate."""


class Blocked(Exception):
    """Sandbox refused a path or command."""


class Harness:
    def __init__(self, cfg, state):
        self.cfg, self.state = cfg, state

    # ---------- token budgets ----------
    def check_budget(self, task_id=None):
        t = self.state.data["tokens"]
        total = t["in"] + t["out"]
        if total >= self.cfg.h("budget", "total_tokens", default=2_000_000):
            raise Escalate("Total token budget reached", detail=f"used {total} tokens")
        if task_id:
            used = self.state.data["task_tokens"].get(task_id, 0)
            if used >= self.cfg.h("budget", "per_task_tokens", default=80_000):
                raise Escalate(f"Per-task token budget reached for {task_id}", key=task_id, detail=f"used {used}")

    # ---------- loop detection ----------
    @staticmethod
    def fingerprint(text):
        lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
        norm = "\n".join(lines[-6:])
        norm = re.sub(r"0x[0-9a-fA-F]+", "0x", norm)
        norm = re.sub(r"\d+", "N", norm)
        norm = re.sub(r"/[^\s:'\"]+", "<path>", norm)
        return hashlib.sha1(norm.encode()).hexdigest()[:10]

    def heal_gate(self, key, fp, last_error=""):
        """Called on every failure. Returns 'retry' or 'switch' (use strong model); raises Escalate on a loop."""
        with self.state.lock:
            h = self.state.data["heal"].setdefault(key, {"attempts": 0, "fps": {}, "switched": False})
            h["attempts"] += 1
            h["fps"][fp] = h["fps"].get(fp, 0) + 1
            self.state.save()
        if h["attempts"] > self.cfg.h("heal", "max_attempts_per_key", default=5):
            raise Escalate("Max heal attempts reached", key=key, detail=last_error)
        if h["fps"][fp] > self.cfg.h("heal", "same_error_limit", default=2):
            if self.cfg.h("heal", "allow_model_switch", default=True) and not h["switched"]:
                h["switched"] = True
                h["fps"][fp] = 0
                self.state.save()
                return "switch"
            raise Escalate("Same error keeps coming back (loop detected)", key=key, detail=last_error)
        return "retry"

    def clear_heal(self, key):
        self.state.data["heal"].pop(key, None)
        self.state.save()

    # ---------- sandbox ----------
    def safe_path(self, rel, write=True):
        root = self.cfg.root
        p = (root / rel).resolve()
        if root != p and root not in p.parents:
            raise Blocked(f"path escapes project: {rel}")
        if write:
            deny = self.cfg.h("sandbox", "deny_write", default=[])
            parts = p.relative_to(root).parts
            if (parts and parts[0] in deny) or p.name in deny:
                raise Blocked(f"write not allowed: {rel}")
        return p

    def safe_cmd(self, cmd):
        low = cmd.lower()
        for pat in self.cfg.h("sandbox", "deny_patterns", default=[]):
            if pat.lower() in low:
                raise Blocked(f"command matches deny pattern '{pat}': {cmd}")
        args = shlex.split(cmd)
        if not args:
            raise Blocked("empty command")
        allow = self.cfg.h("sandbox", "allow_cmds", default=[])
        if os.path.basename(args[0]) not in allow:
            raise Blocked(f"command not in allow-list: {args[0]}")
        return args

    def run_cmd(self, cmd, timeout=None):
        """Runs without a shell (so no chaining), inside the project root. Returns (rc, output)."""
        args = self.safe_cmd(cmd)
        timeout = timeout or self.cfg.h("sandbox", "cmd_timeout_sec", default=300)
        try:
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}  # avoid stale .pyc after a same-size, same-second fix
            r = subprocess.run(args, cwd=self.cfg.root, capture_output=True, text=True, timeout=timeout, env=env)
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        except FileNotFoundError:
            return 127, f"command not found: {args[0]}"
        except subprocess.TimeoutExpired:
            return 124, f"timeout after {timeout}s: {cmd}"

    # ---------- token saving ----------
    def truncate_log(self, text, max_chars=3500):
        out = []
        for l in text.splitlines():
            if out and l == out[-1]:
                continue
            out.append(l)
        tail = out[-self.cfg.h("context", "log_tail_lines", default=60):]
        return "\n".join(tail)[-max_chars:]
