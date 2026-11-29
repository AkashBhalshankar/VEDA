"""Self-heal: run a command; on failure classify -> fix -> retry, under hard caps (no endless loops)."""
import hashlib
import re

from .harness import Blocked, Escalate
from .tools import files_mentioned, parse_files, parse_runs, parse_summary, read_files, write_files

CATEGORIES = [
    ("dependency", r"ModuleNotFoundError|No module named|Cannot find module|ImportError|command not found|npm ERR! (missing|code E404)"),
    ("config", r"EADDRINUSE|ENOENT|\.env|KeyError: '[A-Z_]{3,}'|missing (environment|config)|Invalid config|tsconfig|yaml\.|Permission denied|port .* in use"),
    ("syntax", r"SyntaxError|IndentationError|Unexpected token|Parse error|TabError"),
    ("test", r"AssertionError|FAILED|assert |Expected .* (received|to)"),
    ("runtime", r"Traceback|TypeError|NameError|AttributeError|ReferenceError|Exception|Error:"),
]


def classify(text):
    for name, pat in CATEGORIES:
        if re.search(pat, text):
            return name
    return "unknown"


class Healer:
    def __init__(self, cfg, state, harness, runner, on_change=None):
        self.cfg, self.state, self.harness, self.runner = cfg, state, harness, runner
        self.on_change = on_change   # called with (commit message, files) after every applied fix

    def run(self, key, cmd, task=None, feature=None):
        """Returns command output on success. Raises Escalate (loop / no progress / budget) instead of looping."""
        prev_sig, pending = None, None
        fmax = self.cfg.h("context", "file_max_chars", default=6000)
        while True:
            try:
                rc, out = self.harness.run_cmd(cmd)
            except Blocked as e:
                raise Escalate(f"Command blocked by sandbox: {e}", key=key, detail=cmd)
            self.state.data["last_cmd"] = {"cmd": cmd, "rc": rc, "tail": out[-800:]}
            if rc == 0:
                if pending:
                    self.state.log("heal_success", key=key, **pending)
                self.harness.clear_heal(key)
                return out
            fp, cat = self.harness.fingerprint(out), classify(out)
            try:
                action = self.harness.heal_gate(key, fp, self.harness.truncate_log(out))
            except Escalate as e:
                self.state.log("heal_escalated", key=key, category=cat, fingerprint=fp, reason=e.reason)
                raise
            tier = "strong" if action == "switch" else None
            related = files_mentioned(self.cfg.root, out)
            if feature:
                related += [f for f in self.state.feature_files(feature["id"]) if f not in related]
            extra = {"category": cat, "command": cmd, "error": self.harness.truncate_log(out),
                     "related_files": read_files(self.harness, related[:6], fmax)}
            reply = self.runner.call("healer", task=task, feature=feature, extra=extra, tier=tier)
            applied, rejected = write_files(self.harness, parse_files(reply))
            ran = []
            for c in parse_runs(reply)[:3]:
                try:
                    self.harness.run_cmd(c)
                    ran.append(c)
                except Blocked as e:
                    self.state.log("blocked_cmd", cmd=c, reason=str(e))
            if rejected:
                self.state.log("heal_rejected", key=key, rejected=rejected)
            if not applied and not ran:
                raise Escalate("Healer produced no usable change", key=key, detail=self.harness.truncate_log(out))
            sig = hashlib.sha1(("".join(applied) + "".join(ran) + "".join(
                (self.harness.safe_path(a, False).read_text(errors="ignore")) for a in applied)).encode()).hexdigest()
            if sig == prev_sig:
                raise Escalate("No progress: healer repeated the same change", key=key, detail=self.harness.truncate_log(out))
            prev_sig = sig
            if applied and self.on_change:
                self.on_change(f"fix({key}): {parse_summary(reply)[:70] or cat}", applied)
            pending = {"category": cat, "fingerprint": fp, "summary": parse_summary(reply)[:300], "files": applied}
            self.state.log("heal_attempt", key=key, category=cat, fingerprint=fp, action=action, files=applied, ran=ran)
