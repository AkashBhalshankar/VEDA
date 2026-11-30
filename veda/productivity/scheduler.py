"""Background ticker inside the server: delivers due reminders and advances the focus timer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger("veda.scheduler")


class Scheduler:
    """Calls `deliver(kind, text, data)` for every due reminder and focus-timer message."""

    def __init__(self, reminders: Any, pomodoro: Any, deliver: Callable[[str, str, dict], None],
                 interval: float = 5.0):
        self.reminders, self.pomodoro, self.deliver, self.interval = reminders, pomodoro, deliver, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> int:
        """One pass. Returns how many messages were delivered."""
        sent = 0
        try:
            for r in self.reminders.due():
                late = " (it was due earlier)" if r.get("late") else ""
                self.deliver("reminder", r["text"] + late if late else r["text"], {"id": r["id"],
                                                                                   "repeat": r.get("repeat")})
                sent += 1
            msg = self.pomodoro.tick()
            if msg:
                self.deliver("focus", msg, {})
                sent += 1
        except Exception:  # one bad delivery must not stop the reminders that follow
            log.exception("scheduler tick failed")
        return sent

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="veda-scheduler", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.tick()

    def stop(self) -> None:
        self._stop.set()
