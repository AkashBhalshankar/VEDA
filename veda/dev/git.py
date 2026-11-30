"""Git helpers for dev mode: status, safe checkpoints (never touching your branches or index), commit, push, log."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from veda.rag.indexer import is_secret_name

CHECKPOINT_REF = "refs/veda/checkpoints/"
IDENTITY = {"GIT_AUTHOR_NAME": "VEDA", "GIT_AUTHOR_EMAIL": "veda@localhost", "GIT_COMMITTER_NAME": "VEDA",
            "GIT_COMMITTER_EMAIL": "veda@localhost"}


class GitError(Exception):
    """A git command failed (the message is git's own, shortened)."""


def run_git(repo: Path | str, args: list[str], timeout: float = 60, env: dict | None = None,
            check: bool = True) -> str:
    """Run `git -C repo args` without a shell; returns stdout. Never prompts for credentials."""
    exe = shutil.which("git")
    if exe is None:
        raise GitError("git is not installed or not on PATH")
    full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", **(env or {})}
    try:
        done = subprocess.run([exe, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=full_env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} took longer than {int(timeout)} s") from exc
    if check and done.returncode != 0:
        raise GitError((done.stderr or done.stdout).strip().splitlines()[-1][:300] if (done.stderr or done.stdout)
                       else f"git {args[0]} failed")
    return done.stdout


class Repo:
    def __init__(self, path: Path | str, runner=run_git):
        self.path, self._run = Path(path), runner

    def git(self, *args: str, **kw) -> str:
        return self._run(self.path, list(args), **kw)

    # ---- state ------------------------------------------------------------------------------

    def is_repo(self) -> bool:
        """True only if this folder is itself a repository root (a project inside some other repo, such as an
        accidental `git init` in the home folder, does not count)."""
        try:
            top = self.git("rev-parse", "--show-toplevel").strip()
        except GitError:
            return False
        return os.path.normcase(os.path.realpath(top)) == os.path.normcase(os.path.realpath(self.path))

    def head(self) -> str | None:
        try:
            return self.git("rev-parse", "HEAD").strip()
        except GitError:
            return None  # a repo with no commits yet

    def branch(self) -> str:
        try:
            return self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        except GitError:
            return "(no commits yet)"

    def status(self) -> dict:
        """{'branch', 'ahead', 'behind', 'changes': [(code, path)], 'upstream'} from `git status --porcelain=v1 -b`."""
        out = self.git("status", "--porcelain=v1", "-b", "--untracked-files=all")
        lines = out.splitlines()
        info = {"branch": self.branch(), "ahead": 0, "behind": 0, "upstream": None, "changes": []}
        if lines and lines[0].startswith("## "):
            head = lines[0][3:]
            m = re.search(r"\[(?:ahead (\d+))?(?:, )?(?:behind (\d+))?\]", head)
            if m:
                info["ahead"], info["behind"] = int(m.group(1) or 0), int(m.group(2) or 0)
            if "..." in head:
                info["upstream"] = head.split("...")[1].split(" ")[0]
            lines = lines[1:]
        for line in lines:
            if len(line) > 3:
                code = line[:2].strip() or "?"
                info["changes"].append(("?" if code == "??" else code, line[3:].strip().strip('"')))
        return info

    # ---- checkpoints (a snapshot in a hidden ref: no branch, index or working-tree change) --------------

    def _snapshot_tree(self) -> str:
        """Tree object of the working tree as it is now (tracked + untracked, honouring .gitignore)."""
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            if self.head():
                self.git("read-tree", "HEAD", env=env)
            self.git("add", "-A", env=env)
            return self.git("write-tree", env=env).strip()

    def checkpoint(self, label: str = "checkpoint") -> dict:
        tree = self._snapshot_tree()
        parent = self.head()
        args = ["commit-tree", tree, "-m", f"VEDA checkpoint: {label}"] + (["-p", parent] if parent else [])
        commit = self.git(*args, env=IDENTITY).strip()
        name = time.strftime("%Y%m%d-%H%M%S") + f"-{commit[:7]}"
        self.git("update-ref", CHECKPOINT_REF + name, commit)
        return {"ref": CHECKPOINT_REF + name, "commit": commit, "label": label}

    def checkpoints(self) -> list[dict]:
        out = self.git("for-each-ref", "--sort=-creatordate", "--format=%(refname)|%(objectname)|%(creatordate:iso)|"
                       "%(subject)", CHECKPOINT_REF, check=False)
        rows = []
        for line in out.splitlines():
            ref, commit, when, subject = (line.split("|", 3) + ["", "", "", ""])[:4]
            label = subject.replace("VEDA checkpoint: ", "")
            rows.append({"ref": ref, "commit": commit, "when": when[:16], "label": label})
        return rows

    def differences(self, commit: str) -> list[tuple[str, str]]:
        """Files that differ between the checkpoint and now: [('M'|'D'|'A', path)] where A = new since then."""
        now_tree = self._snapshot_tree()
        out = self.git("diff-tree", "--no-commit-id", "--name-status", "-r", "--no-renames", commit, now_tree)
        return [(line[0], line[2:].strip().strip('"')) for line in out.splitlines() if len(line) > 2]

    def restore(self, commit: str, paths: list[str]) -> None:
        """Put the checkpoint's version of each file back (files created since are left alone)."""
        for i in range(0, len(paths), 50):  # `restore --worktree` leaves your staging area alone
            self.git("restore", f"--source={commit}", "--worktree", "--", *paths[i:i + 50])

    # ---- commit / push / log ----------------------------------------------------------------------

    def commit(self, message: str) -> dict:
        """Stage everything except secret-looking files, then commit. Returns {'hash', 'files', 'skipped'}."""
        changes = self.status()["changes"]
        skip = [p for _, p in changes if is_secret_name(Path(p).name)]
        stage = [p for _, p in changes if p not in skip]
        if not stage:
            raise GitError("nothing to commit")
        for i in range(0, len(stage), 50):
            self.git("add", "--", *stage[i:i + 50])
        if skip:
            self.git("reset", "-q", "--", *skip, check=False)  # secrets that were already staged must not go in
        self.git("commit", "-m", message, timeout=120)
        return {"hash": self.head(), "files": len(stage), "skipped": skip}

    def undo_commit(self, commit: str) -> None:
        if self.head() != commit:
            raise GitError("the project has moved on since that commit")
        self.git("reset", "--soft", "HEAD~1")

    def push(self) -> str:
        return (self.git("push", timeout=180) or "").strip() or "pushed"

    def log_since(self, since: str = "24 hours ago") -> list[str]:
        out = self.git("log", f"--since={since}", "--no-merges", "--pretty=%h %s", check=False)
        return [line for line in out.splitlines() if line.strip()]
