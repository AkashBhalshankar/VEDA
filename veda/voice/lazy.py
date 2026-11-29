"""Load heavy models on first use and free them after a period of inactivity (24 GB RAM, CPU only)."""

from __future__ import annotations

import gc
import logging
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("veda.voice")


class Lazy:
    """Holds one model: `get()` loads it if needed; `release_if_idle()` drops it when unused for a while."""

    def __init__(self, name: str, loader: Callable[[], Any], clock: Callable[[], float] = time.monotonic):
        self.name, self.loader, self.clock = name, loader, clock
        self._obj: Any = None
        self.last_used = 0.0

    @property
    def loaded(self) -> bool:
        return self._obj is not None

    def get(self) -> Any:
        if self._obj is None:
            start = self.clock()
            self._obj = self.loader()
            log.info("loaded %s in %.1fs", self.name, self.clock() - start)
        self.last_used = self.clock()
        return self._obj

    def release_if_idle(self, idle_sec: float) -> bool:
        """Unload if not used for `idle_sec` seconds. Returns True if it was unloaded."""
        if self._obj is not None and self.clock() - self.last_used >= idle_sec:
            self._obj = None
            gc.collect()
            log.info("unloaded %s (idle)", self.name)
            return True
        return False
