"""Safety layer: every destructive action is proposed (dry run), approved, applied, logged and (if possible) undone.

Flow: `propose_trash()` / `propose_kill()` -> show the dry run -> `apply(id)` -> `undo()`.
All steps are recorded in the SQLite `action_log` table.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from veda import db
from veda.safety.protected import PathGuard, process_denied
from veda.safety.recycle import RecycleBin, RestoreError

log = logging.getLogger("veda.safety")
GB = 1024**3
BIN_CHECK_TRIES = 10
BIN_CHECK_DELAY = 0.2  # seconds; up to ~2 s total


def human_size(num: float) -> str:
    """1536 -> '1.5 KB'."""
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


@dataclass
class Proposal:
    """A dry run waiting for approval."""

    id: int | None
    kind: str  # "trash" | "kill" | "move" | "task"
    status: str  # proposed | refused | empty | applied | partial | failed | rejected | expired | undone ...
    reason: str
    items: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    total_bytes: int = 0
    needs_second_confirm: bool = False
    created: float = 0.0

    @property
    def count(self) -> int:
        return len(self.items)

    def summary(self, preview: int = 5) -> str:
        """Short human description of what would happen."""
        if self.kind == "kill":
            if not self.items:
                why = self.skipped[0]["reason"] if self.skipped else "not found"
                return f"Can't end that process: {why}."
            item = self.items[0]
            return f"End process {item['name']} (PID {item['pid']})? Say 'yes, do it' to confirm."
        if self.kind == "task":
            if not self.items:
                why = self.skipped[0]["reason"] if self.skipped else "not possible"
                return f"Can't do that: {why}."
            item = self.items[0]
            lines = [f"Dry run: {item['label']}"] + [f"  {line}" for line in item.get("preview", [])[:preview]]
            tail = "Say 'yes, do it' to proceed"
            if self.needs_second_confirm:
                tail += " (you'll be asked twice)"
            if item.get("undoable"):
                tail += ", or 'undo that' afterwards to reverse it"
            return "\n".join(lines + [tail + "."])
        if self.kind == "move":
            if self.status == "empty":
                return "Nothing to organize."
            by_folder: dict[str, int] = {}
            for i in self.items:
                folder = Path(i["dest"]).parent.name
                by_folder[folder] = by_folder.get(folder, 0) + 1
            lines = [f"Dry run: move {self.count} files ({human_size(self.total_bytes)}) into folders: "
                     + ", ".join(f"{k} ({v})" for k, v in sorted(by_folder.items())) + "."]
            lines += [f"  {Path(i['path']).name}  ->  {Path(i['dest']).parent.name}" for i in self.items[:preview]]
            if self.count > preview:
                lines.append(f"  ... and {self.count - preview} more")
            if self.skipped:
                lines.append(f"  ({len(self.skipped)} left where they are)")
            lines.append("Nothing is deleted. Say 'yes, do it' to proceed, 'undo that' to put them back.")
            return "\n".join(lines)
        if self.status == "empty":
            return f"Nothing to clean ({len(self.skipped)} skipped)." if self.skipped else "Nothing to clean."
        if self.status == "refused":
            return f"Too many files ({self.count}); narrow it down first."
        lines = [f"Dry run: {self.count} files, {human_size(self.total_bytes)} -> Recycle Bin."]
        lines += [f"  {human_size(i['size']):>9}  {i['path']}" for i in self.items[:preview]]
        if self.count > preview:
            lines.append(f"  ... and {self.count - preview} more")
        if self.skipped:
            lines.append(f"  ({len(self.skipped)} skipped: protected, in use or missing)")
        tail = "Say 'yes, do it' to proceed"
        lines.append(tail + (" (large job: you'll be asked twice)." if self.needs_second_confirm else "."))
        return "\n".join(lines)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["count"] = self.count
        data["summary"] = self.summary()
        return data


@dataclass
class Outcome:
    """Result of apply / reject / undo."""

    ok: bool
    message: str
    action_id: int | None = None
    done: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    needs_second_confirm: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class PsutilProcesses:
    """Thin psutil wrapper so tests can swap in a fake."""

    def info(self, pid: int) -> dict | None:
        import psutil

        try:
            proc = psutil.Process(pid)
            return {"pid": pid, "name": proc.name(), "create_time": proc.create_time()}
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return None

    def terminate(self, pid: int) -> None:
        import psutil

        proc = psutil.Process(pid)
        proc.terminate()
        proc.wait(timeout=5)


class Safety:
    """Propose -> apply -> undo for destructive actions."""

    def __init__(self, cfg: dict, recycle: RecycleBin | None = None, guard: PathGuard | None = None,
                 processes: Any = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.opts = cfg["safety"]
        self.db_path = cfg["paths"]["db_file"]
        db.init_db(self.db_path)
        self.recycle = recycle or RecycleBin()
        self.guard = guard or PathGuard(cfg)
        self.processes = processes or PsutilProcesses()
        self.tasks: dict[str, tuple[Any, Any]] = {}
        self.clock = clock
        self.sleep = sleep

    # ---- propose -------------------------------------------------------------------------------

    def check_file(self, path: Path) -> str | None:
        """Why this file may not be trashed, or None if it may."""
        if path.is_symlink() or not path.exists():
            return "missing or a link"
        if not path.is_file():
            return "not a regular file"
        reason = self.guard.check(path)
        if reason:
            return reason
        if path.stat().st_size > float(self.opts["max_trash_file_gb"]) * GB:
            return "too big for the Recycle Bin"
        if not self.recycle.fixed_drive(str(path)):
            return "not on a local fixed drive (no Recycle Bin)"
        return None

    def propose_trash(self, paths: Iterable[str | os.PathLike], reason: str = "cleanup") -> Proposal:
        """Dry run for moving files to the Recycle Bin. Touches nothing."""
        items, skipped, seen = [], [], set()
        for raw in paths:
            path = Path(os.path.abspath(raw))
            key = os.path.normcase(str(path))
            if key in seen:
                continue
            seen.add(key)
            try:
                why = self.check_file(path)
                if why is None:
                    st = path.stat()
                    items.append({"path": str(path), "size": st.st_size, "mtime": st.st_mtime})
            except OSError as exc:
                why = f"unreadable ({exc.strerror or exc})"
            if why:
                skipped.append({"path": str(path), "reason": why})
        total = sum(i["size"] for i in items)
        needs_second = (len(items) > int(self.opts["second_confirm_files"])
                        or total > float(self.opts["second_confirm_gb"]) * GB)
        status = "proposed"
        if not items:
            status = "empty"
        elif len(items) > int(self.opts["max_files_per_apply"]):
            status = "refused"
        prop = Proposal(None, "trash", status, reason, items, skipped, total, needs_second, self.clock())
        if status == "proposed":
            prop.id = self._insert(prop)
        log.info("proposed trash #%s: %d files, %d bytes, %d skipped (%s)", prop.id, len(items), total,
                 len(skipped), status)
        return prop

    def register_task(self, op: str, apply, undo=None) -> None:
        """Teach Safety a reviewed action: apply(detail) -> (ok, message, undo_detail or None); undo(detail) -> message.

        Tasks (git commit / push / restore, model switch, ...) get the same propose -> approve -> apply -> undo flow
        as deletions, so nothing happens without the user's yes.
        """
        self.tasks[op] = (apply, undo)

    def propose_task(self, op: str, label: str, detail: dict, preview: list[str] | None = None,
                     second_confirm: bool = False) -> Proposal:
        """Dry run for a registered task. Touches nothing."""
        prop = Proposal(None, "task", "empty", label, created=self.clock(), needs_second_confirm=second_confirm)
        if op not in self.tasks:
            prop.skipped.append({"reason": f"unknown action '{op}'"})
            return prop
        prop.items = [{"op": op, "label": label, "detail": detail, "preview": preview or [],
                       "undoable": self.tasks[op][1] is not None}]
        prop.status = "proposed"
        prop.id = self._insert(prop)
        log.info("proposed task #%s: %s", prop.id, op)
        return prop

    def propose_move(self, moves: Iterable[tuple[str | os.PathLike, str | os.PathLike]],
                     reason: str = "organize") -> Proposal:
        """Dry run for moving files to new places (never overwrites, never deletes). Touches nothing."""
        items, skipped, seen = [], [], set()
        for src_raw, dest_raw in moves:
            src, dest = Path(os.path.abspath(src_raw)), Path(os.path.abspath(dest_raw))
            key = os.path.normcase(str(src))
            if key in seen:
                continue
            seen.add(key)
            try:
                why = self.check_move(src, dest)
                if why is None:
                    items.append({"path": str(src), "dest": str(dest), "size": src.stat().st_size})
            except OSError as exc:
                why = f"unreadable ({exc.strerror or exc})"
            if why:
                skipped.append({"path": str(src), "reason": why})
        total = sum(i["size"] for i in items)
        status = "proposed" if items else "empty"
        if len(items) > int(self.opts["max_files_per_apply"]):
            status = "refused"
        prop = Proposal(None, "move", status, reason, items, skipped, total, False, self.clock())
        if status == "proposed":
            prop.id = self._insert(prop)
        log.info("proposed move #%s: %d files, %d skipped (%s)", prop.id, len(items), len(skipped), status)
        return prop

    def check_move(self, src: Path, dest: Path) -> str | None:
        """Why this file may not be moved there, or None."""
        if src.is_symlink() or not src.is_file():
            return "missing, not a file or a link"
        why = self.guard.check(src) or self.guard.check(dest.parent)
        if why:
            return why
        if dest.exists():
            return "something with that name is already there"
        if os.path.normcase(str(src.parent.anchor)) != os.path.normcase(str(dest.parent.anchor)):
            return "different drive"
        return None

    def propose_kill(self, pid: int) -> Proposal:
        """Dry run for ending a process."""
        info = self.processes.info(int(pid))
        prop = Proposal(None, "kill", "empty", f"end process {pid}", created=self.clock())
        if info is None:
            prop.skipped.append({"pid": pid, "reason": "no such process (or access denied)"})
            return prop
        why = process_denied(info["name"], int(pid), self.cfg)
        if why:
            prop.skipped.append({"pid": pid, "name": info["name"], "reason": why})
            return prop
        prop.items, prop.status = [info], "proposed"
        prop.id = self._insert(prop)
        log.info("proposed kill #%s: %s (%s)", prop.id, info["name"], pid)
        return prop

    # ---- apply / reject ------------------------------------------------------------------------

    def apply(self, action_id: int, second_confirm: bool = False) -> Outcome:
        """Carry out an approved proposal (once)."""
        prop = self.get(action_id)
        if prop is None:
            return Outcome(False, "No such proposal.", action_id)
        if prop.status != "proposed":
            return Outcome(False, f"That proposal is already {prop.status}.", action_id)
        if self.clock() - prop.created > float(self.opts["proposal_ttl_min"]) * 60:
            self._update(action_id, status="expired")
            return Outcome(False, "That proposal expired; ask again for a fresh dry run.", action_id)
        if prop.needs_second_confirm and not second_confirm:
            return Outcome(False, f"Large job: {prop.count} files, {human_size(prop.total_bytes)}. "
                                  "Say 'confirm again' to proceed.", action_id, needs_second_confirm=True)
        apply = {"kill": self._apply_kill, "move": self._apply_move, "task": self._apply_task}.get(
            prop.kind, self._apply_trash)
        done, failed = apply(prop)
        status = "applied" if not failed else "partial" if done else "failed"
        undo = None
        if prop.kind == "trash" and done:
            undo = {"op": "restore", "items": done}
        elif prop.kind == "move" and done:
            undo = {"op": "move_back", "items": done}
        elif prop.kind == "task" and done and done[0].get("undo") is not None:
            undo = {"op": "task_undo", "items": done}
        self._update(action_id, status=status, result={"done": done, "failed": failed}, undo=undo)
        log.info("applied #%s (%s): %d done, %d failed", action_id, prop.kind, len(done), len(failed))
        if prop.kind == "kill":
            msg = f"Ended {prop.items[0]['name']}." if done else f"Couldn't end it: {failed[0]['reason']}."
        elif prop.kind == "task":
            msg = done[0]["message"] if done else f"That didn't work: {failed[0]['reason']}"
            if done and done[0].get("undo") is not None:
                msg += " Say 'undo that' to reverse it."
        elif prop.kind == "move":
            msg = f"Moved {len(done)} files into folders."
            if failed:
                msg += f" {len(failed)} could not be moved."
            if done:
                msg += " Say 'undo that' to put them back."
        else:
            msg = f"Moved {len(done)} files ({human_size(sum(d['size'] for d in done))}) to the Recycle Bin."
            unverified = sum(1 for d in done if not d.get("verified", True))
            if unverified:
                msg += f" Warning: {unverified} not found in the Recycle Bin afterwards (check it before emptying)."
            if failed:
                msg += f" {len(failed)} failed."
            if done:
                msg += " Say 'undo that' to restore."
        return Outcome(bool(done), msg, action_id, done, failed)

    def _apply_trash(self, prop: Proposal) -> tuple[list[dict], list[dict]]:
        done, failed = [], []
        for item in prop.items:
            path = Path(item["path"])
            try:
                why = self.check_file(path)
                if why is None and path.stat().st_mtime != item["mtime"]:
                    why = "changed since the dry run"
                if why:
                    failed.append({"path": item["path"], "reason": why})
                    continue
                before = self.clock()
                self.recycle.trash(path)
            except Exception as exc:  # send2trash raises OSError and platform-specific errors
                failed.append({"path": item["path"], "reason": f"could not move: {exc}"})
                continue
            if path.exists():
                failed.append({"path": item["path"], "reason": "still there after the move (in use?)"})
                continue
            verified = self._wait_for_bin_entry(path, before)
            if not verified:
                log.error("trashed %s but no Recycle Bin entry found", path)
            # Kept in the undo list even if unverified: the entry may appear late and undo can still restore it.
            done.append({"path": item["path"], "size": item["size"], "deleted_after": before, "verified": verified})
        return done, failed

    def _apply_move(self, prop: Proposal) -> tuple[list[dict], list[dict]]:
        """Move each file; a file that changed since the dry run, or whose new name is taken, stays put."""
        done, failed = [], []
        for item in prop.items:
            src, dest = Path(item["path"]), Path(item["dest"])
            why = self.check_move(src, dest)
            if why:
                failed.append({"path": item["path"], "reason": why})
                continue
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dest)  # same drive, and fails (never overwrites) if the name appeared meanwhile
                done.append({"path": item["path"], "dest": item["dest"], "size": item["size"]})
            except OSError as exc:
                failed.append({"path": item["path"], "reason": exc.strerror or str(exc)})
        return done, failed

    def _apply_task(self, prop: Proposal) -> tuple[list[dict], list[dict]]:
        item = prop.items[0]
        entry = self.tasks.get(item["op"])
        if entry is None:
            return [], [{"reason": f"unknown action '{item['op']}'"}]
        try:
            ok, message, undo = entry[0](item["detail"])
        except Exception as exc:  # a task failing must be reported, never crash the assistant
            log.exception("task %s failed", item["op"])
            return [], [{"reason": f"{type(exc).__name__}: {exc}"}]
        if not ok:
            return [], [{"reason": message}]
        return [{"op": item["op"], "message": message, "undo": undo, "path": item["label"], "size": 0}], []

    def _undo_task(self, item: dict) -> str:
        entry = self.tasks.get(item["op"])
        if entry is None or entry[1] is None:
            raise OSError("this action cannot be undone")
        return entry[1](item["undo"])

    @staticmethod
    def _move_back(item: dict) -> None:
        src, dest = Path(item["path"]), Path(item["dest"])
        if not dest.is_file():
            raise OSError("the moved file is no longer there")
        if src.exists():
            raise OSError("something else is now at the original place")
        src.parent.mkdir(parents=True, exist_ok=True)
        os.rename(dest, src)

    def _wait_for_bin_entry(self, path: Path, before: float) -> bool:
        """The bin's $I record can appear a moment after the move returns; poll briefly."""
        for attempt in range(BIN_CHECK_TRIES):
            if self.recycle.find(path, before) is not None:
                return True
            if attempt < BIN_CHECK_TRIES - 1:
                self.sleep(BIN_CHECK_DELAY)
        return False

    def _apply_kill(self, prop: Proposal) -> tuple[list[dict], list[dict]]:
        item = prop.items[0]
        now = self.processes.info(item["pid"])
        if now is None or now["name"] != item["name"] or now["create_time"] != item["create_time"]:
            return [], [{"pid": item["pid"], "reason": "process is gone or the PID was reused"}]
        why = process_denied(now["name"], item["pid"], self.cfg)
        if why:
            return [], [{"pid": item["pid"], "reason": why}]
        try:
            self.processes.terminate(item["pid"])
        except Exception as exc:  # psutil errors, timeouts
            return [], [{"pid": item["pid"], "reason": str(exc) or type(exc).__name__}]
        return [item], []

    def reject(self, action_id: int) -> Outcome:
        """Cancel a pending proposal."""
        prop = self.get(action_id)
        if prop is None or prop.status != "proposed":
            return Outcome(False, "Nothing pending to cancel.", action_id)
        self._update(action_id, status="rejected")
        return Outcome(True, "Cancelled. Nothing was changed.", action_id)

    # ---- undo ----------------------------------------------------------------------------------

    def undo(self, action_id: int | None = None) -> Outcome:
        """Undo the given (or the most recent) applied action."""
        row = self._row(action_id) if action_id else self._last_applied_row()
        if row is None or row["status"] not in ("applied", "partial"):
            return Outcome(False, "Nothing to undo.", action_id)
        undo = json.loads(row["undo_json"]) if row["undo_json"] else None
        if not undo:
            return Outcome(False, f"Can't undo that ({row['tool']} is not reversible).", row["id"])
        restored, failed = [], []
        for item in undo["items"]:
            try:
                if undo["op"] == "move_back":
                    self._move_back(item)
                elif undo["op"] == "task_undo":
                    item["message"] = self._undo_task(item)
                else:
                    self.recycle.restore(item["path"], item["deleted_after"])
                restored.append(item)
            except (RestoreError, OSError) as exc:
                failed.append({"path": item["path"], "reason": str(exc)})
        status = "undone" if not failed else "partially_undone" if restored else row["status"]
        result = json.loads(row["result_json"] or "{}")
        result["undo"] = {"restored": len(restored), "failed": failed}
        self._update(row["id"], status=status, result=result)
        log.info("undo #%s: %d restored, %d failed", row["id"], len(restored), len(failed))
        if undo["op"] == "task_undo":
            msg = restored[0]["message"] if restored else f"Couldn't undo it: {failed[0]['reason']}"
        else:
            msg = (f"Put back {len(restored)} files." if undo["op"] == "move_back"
                   else f"Restored {len(restored)} files.")
        if failed:
            msg += f" {len(failed)} could not be restored."
        return Outcome(bool(restored), msg, row["id"], restored, failed)

    # ---- storage -------------------------------------------------------------------------------

    def get(self, action_id: int) -> Proposal | None:
        """Load a proposal by id."""
        row = self._row(action_id)
        if row is None:
            return None
        args = json.loads(row["args_json"])
        return Proposal(row["id"], row["tool"], row["status"], args["reason"], args["items"], args["skipped"],
                        args["total_bytes"], args["needs_second_confirm"], args["created"])

    def latest_pending(self) -> int | None:
        """Id of the newest proposal still waiting for approval and not expired (for CLI --once mode)."""
        with closing(db.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT id FROM action_log WHERE status = 'proposed' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        prop = self.get(row["id"])
        fresh = self.clock() - prop.created <= float(self.opts["proposal_ttl_min"]) * 60
        return prop.id if fresh else None

    def _insert(self, prop: Proposal) -> int:
        args = {"reason": prop.reason, "items": prop.items, "skipped": prop.skipped[:200],
                "total_bytes": prop.total_bytes, "needs_second_confirm": prop.needs_second_confirm,
                "created": prop.created}
        with closing(db.connect(self.db_path)) as conn, conn:
            cur = conn.execute("INSERT INTO action_log(ts, tool, args_json, status) VALUES(?, ?, ?, 'proposed')",
                               (_now_iso(), prop.kind, json.dumps(args)))
            return int(cur.lastrowid)

    def _update(self, action_id: int, status: str, result: dict | None = None, undo: dict | None = None) -> None:
        sets, values = ["status = ?"], [status]
        if result is not None:
            sets.append("result_json = ?")
            values.append(json.dumps(result))
        if undo is not None:
            sets.append("undo_json = ?")
            values.append(json.dumps(undo))
        with closing(db.connect(self.db_path)) as conn, conn:
            conn.execute(f"UPDATE action_log SET {', '.join(sets)} WHERE id = ?", (*values, action_id))

    def _row(self, action_id: int):
        with closing(db.connect(self.db_path)) as conn:
            return conn.execute("SELECT * FROM action_log WHERE id = ?", (action_id,)).fetchone()

    def _last_applied_row(self):
        with closing(db.connect(self.db_path)) as conn:
            return conn.execute(
                "SELECT * FROM action_log WHERE status IN ('applied', 'partial', 'undone', 'partially_undone') "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
