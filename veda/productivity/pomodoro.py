"""A Pomodoro / focus timer: work blocks and short breaks, with a spoken nudge at every switch."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path

from veda import db


class Pomodoro:
    """Pure state machine driven by `tick()` (called every few seconds by the scheduler)."""

    def __init__(self, db_path: str | Path | None = None, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], datetime] = datetime.now):
        self.db_path, self.clock, self.wall = db_path, clock, wall
        self.phase = "idle"  # idle | work | break
        self.ends = 0.0
        self.work_min, self.break_min, self.cycles, self.done_cycles = 25, 5, 4, 0
        self._session_id: int | None = None

    # ---- control ----------------------------------------------------------------------------

    def start(self, work: int = 25, brk: int = 5, cycles: int = 4) -> str:
        self.work_min, self.break_min, self.cycles, self.done_cycles = max(1, work), max(1, brk), max(1, cycles), 0
        self._begin("work")
        return f"Focus session started: {self.work_min} minutes of work, then a {self.break_min} minute break."

    def stop(self) -> str:
        if self.phase == "idle":
            return "No focus session is running."
        self._log(completed=False)
        done = self.done_cycles
        self.phase = "idle"
        return f"Focus session stopped after {done} completed block{'s' if done != 1 else ''}."

    def status(self) -> str:
        if self.phase == "idle":
            return "No focus session is running. Say 'start a pomodoro' to begin."
        left = max(0, int(self.ends - self.clock()))
        kind = "focus" if self.phase == "work" else "break"
        block = self.done_cycles + (self.phase == "work")
        return f"{kind.capitalize()}: {left // 60}:{left % 60:02d} left (block {block} of {self.cycles})."

    def remaining(self) -> int:
        return max(0, int(self.ends - self.clock())) if self.phase != "idle" else 0

    # ---- ticking ----------------------------------------------------------------------------

    def tick(self) -> str | None:
        """Returns a message to speak when a phase has just ended, else None."""
        if self.phase == "idle" or self.clock() < self.ends:
            return None
        if self.phase == "work":
            self._log(completed=True)
            self.done_cycles += 1
            if self.done_cycles >= self.cycles:
                self.phase = "idle"
                return f"All {self.cycles} focus blocks are done. Well done - take a proper rest."
            self._begin("break")
            return f"Focus block done. Take a {self.break_min} minute break."
        self._begin("work")
        return f"Break over. Back to focus for {self.work_min} minutes."

    def _begin(self, phase: str) -> None:
        self.phase = phase
        minutes = self.work_min if phase == "work" else self.break_min
        self.ends = self.clock() + minutes * 60
        if phase == "work":
            self._session_id = None
            self._open_log()

    # ---- history (for the weekly report later) ----------------------------------------------

    def _open_log(self) -> None:
        if not self.db_path:
            return
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn, conn:
            self._session_id = conn.execute(
                "INSERT INTO focus_sessions(started, minutes, completed) VALUES(?,?,0)",
                (self.wall().strftime("%Y-%m-%d %H:%M:%S"), self.work_min)).lastrowid

    def _log(self, completed: bool) -> None:
        if not self.db_path or self._session_id is None or self.phase != "work":
            return
        with closing(db.connect(self.db_path)) as conn, conn:
            conn.execute("UPDATE focus_sessions SET completed = ? WHERE id = ?", (int(completed), self._session_id))

    def minutes_today(self) -> int:
        if not self.db_path:
            return 0
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            row = conn.execute("SELECT COALESCE(SUM(minutes), 0) FROM focus_sessions WHERE completed = 1 "
                               "AND date(started) = date(?)", (self.wall().strftime("%Y-%m-%d"),)).fetchone()
            return int(row[0])
