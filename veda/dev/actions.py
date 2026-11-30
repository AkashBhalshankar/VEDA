"""The words VEDA says in dev mode. Each action returns (text, data, proposal); risky ones only propose."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from veda.agent.router import extract_path
from veda.dev import docs, explain, models
from veda.dev.git import GitError, Repo
from veda.dev.projects import ProjectStore, detect, open_in_vscode, stack_text
from veda.dev.runner import failing_tests, run_command, summarize_tests

log = logging.getLogger("veda.dev")
_I = re.IGNORECASE
Reply = tuple[str, Any, Any]


def _short(text: str, width: int = 70) -> str:
    one = re.sub(r"\s+", " ", text).strip()
    return one if len(one) <= width else one[: width - 1] + "..."


class DevActions:
    def __init__(self, cfg: dict, safety: Any, projects: ProjectStore | None = None, run=run_command, http=None,
                 get_clipboard=None, notify=None, post=None, repo_factory=Repo):
        self.cfg, self.safety = cfg, safety
        self.opts = cfg.get("dev") or {}
        self.projects = projects or ProjectStore(cfg["paths"]["db_file"])
        self.run, self.http, self.post = run, http, post
        self.get_clipboard, self.notify = get_clipboard, notify
        self.repo_factory = repo_factory
        self.last_failure: dict | None = None
        self.on_model_change: Any = None
        for op, fn, undo in (("git_commit", self._do_commit, self._undo_commit),
                             ("git_push", self._do_push, None),
                             ("git_restore", self._do_restore, self._undo_restore),
                             ("model_switch", self._do_switch, self._undo_switch),
                             ("model_pull", self._do_pull, None),
                             ("assist_run", self._do_assist, self._undo_restore)):
            safety.register_task(op, fn, undo)

    # ---- helpers ----------------------------------------------------------------------------

    def _project(self, text: str = "") -> dict | None:
        return self.projects.get(text) if text.strip() and self.projects.get(text) else self.projects.active()

    def _need_project(self, text: str = "") -> tuple[dict | None, str]:
        proj = self._project(text)
        if proj is None:
            return None, ("I don't know which project you mean. Say 'add project D:\\\\path\\\\to\\\\folder' or "
                          "'switch to project <name>'.")
        return proj, ""

    def _repo(self, proj: dict) -> Repo:
        return self.repo_factory(proj["path"])

    # ---- projects ---------------------------------------------------------------------------

    def projects_list(self) -> Reply:
        rows, active = self.projects.all(), self.projects.active()
        if not rows:
            return "No projects yet. Say 'add project D:\\\\path\\\\to\\\\folder' to register one.", [], None
        lines = [f"{len(rows)} project{'s' if len(rows) != 1 else ''}:"]
        for p in rows:
            mark = "*" if active and active["id"] == p["id"] else " "
            lines.append(f" {mark} {p['name']}  -  {p['stack'] or 'unknown stack'}  ({p['path']})")
        if active:
            lines.append(f"Active: {active['name']} (* above).")
        return "\n".join(lines), rows, None

    def project_add(self, text: str) -> Reply:
        path = extract_path(text)
        if not path:
            return "Which folder? For example: 'add project D:\\\\AIEngineer\\\\VEDA'.", None, None
        try:
            proj = self.projects.add(path)
        except ValueError as exc:
            return f"I can't add that: {exc}.", None, None
        first = self.projects.active() is None
        if first:
            self.projects.set_active(proj)
        git = " It's a git repository." if self._repo(proj).is_repo() else " (Not a git repository yet.)"
        return (f"Added {proj['name']} ({proj['stack']}).{git}" + (" It's now your active project." if first else ""),
                proj, None)

    def project_switch(self, text: str) -> Reply:
        proj = self.projects.get(re.sub(r"\b(switch|to|project|work|on|open|in|vs ?code|the|my|visual studio code)\b",
                                        " ", text, flags=_I).strip() or text)
        if proj is None:
            names = ", ".join(p["name"] for p in self.projects.all()) or "none yet"
            return f"I don't know that project. Known projects: {names}.", None, None
        self.projects.set_active(proj)
        opened = ""
        if re.search(r"\b(open|vs ?code|visual studio code|editor)\b", text, _I):
            ok = open_in_vscode(Path(proj["path"]))
            opened = " Opened in VS Code." if ok else " (VS Code's 'code' command isn't on PATH.)"
        return f"Active project: {proj['name']} ({proj['stack']}).{opened}", proj, None

    def project_remember(self, text: str) -> Reply:
        proj = self._project(text)
        if proj is None:
            return "Which project is this about? Switch to one first.", None, None
        body = re.sub(r"^\W*(please\s+)?(remember|note|decision|decided)\b\s*(that|for|in|:)?\s*", "", text,
                      flags=_I).strip()
        body = re.sub(rf"^(the )?{re.escape(proj['name'])}\b\s*(project)?\s*[:,-]?\s*", "", body, flags=_I).strip()
        if not body:
            return "What should I remember about it?", None, None
        self.projects.add_note(proj, body)
        return f"Remembered for {proj['name']}: {body}", {"project": proj["name"]}, None

    def project_info(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        info = detect(Path(proj["path"]))
        repo = self._repo(proj)
        lines = [f"{proj['name']}: {stack_text(info)}", f"  Folder: {proj['path']}"]
        if info["test_cmd"]:
            lines.append("  Tests: " + " ".join(Path(info["test_cmd"][0]).name if i == 0 else a
                                                 for i, a in enumerate(info["test_cmd"])))
        if repo.is_repo():
            lines.append(f"  Git: branch {repo.branch()}, {len(repo.status()['changes'])} uncommitted files, "
                         f"{len(repo.checkpoints())} checkpoints")
        notes = self.projects.notes(proj)
        if notes:
            lines += ["  Notes:"] + [f"    - {n}" for n in notes[-8:]]
        else:
            lines.append("  No notes yet. Say 'remember that ...'.")
        return "\n".join(lines), {"project": proj, "notes": notes}, None

    # ---- git --------------------------------------------------------------------------------

    def status(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        repo = self._repo(proj)
        try:
            if not repo.is_repo():
                return f"{proj['name']} isn't a git repository yet.", None, None
            st = repo.status()
        except GitError as exc:
            return f"git: {exc}", None, None
        if not st["changes"]:
            ahead = f" {st['ahead']} commit(s) not pushed." if st["ahead"] else ""
            return f"{proj['name']} ({st['branch']}): clean, nothing to commit.{ahead}", st, None
        lines = [f"{proj['name']} ({st['branch']}): {len(st['changes'])} changed file"
                 f"{'s' if len(st['changes']) != 1 else ''}"
                 + (f", {st['ahead']} commit(s) not pushed" if st["ahead"] else "") + ":"]
        lines += [f"  {code:>2}  {path}" for code, path in st["changes"][:10]]
        if len(st["changes"]) > 10:
            lines.append(f"  ... and {len(st['changes']) - 10} more")
        return "\n".join(lines), st, None

    def checkpoint(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        label = re.sub(r"^\W*(please\s+)?((make|create|save|take|set|add)\s+)?(a |an |the |new )*checkpoint\b"
                       r"(\s+(of|for)\s+(my |the )?project\b)?\s*(called|named)?\s*[:\-]?\s*", "", text, flags=_I)
        label = re.sub(r"\s+", " ", label).strip(" ,.:-") or "manual checkpoint"
        label = label if label.lower() != proj["name"].lower() else "manual checkpoint"
        try:
            repo = self._repo(proj)
            if not repo.is_repo():
                return f"{proj['name']} isn't a git repository; run git init there first.", None, None
            cp = repo.checkpoint(label)
        except GitError as exc:
            return f"I couldn't make a checkpoint: {exc}", None, None
        return (f"Checkpoint saved for {proj['name']}: {label}. Your branches and files are untouched; "
                "say 'restore the checkpoint' to go back to it."), cp, None

    def restore(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        repo = self._repo(proj)
        try:
            cps = repo.checkpoints() if repo.is_repo() else []
            if not cps:
                return f"{proj['name']} has no checkpoints yet. Say 'make a checkpoint' first.", None, None
            cp = cps[0]
            diff = repo.differences(cp["commit"])
        except GitError as exc:
            return f"git: {exc}", None, None
        restore_paths = [p for code, p in diff if code in ("M", "D")]
        new_files = [p for code, p in diff if code == "A"]
        if not restore_paths:
            extra = f" ({len(new_files)} new files since then stay as they are)" if new_files else ""
            return f"Nothing to restore: {proj['name']} matches its checkpoint '{cp['label']}'.{extra}", None, None
        preview = [f"{c}  {p}" for c, p in diff if c in ("M", "D")][:8]
        if new_files:
            preview.append(f"({len(new_files)} files created since then are left alone)")
        prop = self.safety.propose_task(
            "git_restore", f"put {len(restore_paths)} file(s) of {proj['name']} back to checkpoint "
            f"'{cp['label']}' ({cp['when']}). A safety checkpoint of the current state is made first.",
            {"repo": proj["path"], "commit": cp["commit"], "paths": restore_paths}, preview)
        return prop.summary(), None, prop

    def commit(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        repo = self._repo(proj)
        try:
            st = repo.status() if repo.is_repo() else None
        except GitError as exc:
            return f"git: {exc}", None, None
        if st is None:
            return f"{proj['name']} isn't a git repository.", None, None
        if not st["changes"]:
            return f"Nothing to commit in {proj['name']}.", None, None
        from veda.rag.indexer import is_secret_name

        secrets = [p for _, p in st["changes"] if is_secret_name(Path(p).name)]
        files = [p for _, p in st["changes"] if p not in secrets]
        if not files:
            return "Only secret-looking files changed (.env, keys...); I won't commit those.", None, None
        m = (re.search(r"[\"“](.+?)[\"”]", text) or re.search(r"\bmessage\s*[:\-]?\s*(.+?)\s*$", text, _I)
             or re.search(r"\b(?:saying|says)\s+(.+?)\s*$", text, _I))
        message = (m.group(1).strip() if m else "") or self._auto_message(st["changes"])
        preview = [f"{c}  {p}" for c, p in st["changes"] if p in files][:8]
        if len(files) > 8:
            preview.append(f"... and {len(files) - 8} more files")
        if secrets:
            preview.append(f"NOT included (look like secrets): {', '.join(secrets[:3])}")
        prop = self.safety.propose_task(
            "git_commit", f"commit {len(files)} file(s) in {proj['name']} ({st['branch']}) with the message: "
            f"\"{message}\"", {"repo": proj["path"], "message": message}, preview)
        return prop.summary(), None, prop

    @staticmethod
    def _auto_message(changes: list[tuple[str, str]]) -> str:
        names = [Path(p).name for _, p in changes][:3]
        more = f" and {len(changes) - 3} more" if len(changes) > 3 else ""
        return "Update " + ", ".join(names) + more

    def push(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        repo = self._repo(proj)
        try:
            st = repo.status() if repo.is_repo() else None
        except GitError as exc:
            return f"git: {exc}", None, None
        if st is None:
            return f"{proj['name']} isn't a git repository.", None, None
        if not st["upstream"]:
            return (f"{st['branch']} has no remote branch to push to yet "
                    f"(git push -u origin {st['branch']})."), None, None
        if not st["ahead"]:
            return f"Nothing to push: {st['branch']} is up to date with {st['upstream']}.", None, None
        note = f"{st['behind']} commit(s) on the remote you don't have yet; the push may be refused." \
            if st["behind"] else "Pushes never use force."
        prop = self.safety.propose_task(
            "git_push", f"push {st['ahead']} commit(s) of {proj['name']} from {st['branch']} to {st['upstream']}. "
            "This sends your code off this PC.", {"repo": proj["path"]}, [note] + (
                ["Uncommitted changes are not part of the push."] if st["changes"] else []), second_confirm=True)
        return prop.summary(), None, prop

    # ---- tests, errors ----------------------------------------------------------------------

    def tests(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        path = Path(proj["path"])
        custom = (self.opts.get("test_cmd") or {}).get(proj["name"])
        cmd = list(custom) if custom else detect(path)["test_cmd"]
        if not cmd:
            return (f"I don't know how to test {proj['name']}. Add dev.test_cmd.{proj['name']} to veda.yaml, e.g. "
                    "[\"python\", \"-m\", \"pytest\", \"-q\"]."), None, None
        result = self.run(cmd, path, float(self.opts.get("test_timeout_sec", 600)))
        if result.missing:
            return f"I couldn't run the tests: {result.missing}.", None, None
        if result.timed_out:
            self.last_failure = {"project": proj["name"], "output": result.output, "cmd": cmd}
            return f"The tests were still running after {int(result.seconds)} s, so I stopped them.", None, None
        summary = summarize_tests(result.output, result.code)
        if result.ok:
            self.last_failure = None
            return f"Tests pass in {proj['name']}: {summary} ({result.seconds:.0f} s).", {"summary": summary}, None
        self.last_failure = {"project": proj["name"], "output": result.output, "cmd": cmd}
        names = failing_tests(result.output)
        lines = [f"Tests failed in {proj['name']}: {summary}."] + [f"  - {n}" for n in names]
        lines.append("Say 'explain this error' and I'll look at the output.")
        return "\n".join(lines), {"summary": summary, "failing": names}, None

    def explain(self, text: str = "") -> Reply:
        body = ""
        m = re.search(r":\s*(.{40,})$", text, re.S)
        if m:
            body = m.group(1)
        elif self.last_failure:
            body = self.last_failure["output"]
        elif self.get_clipboard:
            clip = self.get_clipboard() or ""
            if re.search(r"error|exception|traceback|failed|fatal|cannot|not found", clip, _I):
                body = clip
        if not body.strip():
            return ("I don't have an error to look at. Copy the error text and say 'explain this error', or run "
                    "'run the tests' first."), None, None
        block = explain.last_error_block(body)
        found = explain.hints(block)
        parts = []
        if found:
            parts.append(explain.format_hints(found))
        if not found or re.search(r"\b(deep|detail|detailed|more|why)\b", text, _I):
            answer = explain.ask_model(self.cfg, block, self.post)
            if answer:
                parts.append(answer)
        if not parts:
            key = next((ln for ln in reversed(block.splitlines()) if ln.strip()), "")
            return f"I don't recognize this one. The key line is: {_short(key, 120)}", {"block": block}, None
        return "\n".join(parts), {"block": block}, None

    # ---- standup / readme -------------------------------------------------------------------

    def standup(self, text: str = "") -> Reply:
        hours = 72 if re.search(r"\bweek|3 days\b", text, _I) else 24
        if re.search(r"\bweek\b", text, _I):
            hours = 24 * 7
        entries = []
        for proj in self.projects.all():
            repo = self._repo(proj)
            try:
                if not repo.is_repo():
                    continue
                entries.append((proj["name"], repo.branch(), repo.log_since(f"{hours} hours ago"),
                                len(repo.status()["changes"])))
            except GitError:
                continue
        return docs.standup(entries, hours), entries, None

    def readme(self, text: str = "") -> Reply:
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        path = Path(proj["path"])
        draft = docs.readme_draft(path)
        target = docs.unique_name(path, "README.draft.md")
        target.write_text(draft, encoding="utf-8")
        shown = "\n".join(draft.splitlines()[:14])
        return (f"I drafted a README for {proj['name']} and saved it as {target.name} (your own README is never "
                f"touched):\n{shown}\n...", {"path": str(target)}, None)

    # ---- models -----------------------------------------------------------------------------

    def models_list(self) -> Reply:
        try:
            rows = models.list_models(self.cfg, self.http or models._http)
        except Exception as exc:
            return f"I couldn't reach Ollama: {exc}", None, None
        lines = [f"{len(rows)} local model{'s' if len(rows) != 1 else ''} (disk free where models live: "
                 f"{models.free_gb(models.models_dir()):.0f} GB):"]
        for m in rows:
            role = f"<- {m['role']}" if m["role"] else ""
            lines.append(f"  {m['name']:<28} {m['size'] / 1024**3:5.1f} GB  {role}".rstrip())
        return "\n".join(lines), rows, None

    def models_benchmark(self, text: str = "") -> Reply:
        try:
            rows = models.list_models(self.cfg, self.http or models._http)
            wanted = [m["name"] for m in rows if "embed" not in m["name"].lower()]
            mentioned = [n for n in wanted if n.lower().removesuffix(":latest") in text.lower()]
            names = mentioned or wanted
            results = models.benchmark(self.cfg, names, self.http or models._http)
        except Exception as exc:
            return f"I couldn't benchmark: {exc}", None, None
        lines = ["Speed on this laptop (a short answer, higher is faster):"]
        for r in sorted(results, key=lambda r: -r.get("tokens_per_sec", 0)):
            lines.append(f"  {r['name']:<28} " + (f"{r['tokens_per_sec']:>5.1f} tokens/s (load {r['load_sec']} s)"
                                                  if "error" not in r else f"failed: {r['error']}"))
        return "\n".join(lines), results, None

    def models_switch(self, text: str) -> Reply:
        name = self._model_name(text)
        if not name:
            return ("Which model? For example: 'switch to model qwen2.5:3b'. Say 'list my models' to see them."), \
                None, None
        try:
            found = models.has_model(models.list_models(self.cfg, self.http or models._http), name)
        except Exception as exc:
            return f"I couldn't reach Ollama: {exc}", None, None
        if found is None:
            return f"{name} isn't installed. Say 'pull model {name}' to download it first.", None, None
        if found["name"] == self.cfg["ollama"]["brain_model"]:
            return f"{found['name']} is already the brain model.", None, None
        prop = self.safety.propose_task(
            "model_switch", f"use {found['name']} as VEDA's brain model (now {self.cfg['ollama']['brain_model']}).",
            {"name": found["name"]}, ["Changes ollama.brain_model in veda.yaml (a .bak copy is kept)."])
        return prop.summary(), None, prop

    def models_pull(self, text: str) -> Reply:
        name = self._model_name(text)
        if not name:
            return "Which model? For example: 'pull model llama3.2:3b'.", None, None
        free = models.free_gb(models.models_dir())
        if free < models.MIN_FREE_GB:
            return (f"Only {free:.0f} GB free where models are stored; I need at least {models.MIN_FREE_GB} GB. "
                    "Free some space first."), None, None
        prop = self.safety.propose_task(
            "model_pull", f"download the model {name} through Ollama.", {"name": name},
            [f"{free:.0f} GB free where models are stored. Models are 1-10 GB; it runs in the background."])
        return prop.summary(), None, prop

    @staticmethod
    def _model_name(text: str) -> str:
        m = re.search(r"\b([a-z][\w.\-]*(?::[\w.\-]+)?)\s*$", re.sub(r"\b(model|brain|please|the|as|for)\b", " ", text,
                                                                     flags=_I).strip(" ?.!"), _I)
        name = m.group(1) if m else ""
        return name if name.lower() not in ("to", "switch", "use", "pull", "download", "models", "my") else ""

    # ---- coding assistant bridge ------------------------------------------------------------

    def assist(self, text: str) -> Reply:
        conf = self.opts.get("assistant") or {}
        if not conf.get("enabled"):
            return ("The coding-assistant bridge is off. To use it, set dev.assistant.enabled: true (and the "
                    "command, e.g. [\"claude\", \"-p\"]) in veda.yaml. Your request would then be sent to that "
                    "tool."), None, None
        proj, why = self._need_project(text)
        if proj is None:
            return why, None, None
        request = re.sub(r"^\W*(please\s+)?(ask|tell|have)\s+(claude|the (coding )?assistant)\s*(to)?\s*", "", text,
                         flags=_I).strip()
        if len(request) < 8:
            return "What should the coding assistant do? Describe the change in a sentence.", None, None
        prop = self.safety.propose_task(
            "assist_run", f"ask the coding assistant to change {proj['name']}: \"{_short(request, 120)}\"",
            {"repo": proj["path"], "request": request},
            [f"Runs: {' '.join(conf.get('command', ['claude', '-p']))} \"<your request>\" in {proj['path']}",
             "Your request text is sent to that tool. A checkpoint is made first, so 'undo that' restores your files."],
            second_confirm=True)
        return prop.summary(), None, prop

    # ---- task handlers (run only after the user's yes) ----------------------------------------

    def _do_commit(self, d: dict) -> tuple[bool, str, Any]:
        repo = self.repo_factory(d["repo"])
        try:
            res = repo.commit(d["message"])
        except GitError as exc:
            return False, f"git said: {exc}", None
        skipped = f" ({len(res['skipped'])} secret-looking files left out)" if res["skipped"] else ""
        return True, f"Committed {res['files']} files: \"{d['message']}\" ({res['hash'][:7]}).{skipped}", \
            {"repo": d["repo"], "hash": res["hash"]}

    def _undo_commit(self, u: dict) -> str:
        self.repo_factory(u["repo"]).undo_commit(u["hash"])
        return "Undid the commit. Your changes are still there, staged."

    def _do_push(self, d: dict) -> tuple[bool, str, Any]:
        try:
            self.repo_factory(d["repo"]).push()
        except GitError as exc:
            return False, f"git said: {exc}", None
        return True, "Pushed. (Pushes can't be undone from here.)", None

    def _restore_files(self, repo: Repo, commit: str, paths: list[str]) -> list[str]:
        """Restore `paths` from `commit`; files that are not in that commit are skipped. Returns what was restored."""
        have = set(repo.git("ls-tree", "-r", "--name-only", commit).splitlines())
        todo = [p for p in paths if p in have]
        repo.restore(commit, todo)
        return todo

    def _do_restore(self, d: dict) -> tuple[bool, str, Any]:
        repo = self.repo_factory(d["repo"])
        try:
            safety_cp = repo.checkpoint("before restore")
            done = self._restore_files(repo, d["commit"], d["paths"])
        except GitError as exc:
            return False, f"git said: {exc}", None
        undo = {"repo": d["repo"], "commit": safety_cp["commit"], "paths": d["paths"]}
        return True, f"Restored {len(done)} files from the checkpoint.", undo

    def _undo_restore(self, u: dict) -> str:
        repo = self.repo_factory(u["repo"])
        done = self._restore_files(repo, u["commit"], u["paths"])
        left = len(u["paths"]) - len(done)
        extra = f" ({left} file{'s' if left != 1 else ''} the restore had re-created stay in place)" if left else ""
        return f"Put back {len(done)} files as they were before.{extra}"

    def _do_switch(self, d: dict) -> tuple[bool, str, Any]:
        old = models.set_brain_model(self.cfg, d["name"])
        if self.on_model_change:
            self.on_model_change()
        return True, f"The brain model is now {d['name']} (it was {old}). It applies from the next question.", \
            {"old": old, "new": d["name"]}

    def _undo_switch(self, u: dict) -> str:
        models.set_brain_model(self.cfg, u["old"])
        if self.on_model_change:
            self.on_model_change()
        return f"The brain model is {u['old']} again."

    def _do_pull(self, d: dict) -> tuple[bool, str, Any]:
        name = d["name"]

        def work() -> None:
            try:
                status = models.pull(self.cfg, name, self.http or models._http)
                text = f"The model {name} finished downloading ({status}). Say 'switch to model {name}' to use it."
            except Exception as exc:  # network / disk / unknown model
                text = f"Downloading {name} failed: {str(exc)[:100]}"
            log.info("model pull: %s", text)
            if self.notify:
                self.notify(text)

        threading.Thread(target=work, name="veda-model-pull", daemon=True).start()
        return True, f"Downloading {name} in the background. I'll tell you when it's done.", None

    def _do_assist(self, d: dict) -> tuple[bool, str, Any]:
        conf = self.opts.get("assistant") or {}
        repo = self.repo_factory(d["repo"])
        try:
            cp = repo.checkpoint("before coding assistant")
        except GitError as exc:
            return False, f"I couldn't make a safety checkpoint first ({exc}), so I did not run it.", None
        cmd = [*conf.get("command", ["claude", "-p"]), d["request"]]
        result = self._run_assistant(cmd, Path(d["repo"]), float(conf.get("timeout_min", 15)) * 60)
        if result.missing:
            return False, f"I couldn't run the coding assistant: {result.missing}", None
        try:
            changed = [(c, p) for c, p in repo.differences(cp["commit"]) if c in ("M", "D", "A")]
        except GitError:
            changed = []
        tail = _short(result.output.strip().splitlines()[-1], 140) if result.output.strip() else "(no output)"
        msg = (f"The assistant finished in {result.seconds:.0f} s and changed {len(changed)} file(s). Its last line: "
               f"{tail}. Run the tests to check it.")
        paths = [p for c, p in changed if c in ("M", "D")]
        return True, msg, {"repo": d["repo"], "commit": cp["commit"], "paths": paths}

    def _run_assistant(self, cmd: list[str], cwd: Path, timeout: float):
        """The bridge may run any program the user configured, so it uses its own plain subprocess call."""
        import os
        import shutil
        import subprocess
        import time

        from veda.dev.runner import RunResult

        exe = shutil.which(cmd[0])
        if exe is None:
            return RunResult(None, "", 0.0, missing=f"{cmd[0]} was not found on this PC")
        start = time.monotonic()
        try:
            done = subprocess.run([exe, *cmd[1:]], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, env=dict(os.environ))
            return RunResult(done.returncode, (done.stdout or "") + (done.stderr or ""), time.monotonic() - start)
        except subprocess.TimeoutExpired:
            return RunResult(None, "", time.monotonic() - start, timed_out=True,
                             missing="it ran too long and was stopped")
